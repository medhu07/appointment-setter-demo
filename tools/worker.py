"""Durable single-consumer worker. Run: python -m tools.worker"""
from contextlib import contextmanager
import json
import logging
import os
import time

from tools.booking_service import BookingService
from tools.booking_store import Store
from tools.calendar_client import GoogleCalendar
from tools.conversation import Conversation
from tools.domain import BookingError, now_utc
from tools.settings import Settings
from tools.whatsapp_client import WhatsAppClient

LOG = logging.getLogger(__name__)


@contextmanager
def exclusive_worker(database):
    """OS lock survives crashes safely; a file's existence is not treated as a lock."""
    path = str(database) + ".worker.lock"
    with open(path, "a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Another worker is already using this database") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class Processor:
    def __init__(self, service, sender, clock=now_utc):
        self.service, self.store, self.sender, self.clock = service, service.store, sender, clock
        self.conversation = Conversation(service)

    def tick(self):
        now = self.clock().timestamp()
        worked = False
        job = self.store.next_job("inbox", now)
        if job is not None:
            worked = True
            if (job["sent"] + 23 * 3600 <= now or job["sent"] > now + 300
                    or job["client"] != self.service.config["client_id"]):
                self.store.expire("inbox", job["id"])
            else:
                state = self.store.state(job["client"], job["customer"], now)
                try:
                    if job["body"] == "__UNSUPPORTED_MEDIA__":
                        reply = "Please send text for appointment booking. Send START to begin or HELP for assistance."
                    else:
                        state, reply = self.conversation.respond(job["customer"], job["body"], state)
                    self.store.finish_message(job, state, reply, now, self.conversation.whatsapp_choices(state))
                except BookingError as exc:
                    self.store.finish_message(job, state, str(exc), now)
                except Exception as exc:
                    # Persist safe error categories only; never log provider response bodies.
                    self.store.defer("inbox", job, type(exc).__name__, now)
                    LOG.warning("Inbound processing deferred (%s)", type(exc).__name__)
                    if job["attempts"] >= 7:
                        self.store.failure_reply(job, "We could not verify this request. An appointment may still be pending. "
                            f"Please contact {self.service.config['support_contact']} before booking again.")
        outgoing = self.store.next_job("outbox", now)
        if outgoing is not None:
            worked = True
            if outgoing["expires"] <= now:
                self.store.expire("outbox", outgoing["id"])
            else:
                try:
                    if outgoing["choices"] and hasattr(self.sender, "send_interactive"):
                        provider_id = self.sender.send_interactive(outgoing["customer"], outgoing["body"], json.loads(outgoing["choices"]))
                    else:
                        provider_id = self.sender.send(outgoing["customer"], outgoing["body"])
                    self.store.sent(outgoing["id"], provider_id)
                except Exception as exc:
                    self.store.defer("outbox", outgoing, type(exc).__name__, now)
                    LOG.warning("Outbound delivery deferred (%s)", type(exc).__name__)
        return worked


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.load()
    if settings.dry_run:
        raise SystemExit("DRY_RUN=true: use python -m tools.simulate. The live worker will not send messages.")
    store = Store(settings.database)
    service = BookingService(settings.config, store, GoogleCalendar.from_env(settings.env))
    processor = Processor(service, WhatsAppClient(settings.env))
    with exclusive_worker(settings.database):
        LOG.info("Booking worker started")
        try:
            while True:
                if not processor.tick():
                    time.sleep(1)
        except KeyboardInterrupt:
            LOG.info("Worker stopped")


if __name__ == "__main__":
    main()
