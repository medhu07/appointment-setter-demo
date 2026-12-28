"""Google Calendar adapter and persistent offline calendar with the same contract."""
import json
from datetime import timedelta
from urllib.parse import quote

from tools.domain import ProviderError, instant, overlaps, stamp, now_utc


class DemoCalendar:
    def __init__(self, store):
        self.store = store

    def busy(self, start, end):
        with self.store.connection() as db:
            rows = db.execute("SELECT start,end FROM demo_events").fetchall()
        return [(instant(r["start"]), instant(r["end"])) for r in rows
                if overlaps(start, end, instant(r["start"]), instant(r["end"]))]

    def get(self, event_id):
        with self.store.connection() as db:
            row = db.execute("SELECT body FROM demo_events WHERE id=?", (event_id,)).fetchone()
        return json.loads(row["body"]) if row else None

    def create(self, event):
        with self.store.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO demo_events VALUES(?,?,?,?)",
                       (event["id"], event["start"]["dateTime"], event["end"]["dateTime"], json.dumps(event)))
        return self.get(event["id"])

    def delete(self, event_id):
        with self.store.connection(write=True) as db:
            db.execute("DELETE FROM demo_events WHERE id=?", (event_id,))


class GoogleCalendar:
    BASE = "https://www.googleapis.com/calendar/v3"

    def __init__(self, credentials_json, calendar_id, session=None, invite_attendees=False):
        if not calendar_id:
            raise ValueError("GOOGLE_CALENDAR_ID is required")
        self.calendar_id = calendar_id
        self.invite_attendees = invite_attendees
        self.events = f"{self.BASE}/calendars/{quote(calendar_id, safe='')}/events"
        if session is None:
            from google.oauth2 import service_account
            from google.auth.transport.requests import AuthorizedSession
            try:
                info = json.loads(credentials_json)
                credentials = service_account.Credentials.from_service_account_info(info, scopes=[
                    "https://www.googleapis.com/auth/calendar.events",
                    "https://www.googleapis.com/auth/calendar.freebusy",
                ])
                session = AuthorizedSession(credentials)
            except Exception:
                raise ValueError("Invalid Google service account credentials") from None
        self.session = session

    @classmethod
    def from_env(cls, env):
        """Use a business owner's OAuth grant for invitations; service accounts are demo-only."""
        if env.get("GOOGLE_AUTH_MODE", "service_account") == "oauth":
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.credentials import Credentials
            required = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN")
            if any(not env.get(key) for key in required):
                raise ValueError("Complete Google OAuth authorization before enabling customer invitations")
            credentials = Credentials(token=None, refresh_token=env["GOOGLE_OAUTH_REFRESH_TOKEN"],
                token_uri="https://oauth2.googleapis.com/token", client_id=env["GOOGLE_OAUTH_CLIENT_ID"],
                client_secret=env["GOOGLE_OAUTH_CLIENT_SECRET"],
                scopes=["https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"])
            return cls("", env.get("GOOGLE_CALENDAR_ID", ""), AuthorizedSession(credentials), invite_attendees=True)
        if env.get("GOOGLE_AUTH_MODE", "service_account") != "service_account":
            raise ValueError("GOOGLE_AUTH_MODE must be service_account or oauth")
        return cls(env.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""), env.get("GOOGLE_CALENDAR_ID", ""))

    def request(self, method, url, body=None, allowed=()):
        try:
            response = self.session.request(method, url, json=body, timeout=(10, 30))
            if response.status_code in allowed:
                return response.status_code, None
            if not 200 <= response.status_code < 300:
                raise ProviderError(f"Google Calendar returned HTTP {response.status_code}")
            return response.status_code, response.json() if response.content else {}
        except ProviderError:
            raise
        except Exception:
            raise ProviderError("Google Calendar request failed; reconciliation may be required") from None

    def busy(self, start, end):
        _, payload = self.request("POST", f"{self.BASE}/freeBusy", {
            "timeMin": stamp(start), "timeMax": stamp(end), "items": [{"id": self.calendar_id}]})
        try:
            calendar = payload["calendars"][self.calendar_id]
            if calendar.get("errors"):
                raise ValueError
            result = [(instant(b["start"]), instant(b["end"])) for b in calendar["busy"]]
            if any(a >= b for a, b in result):
                raise ValueError
            return result
        except (KeyError, TypeError, ValueError):
            raise ProviderError("Google Calendar availability could not be verified") from None

    def get(self, event_id):
        status, event = self.request("GET", f"{self.events}/{quote(event_id, safe='')}", allowed=(404, 410))
        if status == 404:
            # Google may use 404 for an inaccessible calendar, not just a missing event.
            # Never treat access loss as a successful cancellation or safe absence.
            now = now_utc()
            self.busy(now, now + timedelta(minutes=1))
        if status in (404, 410) or event.get("status") == "cancelled":
            return None
        return event

    def create(self, event):
        url = self.events + ("?sendUpdates=all" if event.get("attendees") else "")
        status, response = self.request("POST", url, event, allowed=(409,))
        if status == 409:
            response = self.get(event["id"])
            if response is None:
                raise ProviderError("Google event ID conflict; operator review required")
        return response

    def delete(self, event_id):
        url = f"{self.events}/{quote(event_id, safe='')}"
        if self.invite_attendees:
            url += "?sendUpdates=all"
        status, _ = self.request("DELETE", url, allowed=(404, 410))
        if status == 404:
            now = now_utc()
            self.busy(now, now + timedelta(minutes=1))
