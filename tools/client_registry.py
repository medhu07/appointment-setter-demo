"""Agency contact registry for prospective or onboarded clients.

Stores only name, email, and phone in private data/clients.sqlite3.
Run `python -m tools.client_registry add` to enter a client interactively,
or `python -m tools.client_registry list` to review saved contacts.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3

from tools.check_setup import ROOT


DEFAULT_PATH = ROOT / "data" / "clients.sqlite3"


class ClientRegistry:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS clients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                phone TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")

    @staticmethod
    def clean(name, email, phone):
        name = " ".join(name.split())
        email = email.strip().lower()
        phone = re.sub(r"[\s()\-]", "", phone)
        if not 2 <= len(name) <= 120 or any(ord(c) < 32 for c in name):
            raise ValueError("Name must be 2–120 characters")
        if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Enter a valid email address")
        if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
            raise ValueError("Phone must use international format, such as +919876543210")
        return name, email, phone

    def add(self, name, email, phone):
        name, email, phone = self.clean(name, email, phone)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("""INSERT INTO clients(name,email,phone,created_at,updated_at)
                VALUES(?,?,?,?,?) ON CONFLICT(email) DO UPDATE SET
                name=excluded.name, phone=excluded.phone, updated_at=excluded.updated_at""",
                           (name, email, phone, now, now))
            return db.execute("SELECT id FROM clients WHERE email=?", (email,)).fetchone()[0]

    def list(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT id,name,email,phone,updated_at FROM clients ORDER BY updated_at DESC, id DESC").fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("add", "list"))
    args = parser.parse_args()
    registry = ClientRegistry()
    if args.command == "add":
        try:
            client_id = registry.add(input("Client name: "), input("Email: "), input("Phone (+country code): "))
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        print(f"Client contact saved with ID {client_id}.")
    else:
        rows = registry.list()
        if not rows:
            print("No client contacts saved yet.")
        for client_id, name, email, phone, updated in rows:
            print(f"{client_id}\t{name}\t{email}\t{phone}\t{updated}")


if __name__ == "__main__":
    main()
