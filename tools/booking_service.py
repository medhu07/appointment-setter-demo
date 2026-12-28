"""Availability and idempotent bookings, independent from WhatsApp and AI."""
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from tools.availability import available_slots, day_range, service_by_id
from tools.domain import BookingError, ProviderError, instant, now_utc


class BookingService:
    def __init__(self, config, store, calendar, clock=now_utc):
        self.config, self.store, self.calendar, self.clock = config, store, calendar, clock
        store.bind(config["client_id"], getattr(calendar, "calendar_id", "demo"))

    def slots(self, service_id, day_text, exclude=None):
        if self.store.is_paused(self.config["client_id"]):
            return []
        if self.store.is_closed_day(self.config["client_id"], day_text):
            return []
        # Validate the date/rules before spending a provider request.
        candidates = available_slots(self.config, service_id, day_text, [], self.clock())
        if not candidates:
            return []
        day = date.fromisoformat(day_text)
        start, end = day_range(day, ZoneInfo(self.config["timezone"]))
        busy = self.calendar.busy(start, end) + self.store.busy(self.config["client_id"], exclude)
        return available_slots(self.config, service_id, day_text, busy, self.clock())

    def event_matches(self, event, booking):
        try:
            return (event["id"] == booking["id"]
                    and event["extendedProperties"]["private"]["booking_id"] == booking["id"]
                    and event["extendedProperties"]["private"]["client_id"] == booking["client"]
                    and instant(event["start"]["dateTime"]) == instant(booking["start"])
                    and instant(event["end"]["dateTime"]) == instant(booking["end"])
                    and (not getattr(self.calendar, "invite_attendees", False) or not booking["email"]
                         or any(a.get("email", "").lower() == booking["email"].lower()
                                for a in event.get("attendees", []))))
        except (KeyError, TypeError, ValueError):
            return False

    def verify_current(self, booking):
        """Do not show a local appointment as current after an external calendar edit."""
        event = self.calendar.get(booking["id"])
        if event is None and booking["status"] == "cancel_pending":
            self.store.set_status(booking["id"], "cancelled")
            return False
        if event is None or not self.event_matches(event, booking):
            raise BookingError(
                "An appointment's calendar record has changed and needs review. "
                f"Please contact {self.config['support_contact']} with reference {booking['id']}. "
                "We cannot confirm its current time.")
        return True

    def upcoming(self, customer):
        bookings = self.store.customer_bookings(self.config["client_id"], customer)
        result = []
        for booking in bookings:
            if instant(booking["end"]) > self.clock() and self.verify_current(booking):
                result.append(booking)
            if len(result) == 10:
                break
        return result

    def confirm(self, booking_id, customer, service_id, slot, name, email=""):
        service = service_by_id(self.config, service_id)
        existing = self.store.booking(booking_id)
        if existing:
            if (existing["customer"] != customer or existing["client"] != self.config["client_id"]
                    or existing["service"] != service_id or existing["start"] != slot["start"]
                    or existing["name"] != name or existing["email"] != email):
                raise BookingError("Booking details do not match. Send START to begin again.")
            if existing["status"] == "confirmed":
                self.verify_current(existing)
                return existing
            if existing["status"] != "pending":
                raise BookingError("This request is no longer active. Send START to choose a new time.")
            booking = existing
        else:
            # Do not trust client-supplied duration or reservation boundaries.
            day = instant(slot["start"]).astimezone(ZoneInfo(self.config["timezone"])).date().isoformat()
            valid = next((s for s in available_slots(self.config, service_id, day, [], self.clock()) if s["start"] == slot["start"]), None)
            if valid is None:
                raise BookingError("That time is no longer bookable. Send START to choose another time.")
            booking = self.store.reserve({"id": booking_id, "client": self.config["client_id"],
                "customer": customer, "service": service_id, "name": name, "email": email, **valid})
        # A previous request may have succeeded at Google but timed out locally.
        event = self.calendar.get(booking_id)
        if event is not None:
            if not self.event_matches(event, booking):
                raise ProviderError("Calendar event differs from reservation; operator review required")
            self.store.set_status(booking_id, "confirmed")
            return self.store.booking(booking_id)
        day = instant(booking["start"]).astimezone(ZoneInfo(self.config["timezone"])).date().isoformat()
        if not any(s["start"] == booking["start"] for s in self.slots(service_id, day, exclude=booking_id)):
            self.store.set_status(booking_id, "failed")
            raise BookingError("That time is no longer available. Send START to choose a new time.")
        payload = {"id": booking_id,
            "summary": f"{service['name']} — {name}",
            "location": self.config["location"],
            "description": f"Booking reference: {booking_id}. Customer email: {email or 'not provided'}. Managed by appointment setter.",
            "start": {"dateTime": booking["start"], "timeZone": self.config["timezone"]},
            "end": {"dateTime": booking["end"], "timeZone": self.config["timezone"]},
            "extendedProperties": {"private": {"booking_id": booking_id, "client_id": booking["client"]}}}
        if getattr(self.calendar, "invite_attendees", False) and booking["email"]:
            payload["attendees"] = [{"email": booking["email"]}]
        event = self.calendar.create(payload)
        if not self.event_matches(event, booking):
            raise ProviderError("Google booking result needs reconciliation")
        self.store.set_status(booking_id, "confirmed")
        return self.store.booking(booking_id)

    def cancel(self, customer, booking_id):
        booking = self.store.booking(booking_id, customer)
        if not booking or booking["client"] != self.config["client_id"]:
            raise BookingError("That booking was not found for your WhatsApp number.")
        if booking["status"] == "cancelled":
            return booking
        if booking["status"] not in ("confirmed", "cancel_pending"):
            raise BookingError("This booking needs staff assistance.")
        if booking["status"] == "confirmed":
            cutoff = timedelta(minutes=self.config["booking_rules"]["cancellation_notice_minutes"])
            if instant(booking["start"]) - self.clock() < cutoff:
                raise BookingError(f"The cancellation deadline has passed. Contact {self.config['support_contact']}.")
            self.store.set_status(booking_id, "cancel_pending")
        event = self.calendar.get(booking_id)
        if event is not None:
            if not self.event_matches(event, booking):
                raise ProviderError("Calendar event changed; operator review required before cancellation")
            self.calendar.delete(booking_id)
        self.store.set_status(booking_id, "cancelled")
        return self.store.booking(booking_id)
