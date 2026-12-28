"""Guided WhatsApp conversation; selections are explicit and persisted by the worker."""
from datetime import datetime, time, timedelta
import re
import uuid
from zoneinfo import ZoneInfo

from tools.availability import service_by_id
from tools.check_setup import DAYS
from tools.domain import BookingError, instant


class Conversation:
    def __init__(self, service):
        self.service = service
        self.config = service.config
        self.zone = ZoneInfo(self.config["timezone"])

    def when(self, start):
        return instant(start).astimezone(self.zone).strftime("%a %d %b %Y, %H:%M") + f" ({self.config['timezone']})"

    def chat_opening(self, now):
        local = now.astimezone(self.zone)
        closed_dates = set(self.config["closed_dates"])
        for offset in range(366):
            day = local.date() + timedelta(days=offset)
            if day.isoformat() in closed_dates or self.service.store.is_closed_day(self.config["client_id"], day.isoformat()):
                continue
            for opening, closing in self.config["weekly_hours"][DAYS[day.weekday()]]:
                start = datetime.combine(day, time.fromisoformat(opening), self.zone)
                end = datetime.combine(day, time.fromisoformat(closing), self.zone)
                if start <= local < end:
                    return None
                if start > local:
                    return start
        return None

    def whatsapp_choices(self, state):
        """Snapshot of tappable options for one persisted outbound reply."""
        step = state.get("step")
        if step == "service":
            return [{"id": str(i), "title": s["name"]} for i, s in enumerate(self.config["services"], 1)]
        if step == "date":
            today = self.service.clock().astimezone(self.zone).date()
            days = []
            for offset in range(self.config["booking_rules"]["maximum_advance_days"] + 1):
                day = today + timedelta(days=offset)
                if (day.isoformat() not in self.config["closed_dates"]
                        and not self.service.store.is_closed_day(self.config["client_id"], day.isoformat())
                        and self.config["weekly_hours"][DAYS[day.weekday()]]):
                    days.append({"id": day.isoformat(), "title": day.strftime("%a %d %b")})
                if len(days) == 3:
                    break
            return days
        if step == "slot":
            limit = self.config["booking_rules"]["maximum_slots_per_message"]
            page = state["slots"][state["offset"]:state["offset"] + limit]
            choices = [{"id": str(i), "title": self.when(slot["start"]).split(" (", 1)[0]}
                       for i, slot in enumerate(page[:8], 1)]
            if state["offset"] + limit < len(state["slots"]):
                choices.append({"id": "MORE", "title": "More times"})
            choices.append({"id": "DATE", "title": "Another date"})
            return choices
        if step == "confirm":
            return [{"id": "YES", "title": "Confirm"}, {"id": "START", "title": "Start over"}]
        if step == "cancel_pick":
            return [{"id": str(i), "title": f"Appointment {i}"} for i in range(1, len(state["bookings"]) + 1)]
        if step == "cancel_confirm":
            return [{"id": "YES", "title": "Cancel"}, {"id": "NO", "title": "Keep booking"}]
        if step in ("name", "email"):
            return []
        if step == "closed":
            return []
        return [{"id": "START", "title": "Book"}, {"id": "BOOKINGS", "title": "My bookings"},
                {"id": "CANCEL", "title": "Cancel booking"}]

    def menu(self):
        services = "\n".join(f"{i}. {s['name']} — {s['duration_minutes']} min" for i, s in enumerate(self.config["services"], 1))
        privacy = self.config.get("privacy_notice_url")
        return ({"step": "service"},
            f"Welcome to {self.config['business_name']}! Choose a service by replying with its number:\n\n{services}\n\n"
            "We use your name, email, and WhatsApp identity to manage this booking. Please do not send medical or sensitive details.\n"
            + (f"Privacy: {privacy}\n" if privacy else "")
            + "Commands: START, BOOKINGS, CANCEL, HELP, STOP.")

    @staticmethod
    def choice(text, length):
        if text.isascii() and text.isdecimal() and 1 <= int(text) <= length:
            return int(text) - 1
        raise BookingError("Please reply with one of the listed numbers, or send START.")

    def slots_message(self, state):
        limit = self.config["booking_rules"]["maximum_slots_per_message"]
        offset = state.get("offset", 0)
        page = state["slots"][offset:offset + limit]
        lines = [f"{i}. {self.when(s['start'])}" for i, s in enumerate(page, 1)]
        more = " Send MORE for later times." if offset + limit < len(state["slots"]) else ""
        return (f"Available times for {service_by_id(self.config, state['service'])['name']}:\n\n"
                + "\n".join(lines) + f"\n\nReply with a number.{more} Send DATE to choose another day. "
                f"Times are not held and this offer expires in {self.config['booking_rules']['offer_expiry_minutes']} minutes.")

    def respond(self, customer, text, state):
        state = dict(state)
        text = text.strip()
        command = text.upper()
        now = self.service.clock()
        if command == "STOP":
            return {"step": "stopped"}, "Booking conversation stopped. Send START whenever you want to book again."
        if self.service.store.is_paused(self.config["client_id"]):
            return {"step": "closed"}, f"{self.config['business_name']} is closed right now. Please check back tomorrow."
        if command == "HELP":
            return state, (f"For assistance contact {self.config['support_contact']}. "
                           "Send START to book, BOOKINGS to see appointments, CANCEL to cancel, or STOP to end this chat. "
                           "No staff notification has been sent.")
        local_day = now.astimezone(self.zone).date().isoformat()
        if self.service.store.is_closed_day(self.config["client_id"], local_day) and (state.get("step") in (None, "closed") or command in ("START", "HI", "HELLO", "BOOK")):
            opening = self.chat_opening(now)
            when = opening.strftime("%a %d %b at %H:%M") if opening else "our next open day"
            return {"step": "closed"}, f"We are closed today. Please message us again {when} ({self.config['timezone']})."
        if self.config["booking_rules"].get("after_hours_mode", "allow") == "closed" and (state.get("step") in (None, "closed") or command in ("START", "HI", "HELLO", "BOOK")):
            opening = self.chat_opening(now)
            if opening is not None:
                when = opening.strftime("%a %d %b at %H:%M")
                return {"step": "closed"}, f"Bookings are closed right now. Please message us again {when} ({self.config['timezone']})."
        if command in ("START", "HI", "HELLO", "BOOK"):
            return self.menu()
        if state.get("step") == "stopped":
            return state, "This conversation is stopped. Send START to book again."
        if command in ("BOOKINGS", "CANCEL"):
            bookings = self.service.upcoming(customer)
            if not bookings:
                return {}, "You have no upcoming confirmed appointments. Send START to book."
            listing = "\n".join(f"{i}. {self.when(b['start'])} — {service_by_id(self.config,b['service'])['name']}"
                                + (" (cancellation pending)" if b['status'] == 'cancel_pending' else "")
                                + f"\nRef: {b['id']}"
                                for i, b in enumerate(bookings[:10], 1))
            if command == "BOOKINGS":
                return state, listing + "\nSend CANCEL to cancel an appointment, or START to book another."
            return {"step": "cancel_pick", "bookings": [b["id"] for b in bookings[:10]]}, listing + "\nReply with the number to cancel."
        step = state.get("step")
        if step is None:
            return self.menu()
        if step == "service":
            selection = self.choice(text, len(self.config["services"]))
            state = {"step": "date", "service": self.config["services"][selection]["id"]}
            today = now.astimezone(self.zone).date()
            return state, f"What date would you like? Reply YYYY-MM-DD (for example {(today + timedelta(days=1)).isoformat()}). All times use {self.config['timezone']}."
        if command == "DATE" and "service" in state:
            return {"step": "date", "service": state["service"]}, "Enter another date as YYYY-MM-DD."
        if step == "date":
            slots = self.service.slots(state["service"], text)
            if not slots:
                return state, "No appointments are available on that date. Please enter another date as YYYY-MM-DD, or send HELP."
            state.update(step="slot", slots=slots, offset=0, expires=(now + timedelta(minutes=self.config["booking_rules"]["offer_expiry_minutes"])).timestamp())
            return state, self.slots_message(state)
        if step in ("slot", "name", "email", "confirm"):
            # Retry an already-started booking even after its offer expires; reconcile it safely.
            existing = self.service.store.booking(state.get("booking_id", ""), customer)
            if now.timestamp() >= state["expires"] and existing is None:
                return {"step": "date", "service": state["service"]}, "That offer expired. Please enter the date again to refresh availability."
        if step == "slot":
            limit = self.config["booking_rules"]["maximum_slots_per_message"]
            if command == "MORE":
                state["offset"] = state["offset"] + limit if state["offset"] + limit < len(state["slots"]) else 0
                return state, self.slots_message(state)
            page = state["slots"][state["offset"]:state["offset"] + limit]
            state.update(step="name", slot=page[self.choice(text, len(page))], booking_id=uuid.uuid4().hex)
            state.pop("slots", None)
            return state, f"You selected {self.when(state['slot']['start'])}. What name should we use for the appointment?"
        if step == "name":
            if not 2 <= len(text) <= 80 or any(ord(c) < 32 for c in text):
                raise BookingError("Please enter a name between 2 and 80 characters, without line breaks.")
            state.update(step="email", name=text)
            return state, "What email address should we use for your calendar invitation?"
        if step == "email":
            email = text.lower()
            if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                raise BookingError("Please enter a valid email address, such as you@example.com.")
            state.update(step="confirm", email=email)
            s = service_by_id(self.config, state["service"])
            return state, (f"Please confirm:\n{s['name']} ({s['duration_minutes']} min)\n{self.when(state['slot']['start'])}\n"
                           f"Name: {state['name']}\nEmail: {email}\nLocation: {self.config['location']}\n\nReply YES to book, or START to change your selection.")
        if step == "confirm":
            if command != "YES":
                return state, "Reply YES to confirm this appointment, or START to begin again."
            booking = self.service.confirm(state["booking_id"], customer, state["service"], state["slot"], state["name"], state["email"])
            invitation = (f"Calendar invitation requested for {booking['email']}.\n"
                          if getattr(self.service.calendar, "invite_attendees", False) else "")
            return {"step": "done", "booking_id": booking["id"]}, (f"Appointment confirmed!\n{service_by_id(self.config,booking['service'])['name']}\n"
                f"{self.when(booking['start'])}\n{self.config['location']}\nReference: {booking['id']}\n"
                + invitation +
                "Send CANCEL to cancel, BOOKINGS to see appointments, or START to make another booking.")
        if step == "cancel_pick":
            booking_id = state["bookings"][self.choice(text, len(state["bookings"]))]
            booking = self.service.store.booking(booking_id, customer)
            if booking is None:
                raise BookingError("Booking not found. Send CANCEL to refresh your appointments.")
            if not self.service.verify_current(booking):
                return {}, "That appointment has already been cancelled. Send BOOKINGS to refresh your appointments."
            return {"step": "cancel_confirm", "booking_id": booking_id}, f"Cancel the appointment on {self.when(booking['start'])}? Reply YES to cancel or START to keep it."
        if step == "cancel_confirm":
            if command == "NO":
                return {}, "Appointment kept. Send BOOKINGS to view appointments or START to book another time."
            if command != "YES":
                return state, "Reply YES to cancel this appointment, or NO to keep it."
            booking = self.service.cancel(customer, state["booking_id"])
            return {}, f"Appointment cancelled. Reference: {booking['id']}. Send START to book another time."
        return state, "Send START to book, BOOKINGS to view your appointments, CANCEL to cancel, or HELP for assistance."
