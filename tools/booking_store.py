"""Private durable SQLite storage. Never place this database in .tmp/."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time

from tools.domain import BookingError, instant, overlaps

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
 id TEXT PRIMARY KEY, client TEXT NOT NULL, customer TEXT NOT NULL,
 service TEXT NOT NULL, name TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
 email TEXT NOT NULL DEFAULT '',
 reserve_start TEXT NOT NULL, reserve_end TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','confirmed','cancel_pending','cancelled','failed')),
 created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS booking_resource ON bookings(client,status,start);
CREATE TABLE IF NOT EXISTS sessions (
 client TEXT NOT NULL, customer TEXT NOT NULL, state TEXT NOT NULL,
 updated REAL NOT NULL, PRIMARY KEY(client,customer)
);
CREATE TABLE IF NOT EXISTS inbox (
 id TEXT PRIMARY KEY, client TEXT NOT NULL, customer TEXT NOT NULL, body TEXT NOT NULL,
 sent REAL NOT NULL, status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt REAL NOT NULL DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
 id TEXT PRIMARY KEY, customer TEXT NOT NULL, body TEXT NOT NULL, expires REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt REAL NOT NULL DEFAULT 0, provider_id TEXT, error TEXT, choices TEXT
);
CREATE TABLE IF NOT EXISTS demo_events (
 id TEXT PRIMARY KEY, start TEXT NOT NULL, end TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS identities (phone TEXT PRIMARY KEY, customer TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS delivery (provider_id TEXT PRIMARY KEY, status TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS binding (id INTEGER PRIMARY KEY CHECK(id=1), client TEXT NOT NULL, resource TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS closed_days (client TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(client,day));
CREATE TABLE IF NOT EXISTS clinic_status (client TEXT PRIMARY KEY, paused INTEGER NOT NULL DEFAULT 0);
"""


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript(SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(bookings)")}
            if "email" not in columns:
                db.execute("ALTER TABLE bookings ADD COLUMN email TEXT NOT NULL DEFAULT ''")
            outbox_columns = {row["name"] for row in db.execute("PRAGMA table_info(outbox)")}
            if "choices" not in outbox_columns:
                db.execute("ALTER TABLE outbox ADD COLUMN choices TEXT")

    def bind(self, client, resource):
        """Refuse accidental reuse of one database for another business/calendar."""
        with self.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO binding VALUES(1,?,?)", (client, resource))
            row = db.execute("SELECT client,resource FROM binding WHERE id=1").fetchone()
            if row["client"] != client or row["resource"] != resource:
                raise ValueError("This database belongs to another client or calendar. Use a separate DATABASE_PATH.")

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout=30000")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def booking(self, booking_id, customer=None):
        with self.connection() as db:
            row = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if row is None or (customer is not None and row["customer"] != customer):
            return None
        return dict(row)

    def busy(self, client, exclude=None):
        with self.connection() as db:
            rows = db.execute("SELECT * FROM bookings WHERE client=? AND status IN ('pending','confirmed','cancel_pending')",
                              (client,)).fetchall()
        return [(instant(r["reserve_start"]), instant(r["reserve_end"])) for r in rows if r["id"] != exclude]

    def is_closed_day(self, client, day):
        with self.connection() as db:
            return db.execute("SELECT 1 FROM closed_days WHERE client=? AND day=?", (client, day)).fetchone() is not None

    def set_closed_day(self, client, day, closed):
        with self.connection(write=True) as db:
            if closed:
                db.execute("INSERT OR IGNORE INTO closed_days VALUES(?,?)", (client, day))
            else:
                db.execute("DELETE FROM closed_days WHERE client=? AND day=?", (client, day))

    def is_paused(self, client):
        with self.connection() as db:
            row = db.execute("SELECT paused FROM clinic_status WHERE client=?", (client,)).fetchone()
            return bool(row["paused"]) if row else False

    def set_paused(self, client, paused):
        with self.connection(write=True) as db:
            db.execute("INSERT INTO clinic_status(client,paused) VALUES(?,?) ON CONFLICT(client) DO UPDATE SET paused=excluded.paused",
                       (client, int(paused)))

    def reserve(self, booking):
        booking = {"email": "", **booking}
        with self.connection(write=True) as db:
            existing = db.execute("SELECT * FROM bookings WHERE id=?", (booking["id"],)).fetchone()
            if existing:
                for key in ("client", "customer", "service", "start", "end", "name", "email"):
                    if existing[key] != booking[key]:
                        raise BookingError("This booking reference is already in use. Send START to begin again.")
                return dict(existing)
            rows = db.execute("SELECT reserve_start,reserve_end FROM bookings WHERE client=? AND status IN ('pending','confirmed','cancel_pending')",
                              (booking["client"],)).fetchall()
            if any(overlaps(instant(booking["reserve_start"]), instant(booking["reserve_end"]),
                            instant(r["reserve_start"]), instant(r["reserve_end"])) for r in rows):
                raise BookingError("That time was just taken. Send START to choose a new time.")
            db.execute("""INSERT INTO bookings(id,client,customer,service,name,start,end,email,
                          reserve_start,reserve_end,status,created) VALUES (:id,:client,:customer,:service,:name,:start,:end,:email,
                          :reserve_start,:reserve_end,'pending',:created)""", {**booking, "created": time.time()})
        return self.booking(booking["id"])

    def set_status(self, booking_id, status):
        with self.connection(write=True) as db:
            db.execute("UPDATE bookings SET status=? WHERE id=?", (status, booking_id))

    def customer_bookings(self, client, customer):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM bookings WHERE client=? AND customer=? AND status IN ('confirmed','cancel_pending') ORDER BY start",
                                               (client, customer)).fetchall()]

    def state(self, client, customer, now):
        with self.connection() as db:
            row = db.execute("SELECT * FROM sessions WHERE client=? AND customer=?", (client, customer)).fetchone()
        if not row or now - row["updated"] > 86400:
            return {}
        return json.loads(row["state"])

    def enqueue(self, message_id, client, customer, body, sent):
        with self.connection(write=True) as db:
            cursor = db.execute("INSERT OR IGNORE INTO inbox(id,client,customer,body,sent) VALUES(?,?,?,?,?)",
                                (message_id, client, customer, body, sent))
            return cursor.rowcount == 1

    def identity(self, phone, bsuid):
        """Link aliases only when both were supplied by a verified Meta webhook."""
        with self.connection(write=True) as db:
            if phone and bsuid:
                old = db.execute("SELECT customer FROM identities WHERE phone=?", (phone,)).fetchone()
                if old and old["customer"] != bsuid:
                    # Phone reassignment: never move the old BSUID's private history.
                    db.execute("UPDATE identities SET customer=? WHERE phone=?", (bsuid, phone))
                else:
                    db.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (phone, bsuid))
                    for table in ("bookings", "inbox", "outbox"):
                        db.execute(f"UPDATE {table} SET customer=? WHERE customer=?", (bsuid, phone))
                    previous = db.execute("SELECT * FROM sessions WHERE customer=?", (phone,)).fetchall()
                    for row in previous:
                        db.execute("""INSERT INTO sessions VALUES(?,?,?,?) ON CONFLICT(client,customer)
                            DO UPDATE SET state=excluded.state,updated=excluded.updated
                            WHERE excluded.updated>sessions.updated""",
                            (row["client"], bsuid, row["state"], row["updated"]))
                    db.execute("DELETE FROM sessions WHERE customer=?", (phone,))
                return bsuid
            if bsuid:
                return bsuid
            row = db.execute("SELECT customer FROM identities WHERE phone=?", (phone,)).fetchone()
            return row["customer"] if row else phone

    def delivery_status(self, provider_id, status, updated):
        with self.connection(write=True) as db:
            db.execute("""INSERT INTO delivery VALUES(?,?,?) ON CONFLICT(provider_id) DO UPDATE
                       SET status=excluded.status,updated=excluded.updated WHERE excluded.updated>=delivery.updated""",
                       (provider_id, status, updated))

    def failure_reply(self, job, reply):
        with self.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO outbox(id,customer,body,expires) VALUES(?,?,?,?)",
                       (job["id"], job["customer"], reply, job["sent"] + 23 * 3600))

    def next_job(self, table, now):
        if table not in ("inbox", "outbox"):
            raise ValueError("Invalid queue")
        with self.connection() as db:
            # Preserve FIFO per customer even when an older message is backing off.
            return db.execute(f"""SELECT * FROM {table} q WHERE status='queued' AND next_attempt<=?
                AND NOT EXISTS (SELECT 1 FROM {table} older WHERE older.customer=q.customer
                    AND older.status='queued' AND older.rowid<q.rowid)
                ORDER BY rowid LIMIT 1""", (now,)).fetchone()

    def finish_message(self, job, state, reply, now, choices=None):
        with self.connection(write=True) as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?,?) ON CONFLICT(client,customer) DO UPDATE SET state=excluded.state,updated=excluded.updated",
                       (job["client"], job["customer"], json.dumps(state), now))
            db.execute("UPDATE inbox SET status='done',error=NULL WHERE id=?", (job["id"],))
            db.execute("INSERT OR IGNORE INTO outbox(id,customer,body,expires,choices) VALUES(?,?,?,?,?)",
                       (job["id"], job["customer"], reply, job["sent"] + 23 * 3600,
                        json.dumps(choices) if choices else None))

    def defer(self, table, job, error, now):
        if table not in ("inbox", "outbox"):
            raise ValueError("Invalid queue")
        count = job["attempts"] + 1
        with self.connection(write=True) as db:
            db.execute(f"UPDATE {table} SET attempts=?, next_attempt=?, status=?, error=? WHERE id=?",
                       (count, now + min(300, 2 ** count), "failed" if count >= 8 else "queued", error, job["id"]))

    def sent(self, job_id, provider_id):
        with self.connection(write=True) as db:
            db.execute("UPDATE outbox SET status='sent',provider_id=?,error=NULL WHERE id=?", (provider_id, job_id))

    def expire(self, table, job_id):
        if table not in ("inbox", "outbox"):
            raise ValueError("Invalid queue")
        with self.connection(write=True) as db:
            db.execute(f"UPDATE {table} SET status='expired' WHERE id=?", (job_id,))
