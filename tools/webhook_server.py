"""WSGI webhook ingress; no calendar or message-send calls in the HTTP request."""
import argparse
import hmac
import json
import logging
from urllib.parse import parse_qs

from tools.booking_store import Store
from tools.check_setup import ROOT
from tools.settings import Settings
from tools.whatsapp_client import parse_webhook, valid_signature


def make_app(settings, store):
    for key in ("META_APP_SECRET", "WEBHOOK_VERIFY_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_ACCOUNT_ID", "GOOGLE_CALENDAR_ID"):
        if not settings.env.get(key):
            raise ValueError(f"Missing {key}")
    if settings.dry_run:
        raise ValueError("Webhook ingress requires DRY_RUN=false; use the offline simulator for dry runs")
    store.bind(settings.config["client_id"], settings.env["GOOGLE_CALENDAR_ID"])

    def app(environ, start_response):
        def respond(status, body):
            encoded = body.encode()
            start_response(status, [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(encoded))),
                                    ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")])
            return [encoded]
        path, method = environ.get("PATH_INFO"), environ.get("REQUEST_METHOD")
        if method == "GET" and path in ("/admin", "/admin.css", "/admin.js"):
            filename = {"/admin": "index.html", "/admin.css": "admin.css", "/admin.js": "admin.js"}[path]
            content_type = {"index.html": "text/html", "admin.css": "text/css", "admin.js": "text/javascript"}[filename]
            body = (ROOT / "admin" / filename).read_bytes()
            start_response("200 OK", [("Content-Type", content_type + "; charset=utf-8"),
                                      ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                                      ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
                                      ("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'")])
            return [body]
        if path == "/admin/api/status":
            token = settings.env.get("ADMIN_TOKEN", "")
            auth = environ.get("HTTP_AUTHORIZATION", "")
            if not token or not hmac.compare_digest(auth, "Bearer " + token):
                return respond("401 Unauthorized", "invalid admin key")
            if method == "POST":
                if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
                    return respond("415 Unsupported Media Type", "JSON required")
                try:
                    size = int(environ.get("CONTENT_LENGTH", "0"))
                    if not 1 <= size <= 100:
                        raise ValueError
                    body = json.loads(environ["wsgi.input"].read(size))
                    if type(body.get("paused")) is not bool:
                        raise ValueError
                except (ValueError, TypeError, KeyError, AttributeError):
                    return respond("400 Bad Request", "invalid status")
                store.set_paused(settings.config["client_id"], body["paused"])
            elif method != "GET":
                return respond("405 Method Not Allowed", "method not allowed")
            payload = json.dumps({"business": settings.config["business_name"],
                                  "paused": store.is_paused(settings.config["client_id"])})
            encoded = payload.encode()
            start_response("200 OK", [("Content-Type", "application/json; charset=utf-8"),
                                      ("Content-Length", str(len(encoded))), ("Cache-Control", "no-store"),
                                      ("X-Content-Type-Options", "nosniff")])
            return [encoded]
        if path == "/health" and method == "GET":
            return respond("200 OK", "ok")
        if path != "/webhooks/whatsapp":
            return respond("404 Not Found", "not found")
        if method == "GET":
            query = parse_qs(environ.get("QUERY_STRING", ""))
            token = query.get("hub.verify_token", [""])[0]
            if (query.get("hub.mode") == ["subscribe"] and
                    hmac.compare_digest(token.encode(), settings.env["WEBHOOK_VERIFY_TOKEN"].encode())):
                return respond("200 OK", query.get("hub.challenge", [""])[0])
            return respond("403 Forbidden", "verification failed")
        if method != "POST":
            return respond("405 Method Not Allowed", "method not allowed")
        try:
            size = int(environ.get("CONTENT_LENGTH") or "0")
            if size <= 0 or size > 1_000_000:
                return respond("413 Content Too Large", "invalid body size")
            raw = environ["wsgi.input"].read(size)
            if not valid_signature(raw, environ.get("HTTP_X_HUB_SIGNATURE_256", ""), settings.env["META_APP_SECRET"]):
                return respond("401 Unauthorized", "invalid signature")
            payload = json.loads(raw)
            messages, statuses = parse_webhook(payload, settings.env["WHATSAPP_PHONE_NUMBER_ID"], settings.env["WHATSAPP_BUSINESS_ACCOUNT_ID"])
        except (ValueError, TypeError, AttributeError, KeyError):
            return respond("400 Bad Request", "invalid payload")
        try:
            for message in messages:
                customer = store.identity(message["phone"], message["bsuid"])
                store.enqueue(message["id"], settings.config["client_id"], customer, message["body"], message["sent"])
            for status in statuses:
                store.delivery_status(*status)
        except Exception:
            logging.error("Webhook persistence failed")
            return respond("503 Service Unavailable", "retry later")
        return respond("200 OK", "accepted")
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()
    from waitress import serve
    settings = Settings.load()
    serve(make_app(settings, Store(settings.database)), host=args.host, port=args.port,
          max_request_body_size=1_000_000, channel_timeout=30)


if __name__ == "__main__":
    main()
