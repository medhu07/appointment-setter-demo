"""Meta Cloud API text messages and verified webhook parsing."""
import hashlib
import hmac
import re

from tools.domain import ProviderError

PHONE = re.compile(r"[1-9][0-9]{5,19}")
BSUID = re.compile(r"[A-Z]{2}\.[A-Za-z0-9]{1,128}")


def valid_signature(body, signature, secret):
    if not secret or not isinstance(signature, str):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.encode(), expected.encode())


def parse_webhook(payload, phone_number_id, business_account_id):
    """Return normalized messages/statuses. Unsupported media gets a text-only prompt."""
    messages, statuses = [], []
    if payload.get("object") != "whatsapp_business_account":
        return messages, statuses
    for entry in payload.get("entry", []):
        if entry.get("id") != business_account_id:
            continue
        for change in entry.get("changes", []):
            value = change.get("value", {})
            if change.get("field") != "messages" or value.get("metadata", {}).get("phone_number_id") != phone_number_id:
                continue
            for msg in value.get("messages", []):
                if msg.get("type") == "system":
                    continue
                phone = msg.get("from", "")
                bsuid = msg.get("from_user_id", "")
                if not isinstance(phone, str) or not isinstance(bsuid, str):
                    continue
                phone = phone if PHONE.fullmatch(phone) else ""
                bsuid = bsuid if BSUID.fullmatch(bsuid) else ""
                if not (phone or bsuid) or not isinstance(msg.get("id"), str) or not 1 <= len(msg["id"]) <= 512:
                    continue
                if msg.get("type") == "text":
                    body = msg.get("text", {}).get("body", "")
                elif msg.get("type") == "interactive":
                    interactive = msg.get("interactive", {})
                    body = interactive.get("list_reply", interactive.get("button_reply", {})).get("id", "")
                else:
                    body = "__UNSUPPORTED_MEDIA__"
                if not isinstance(body, str) or len(body) > 4096:
                    body = "__UNSUPPORTED_MEDIA__"
                try:
                    sent = int(msg["timestamp"])
                except (KeyError, TypeError, ValueError):
                    continue
                messages.append({"id": msg["id"], "phone": phone, "bsuid": bsuid, "body": body, "sent": sent})
            for status in value.get("statuses", []):
                if status.get("status") not in ("sent", "delivered", "read", "failed") or not isinstance(status.get("id"), str):
                    continue
                try:
                    statuses.append((status["id"], status["status"], int(status["timestamp"])))
                except (KeyError, ValueError, TypeError):
                    continue
    return messages, statuses


class WhatsAppClient:
    def __init__(self, env, session=None):
        version = env.get("META_GRAPH_API_VERSION", "")
        phone = env.get("WHATSAPP_PHONE_NUMBER_ID", "")
        if not re.fullmatch(r"v\d+\.\d+", version) or not phone.isdecimal() or not env.get("WHATSAPP_ACCESS_TOKEN"):
            raise ValueError("Configure Meta Graph API version, phone-number ID, and access token")
        if session is None:
            import requests
            session = requests.Session()
        self.session = session
        self.url = f"https://graph.facebook.com/{version}/{phone}/messages"
        self.token = env["WHATSAPP_ACCESS_TOKEN"]

    def send(self, customer, body):
        if not isinstance(body, str) or not 1 <= len(body) <= 4096:
            raise ProviderError("WhatsApp reply exceeds allowed length")
        return self._send(customer, {"messaging_product": "whatsapp", "recipient_type": "individual", "type": "text",
                   "text": {"preview_url": False, "body": body}})

    def send_interactive(self, customer, body, choices):
        if (not isinstance(choices, list) or not 1 <= len(choices) <= 10 or not 1 <= len(body) <= 1024
                or any(not isinstance(c, dict) or not isinstance(c.get("id"), str)
                       or not 1 <= len(c["id"]) <= 200 or not isinstance(c.get("title"), str)
                       or not c["title"].strip() for c in choices)
                or len({c["id"] for c in choices}) != len(choices)):
            return self.send(customer, body)
        if len(choices) <= 3:
            interactive = {"type": "button", "body": {"text": body}, "action": {"buttons": [
                {"type": "reply", "reply": {"id": c["id"], "title": c["title"][:20]}} for c in choices]}}
        else:
            interactive = {"type": "list", "body": {"text": body}, "action": {
                "button": "Select option", "sections": [{"title": "Available choices", "rows": [
                    {"id": c["id"], "title": c["title"][:24]} for c in choices]}]}}
        return self._send(customer, {"messaging_product": "whatsapp", "recipient_type": "individual",
                                     "type": "interactive", "interactive": interactive})

    def _send(self, customer, payload):
        if not PHONE.fullmatch(customer) and not BSUID.fullmatch(customer):
            raise ProviderError("Invalid WhatsApp recipient")
        payload["recipient" if BSUID.fullmatch(customer) else "to"] = customer
        try:
            response = self.session.post(self.url, headers={"Authorization": f"Bearer {self.token}"}, json=payload, timeout=(10, 30))
            if not 200 <= response.status_code < 300:
                raise ProviderError(f"WhatsApp returned HTTP {response.status_code}")
            message_id = response.json()["messages"][0]["id"]
            if not isinstance(message_id, str) or not message_id:
                raise ValueError
            return message_id
        except ProviderError:
            raise
        except Exception:
            raise ProviderError("WhatsApp send failed; delivery may be uncertain") from None
