"""Private operator commands. Never expose these as public HTTP endpoints.

python -m tools.operations status
python -m tools.operations check-calendar  (read-only Google access check)
python -m tools.operations check-calendar-write  (creates and removes a short test event)
python -m tools.operations reconcile       (existing events only; no sends/creates/deletes)
python -m tools.operations backup --output data/backups/appointments.sqlite3
"""
import argparse
from contextlib import closing
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import uuid

from tools.booking_service import BookingService
from tools.booking_store import Store
from tools.calendar_client import GoogleCalendar
from tools.domain import ProviderError, now_utc, stamp
from tools.settings import Settings
from tools.worker import exclusive_worker


def status(store):
    with store.connection() as db:
        return {table: {row["status"]: row["count"] for row in db.execute(
            f"SELECT status, count(*) AS count FROM {table} GROUP BY status").fetchall()}
            for table in ("bookings", "inbox", "outbox", "delivery")}


def check_calendar_write(calendar):
    """Verify event creation and deletion; report the ID if cleanup needs review."""
    event_id = "check" + uuid.uuid4().hex
    start = now_utc() + timedelta(days=2)
    event = {
        "id": event_id,
        "summary": "Appointment Setter connection test",
        "start": {"dateTime": stamp(start)},
        "end": {"dateTime": stamp(start + timedelta(minutes=5))},
    }
    attempted = False
    try:
        attempted = True
        created = calendar.create(event)
        if not created or created.get("id") != event_id:
            raise ProviderError("Google did not confirm the test event; operator review required")
        fetched = calendar.get(event_id)
        if not fetched or fetched.get("id") != event_id:
            raise ProviderError("Google did not return the test event; operator review required")
    finally:
        if attempted:
            try:
                calendar.delete(event_id)
            except ProviderError as exc:
                raise ProviderError(f"Test event cleanup needs review: {event_id}; {exc}") from None
    if calendar.get(event_id) is not None:
        raise ProviderError(f"Test event remains after deletion: {event_id}")


def reconcile(service):
    """Read external state and resolve known completed operations. Never invent success."""
    result = {"confirmed": 0, "cancelled": 0, "needs_review": []}
    with service.store.connection() as db:
        bookings = [dict(r) for r in db.execute("SELECT * FROM bookings WHERE status IN ('pending','cancel_pending','confirmed')").fetchall()]
    for booking in bookings:
        if booking["client"] != service.config["client_id"]:
            continue
        try:
            event = service.calendar.get(booking["id"])
            if booking["status"] == "pending" and event and service.event_matches(event, booking):
                service.store.set_status(booking["id"], "confirmed")
                result["confirmed"] += 1
            elif booking["status"] == "cancel_pending" and event is None:
                service.store.set_status(booking["id"], "cancelled")
                result["cancelled"] += 1
            elif booking["status"] == "confirmed" and event and service.event_matches(event, booking):
                continue
            else:
                result["needs_review"].append({"reference": booking["id"], "status": booking["status"],
                    "reason": "event_missing" if event is None else "event_changed_or_cancellation_incomplete"})
        except ProviderError:
            result["needs_review"].append({"reference": booking["id"], "status": booking["status"], "reason": "provider_unavailable"})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "check-calendar", "check-calendar-write", "reconcile", "backup"))
    parser.add_argument("--output")
    args = parser.parse_args()
    try:
        settings = Settings.load()
        if args.command == "check-calendar":
            calendar = GoogleCalendar.from_env(settings.env)
            start = now_utc()
            calendar.busy(start, start + timedelta(days=1))
            print("PASS: Google free/busy access works. Event-write permission is not tested. No event was created.")
            return
        if args.command == "check-calendar-write":
            calendar = GoogleCalendar.from_env(settings.env)
            check_calendar_write(calendar)
            print("PASS: Google event creation, reading, and deletion work. Test event was removed.")
            return
        if not settings.database.exists():
            raise ValueError("No runtime database exists yet. Start the worker after configuring the accounts.")
        store = Store(settings.database)
        if args.command == "status":
            print(json.dumps(status(store), indent=2))
        elif args.command == "backup":
            if not args.output:
                raise ValueError("--output is required")
            output = Path(args.output).resolve()
            if output == settings.database.resolve() or output.exists():
                raise ValueError("Choose a new backup path; existing files are never overwritten")
            output.parent.mkdir(parents=True, exist_ok=True)
            # SQLite's online backup API creates a consistent snapshot even during writes.
            with store.connection() as source:
                with closing(sqlite3.connect(output)) as destination:
                    source.backup(destination)
            print("Backup created. It contains customer data; keep it private.")
        else:
            if settings.dry_run:
                raise ValueError("Reconciliation requires a configured live deployment")
            calendar = GoogleCalendar.from_env(settings.env)
            with exclusive_worker(settings.database):
                print(json.dumps(reconcile(BookingService(settings.config, store, calendar)), indent=2))
    except (ValueError, ProviderError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
