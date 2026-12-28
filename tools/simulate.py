"""Offline customer chat using the real booking engine and a persistent demo calendar.

python -m tools.simulate          Interactive chat (no APIs or WhatsApp messages)
python -m tools.simulate --smoke  Temporary end-to-end booking/cancellation check
"""
import argparse
from datetime import timedelta
from pathlib import Path
import tempfile
import sys
import uuid
from zoneinfo import ZoneInfo

from tools.booking_service import BookingService
from tools.booking_store import Store
from tools.calendar_client import DemoCalendar
from tools.domain import now_utc
from tools.settings import Settings
from tools.worker import Processor, exclusive_worker


class DemoSender:
    def __init__(self, echo=True):
        self.messages = []
        self.echo = echo

    def send(self, customer, body):
        self.messages.append((customer, body))
        if self.echo:
            print(f"\nAssistant: {body}\n")
        return "demo-" + uuid.uuid4().hex


def smoke(config, path):
    store = Store(path)
    calendar = DemoCalendar(store)
    service = BookingService(config, store, calendar)
    sender = DemoSender()
    processor = Processor(service, sender)
    customer = "919999999999"
    today = now_utc().astimezone(ZoneInfo(config["timezone"])).date()
    day = next(((today + timedelta(days=n)).isoformat() for n in range(1, config["booking_rules"]["maximum_advance_days"] + 1)
                if service.slots(config["services"][0]["id"], (today + timedelta(days=n)).isoformat())), None)
    if day is None:
        raise SystemExit("No open dates in this client's booking horizon; adjust configuration to run the demo.")
    for body in ("START", "1", day, "1", "Demo Customer", "demo.customer@example.com", "YES", "BOOKINGS", "CANCEL", "1", "YES"):
        print(f"Customer: {body}")
        store.enqueue(uuid.uuid4().hex, config["client_id"], customer, body, now_utc().timestamp())
        processor.tick()
    with store.connection() as db:
        booking = db.execute("SELECT * FROM bookings").fetchall()
        assert len(booking) == 1 and booking[0]["status"] == "cancelled", "Booking/cancellation did not finish"
        assert db.execute("SELECT count(*) FROM demo_events").fetchone()[0] == 0, "Cancelled event remains"
        assert db.execute("SELECT count(*) FROM inbox WHERE status!='done'").fetchone()[0] == 0
    print("PASS: Customer chat -> availability -> booking -> calendar event -> cancellation. No external APIs used.")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    settings = Settings.load()
    print("OFFLINE DEMO — this never sends WhatsApp messages or changes Google Calendar.")
    if args.smoke:
        with tempfile.TemporaryDirectory(prefix="appointment-demo-") as temp:
            smoke(settings.config, Path(temp) / "demo.sqlite3")
        return
    database = settings.database.parent / "simulator.sqlite3"
    if database.resolve() == settings.database.resolve():
        raise SystemExit("Choose a different DATABASE_PATH; simulator storage must be separate from live storage.")
    store = Store(database)
    sender = DemoSender()
    processor = Processor(BookingService(settings.config, store, DemoCalendar(store)), sender)
    print("Type START to begin; /quit to exit. Demo history persists in data/simulator.sqlite3.")
    with exclusive_worker(database):
        while True:
            try:
                body = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nDemo stopped.")
                return
            if body == "/quit":
                return
            if body:
                store.enqueue(uuid.uuid4().hex, settings.config["client_id"], "919999999999", body, now_utc().timestamp())
                processor.tick()


if __name__ == "__main__":
    main()
