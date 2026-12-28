"""Local appointment setter showcase. WhatsApp messages are never sent.

Run: python -m tools.demo_web --port 8765
Open: http://127.0.0.1:8765
Add --google on a dedicated test calendar to demonstrate real Google events.
"""
import argparse
from datetime import timedelta
from http.cookies import SimpleCookie
import json
from pathlib import Path
import secrets
import threading
import uuid
from urllib.parse import parse_qs, urlencode
from zoneinfo import ZoneInfo

from tools.booking_service import BookingService
from tools.booking_store import Store
from tools.availability import service_by_id
from tools.calendar_client import DemoCalendar, GoogleCalendar
from tools.check_setup import ROOT, load_env, validate_config
from tools.client_registry import ClientRegistry
from tools.domain import instant, now_utc, stamp
from tools.worker import Processor


STATIC = ROOT / "demo"
DATABASE = ROOT / "data" / "demo_showcase.sqlite3"
GOOGLE_DATABASE = ROOT / "data" / "demo_google.sqlite3"
CONFIG = ROOT / "config" / "clients" / "demo.json"


def calendar_stamp(value):
    return instant(value).strftime("%Y%m%dT%H%M%SZ")


def ics_text(value):
    return str(value).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


class CaptureSender:
    def __init__(self):
        self.latest = {}

    def send(self, customer, body):
        self.latest[customer] = body
        return "demo-" + uuid.uuid4().hex


class DemoWeb:
    def __init__(self, config_path=CONFIG, database=DATABASE, calendar=None):
        self.config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        errors = validate_config(self.config)
        if errors:
            raise ValueError("; ".join(errors))
        self.zone = ZoneInfo(self.config["timezone"])
        self.store = Store(database)
        self.clients = ClientRegistry(Path(database).parent / "clients.sqlite3")
        self.calendar = calendar if calendar is not None else DemoCalendar(self.store)
        self.mode = "google" if calendar is not None else "sample"
        self.service = BookingService(self.config, self.store, self.calendar)
        self.sender = CaptureSender()
        self.processor = Processor(self.service, self.sender)
        self.lock = threading.Lock()
        if self.mode == "sample":
            self.seed_busy_event()

    def seed_busy_event(self):
        existing = self.calendar.get("samplebusy")
        if existing and existing["end"]["dateTime"] > stamp(now_utc()):
            return
        if existing:
            self.calendar.delete("samplebusy")
        today = now_utc().astimezone(self.zone).date()
        for offset in range(1, self.config["booking_rules"]["maximum_advance_days"] + 1):
            day = (today + timedelta(days=offset)).isoformat()
            slots = self.service.slots(self.config["services"][0]["id"], day)
            late = next((s for s in slots if instant(s["start"]).astimezone(self.zone).hour == 11), None)
            if late:
                start = late["start"]
                end = stamp(instant(start) + timedelta(minutes=45))
                self.calendar.create({"id": "samplebusy", "summary": "Existing calendar event (busy)",
                                      "start": {"dateTime": start}, "end": {"dateTime": end}})
                return

    @staticmethod
    def response(start_response, status, body, content_type, cookie=None):
        headers = [("Content-Type", content_type), ("Content-Length", str(len(body))),
                   ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer")]
        if cookie:
            headers.append(("Set-Cookie", cookie))
        start_response(status, headers)
        return [body]

    def identity(self, environ):
        cookie = SimpleCookie()
        try:
            cookie.load(environ.get("HTTP_COOKIE", ""))
        except Exception:
            pass
        token = cookie.get("demo_session")
        if token and len(token.value) == 32 and all(c in "0123456789abcdef" for c in token.value):
            return "demo-" + token.value, None
        value = secrets.token_hex(16)
        return "demo-" + value, f"demo_session={value}; HttpOnly; SameSite=Strict; Path=/"

    def choices(self, state):
        if self.store.is_paused(self.config["client_id"]):
            return [{"label": "Try booking while closed", "value": "START"}]
        step = state.get("step")
        if step == "service":
            return [{"label": service["name"], "value": str(i)} for i, service in enumerate(self.config["services"], 1)]
        if step == "date":
            today = now_utc().astimezone(self.zone).date()
            result = []
            for offset in range(1, self.config["booking_rules"]["maximum_advance_days"] + 1):
                day = (today + timedelta(days=offset)).isoformat()
                if self.service.slots(state["service"], day):
                    result.append({"label": (today + timedelta(days=offset)).strftime("%a %d %b"), "value": day})
                if len(result) == 5:
                    break
            return result
        if step == "slot":
            limit = self.config["booking_rules"]["maximum_slots_per_message"]
            page = state["slots"][state["offset"]:state["offset"] + limit]
            result = [{"label": self.processor.conversation.when(slot["start"]), "value": str(i)}
                      for i, slot in enumerate(page, 1)]
            if state["offset"] + limit < len(state["slots"]):
                result.append({"label": "More times →", "value": "MORE"})
            result.append({"label": "Choose another date", "value": "DATE"})
            return result
        if step in ("confirm", "cancel_confirm"):
            return [{"label": "Yes, confirm" if step == "confirm" else "Yes, cancel appointment", "value": "YES"},
                    {"label": "Start over" if step == "confirm" else "Keep appointment", "value": "START" if step == "confirm" else "NO"}]
        if step == "cancel_pick":
            result = []
            for i, booking_id in enumerate(state["bookings"], 1):
                booking = self.store.booking(booking_id)
                label = self.processor.conversation.when(booking["start"]) if booking else f"Appointment {i}"
                result.append({"label": label, "value": str(i)})
            return result
        if step == "name":
            return [{"label": "Choose another date", "value": "DATE"}]
        if step == "service":
            return [{"label": "My appointments", "value": "BOOKINGS"}]
        return [{"label": "Start a booking", "value": "START"},
                {"label": "My appointments", "value": "BOOKINGS"},
                {"label": "Cancel an appointment", "value": "CANCEL"}]

    def snapshot(self, customer, reply=None):
        state = self.store.state(self.config["client_id"], customer, now_utc().timestamp())
        calendar_actions = None
        if state.get("step") == "done":
            booking = self.store.booking(state.get("booking_id", ""), customer)
            if booking and booking["status"] == "confirmed":
                title = f"{service_by_id(self.config, booking['service'])['name']} at {self.config['business_name']}"
                params = {"action": "TEMPLATE", "text": title,
                          "dates": f"{calendar_stamp(booking['start'])}/{calendar_stamp(booking['end'])}",
                          "details": f"Appointment at {self.config['business_name']}.",
                          "location": self.config["location"]}
                calendar_actions = {"google_url": "https://calendar.google.com/calendar/render?" + urlencode(params),
                                    "ics_url": f"/api/calendar.ics?id={booking['id']}"}
        events = []
        if self.mode == "sample":
            with self.store.connection() as db:
                rows = db.execute("SELECT body FROM demo_events ORDER BY start LIMIT 20").fetchall()
            for row in rows:
                event = json.loads(row["body"])
                if event["end"]["dateTime"] > stamp(now_utc()):
                    events.append({"id": event["id"], "title": event["summary"],
                                   "start": event["start"]["dateTime"], "end": event["end"]["dateTime"]})
        else:
            with self.store.connection() as db:
                bookings = db.execute("SELECT * FROM bookings WHERE client=? AND status='confirmed' ORDER BY start LIMIT 20",
                                      (self.config["client_id"],)).fetchall()
            for booking in bookings:
                if instant(booking["end"]) > now_utc():
                    event = self.calendar.get(booking["id"])
                    if event and self.service.event_matches(event, booking):
                        events.append({"id": event["id"], "title": event["summary"],
                                       "start": event["start"]["dateTime"], "end": event["end"]["dateTime"]})
            for index, (start, end) in enumerate(self.calendar.busy(now_utc(), now_utc() + timedelta(days=14))):
                if not any(instant(e["start"]) == start and instant(e["end"]) == end for e in events):
                    events.append({"id": f"busy-{index}", "title": "Existing Google event (busy)",
                                   "start": stamp(start), "end": stamp(end)})
            events.sort(key=lambda e: e["start"])
        today = now_utc().astimezone(self.zone).date()
        return {"reply": reply, "step": state.get("step", "idle"), "choices": self.choices(state),
                "calendar_actions": calendar_actions,
                "paused": self.store.is_paused(self.config["client_id"]),
                "date_min": today.isoformat(),
                "date_max": (today + timedelta(days=self.config["booking_rules"]["maximum_advance_days"])).isoformat(),
                "events": events, "business": self.config["business_name"], "timezone": self.config["timezone"],
                "services": self.config["services"], "mode": self.mode}

    def __call__(self, environ, start_response):
        path, method = environ.get("PATH_INFO", "/"), environ.get("REQUEST_METHOD", "GET")
        customer, cookie = self.identity(environ)
        if method == "GET" and path in ("/", "/demo.css", "/demo.js"):
            filename = {"/": "index.html", "/demo.css": "demo.css", "/demo.js": "demo.js"}[path]
            content_type = {"index.html": "text/html", "demo.css": "text/css", "demo.js": "text/javascript"}[filename]
            return self.response(start_response, "200 OK", (STATIC / filename).read_bytes(), content_type + "; charset=utf-8", cookie)
        if method == "GET" and path == "/api/calendar.ics":
            booking_id = parse_qs(environ.get("QUERY_STRING", "")).get("id", [""])[0]
            booking = self.store.booking(booking_id, customer)
            if not booking or booking["status"] != "confirmed":
                return self.response(start_response, "404 Not Found", b"not found", "text/plain; charset=utf-8", cookie)
            try:
                if not self.service.verify_current(booking):
                    raise ValueError
            except Exception:
                return self.response(start_response, "409 Conflict", b"calendar event changed", "text/plain; charset=utf-8", cookie)
            title = f"{service_by_id(self.config, booking['service'])['name']} at {self.config['business_name']}"
            lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Appointment Setter Demo//EN",
                     "BEGIN:VEVENT", f"UID:{booking['id']}@appointment-setter-demo",
                     f"DTSTAMP:{calendar_stamp(now_utc())}", f"DTSTART:{calendar_stamp(booking['start'])}",
                     f"DTEND:{calendar_stamp(booking['end'])}", f"SUMMARY:{ics_text(title)}",
                     f"LOCATION:{ics_text(self.config['location'])}", "END:VEVENT", "END:VCALENDAR", ""]
            return self.response(start_response, "200 OK", "\r\n".join(lines).encode("utf-8"), "text/calendar; charset=utf-8", cookie)
        if path not in ("/api/state", "/api/message", "/api/reset", "/api/clients", "/api/clinic-status"):
            return self.response(start_response, "404 Not Found", b"not found", "text/plain; charset=utf-8")
        if method == "GET" and path == "/api/state":
            payload = self.snapshot(customer)
        elif method == "POST" and path in ("/api/message", "/api/reset", "/api/clients", "/api/clinic-status"):
            origin = environ.get("HTTP_ORIGIN")
            host = environ.get("HTTP_HOST", "")
            if origin and origin not in (f"http://{host}", f"https://{host}"):
                return self.response(start_response, "403 Forbidden", b"forbidden", "text/plain; charset=utf-8")
            if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
                return self.response(start_response, "415 Unsupported Media Type", b"JSON required", "text/plain; charset=utf-8")
            try:
                size = int(environ.get("CONTENT_LENGTH", "0"))
                if not 0 <= size <= 4096:
                    raise ValueError
                data = json.loads(environ["wsgi.input"].read(size))
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, TypeError, KeyError):
                return self.response(start_response, "400 Bad Request", b"Invalid JSON", "text/plain; charset=utf-8")
            with self.lock:
                if path == "/api/clients":
                    try:
                        client_id = self.clients.add(data.get("name", ""), data.get("email", ""), data.get("phone", ""))
                    except (ValueError, TypeError, AttributeError):
                        return self.response(start_response, "400 Bad Request", b"Enter a valid name, email, and international phone number", "text/plain; charset=utf-8")
                    payload = {"saved": True, "client_id": client_id}
                elif path == "/api/clinic-status":
                    if type(data.get("paused")) is not bool:
                        return self.response(start_response, "400 Bad Request", b"paused must be true or false", "text/plain; charset=utf-8")
                    self.store.set_paused(self.config["client_id"], data["paused"])
                    payload = self.snapshot(customer)
                elif path == "/api/reset":
                    if self.mode == "google":
                        with self.store.connection() as db:
                            bookings = db.execute("SELECT * FROM bookings WHERE client=? AND status IN ('pending','confirmed','cancel_pending')",
                                                  (self.config["client_id"],)).fetchall()
                        for booking in bookings:
                            event = self.calendar.get(booking["id"])
                            if event:
                                if not self.service.event_matches(event, booking):
                                    return self.response(start_response, "409 Conflict", b"A demo event changed; review it in Google Calendar", "text/plain; charset=utf-8")
                                self.calendar.delete(booking["id"])
                    with self.store.connection(write=True) as db:
                        for table in ("bookings", "sessions", "inbox", "outbox", "identities", "delivery", "demo_events"):
                            db.execute(f"DELETE FROM {table}")
                    self.sender.latest.clear()
                    if self.mode == "sample":
                        self.seed_busy_event()
                    payload = self.snapshot(customer, "Demo reset. Send START to book an appointment.")
                else:
                    body = data.get("body")
                    if not isinstance(body, str) or not 1 <= len(body.strip()) <= 500:
                        return self.response(start_response, "400 Bad Request", b"Message must be 1-500 characters", "text/plain; charset=utf-8")
                    self.sender.latest.pop(customer, None)
                    self.store.enqueue(uuid.uuid4().hex, self.config["client_id"], customer, body.strip(), now_utc().timestamp())
                    for _ in range(10):
                        self.processor.tick()
                        if customer in self.sender.latest:
                            break
                    reply = self.sender.latest.pop(customer, None)
                    if reply is None:
                        return self.response(start_response, "503 Service Unavailable", b"Try again shortly", "text/plain; charset=utf-8")
                    payload = self.snapshot(customer, reply)
        else:
            return self.response(start_response, "405 Method Not Allowed", b"method not allowed", "text/plain; charset=utf-8")
        return self.response(start_response, "200 OK", json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8", cookie)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--google", action="store_true", help="Use the configured test Google Calendar and a separate demo database")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        raise SystemExit("Port must be between 1 and 65535")
    from waitress import serve
    if args.google:
        env = load_env(ROOT / ".env")
        calendar = GoogleCalendar(env.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""), env.get("GOOGLE_CALENDAR_ID", ""))
        showcase = DemoWeb(database=GOOGLE_DATABASE, calendar=calendar)
        description = "test Google Calendar; no WhatsApp messages"
    else:
        showcase = DemoWeb()
        description = "sample calendar; no Google or WhatsApp calls"
    print(f"Demo ready at http://127.0.0.1:{args.port} — {description}.", flush=True)
    serve(showcase, host="127.0.0.1", port=args.port, threads=1)


if __name__ == "__main__":
    main()
