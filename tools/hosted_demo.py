"""Public, sample-only showcase with isolated temporary databases per visitor."""
from http.cookies import SimpleCookie
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import threading
import time

from tools.demo_web import DemoWeb


class HostedDemo:
    def __init__(self):
        self.sessions = {}
        self.lock = threading.Lock()

    @staticmethod
    def plain(start, status, body):
        start(status, [("Content-Type", "text/plain"), ("Cache-Control", "no-store")])
        return [body]

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "/")
        if path == "/health":
            return self.plain(start_response, "200 OK", b"ok")
        if path == "/api/clients":
            return self.plain(start_response, "403 Forbidden", b"Contact collection is disabled in the public demo")
        cookies = SimpleCookie()
        try:
            cookies.load(environ.get("HTTP_COOKIE", ""))
        except Exception:
            pass
        token = cookies.get("showcase_session")
        key = token.value if token else ""
        now = time.monotonic()
        with self.lock:
            for old_key, (last, app, directory) in list(self.sessions.items()):
                if now - last > 3600:
                    directory.cleanup()
                    del self.sessions[old_key]
            if key not in self.sessions:
                if len(self.sessions) >= 64:
                    return self.plain(start_response, "503 Service Unavailable", b"Demo is busy. Please try again later.")
                key = secrets.token_hex(16)
                directory = TemporaryDirectory(prefix="appointment-demo-")
                app = DemoWeb(database=Path(directory.name) / "demo.sqlite3")
            else:
                _, app, directory = self.sessions[key]
            self.sessions[key] = (now, app, directory)
            # Keep each visitor's conversation identity stable inside its private database.
            environ = dict(environ, HTTP_COOKIE=f"demo_session={key}")
            def start(status, headers):
                headers = [(k, v) for k, v in headers if k.lower() != "set-cookie"]
                headers.append(("Set-Cookie", f"showcase_session={key}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=3600"))
                return start_response(status, headers)
            if path == "/":
                from tools.demo_web import STATIC
                html = (STATIC / "index.html").read_text(encoding="utf-8")
                html = html.replace('<body>', '<body data-hosted="true">')
                body = html.encode("utf-8")
                return app.response(start, "200 OK", body, "text/html; charset=utf-8")
            return app(environ, start)


def main():
    from waitress import serve
    serve(HostedDemo(), host="0.0.0.0", port=int(os.environ.get("PORT", "10000")),
          threads=1, max_request_body_size=4096, channel_timeout=30)


if __name__ == "__main__":
    main()
