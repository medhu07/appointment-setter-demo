"""Validate the WAT scaffold without contacting Google or Meta or exposing secrets.

Run from any directory: python tools/check_setup.py [--live]
Live mode checks configuration presence only, NOT provider connectivity.
"""

import argparse
from datetime import date, time
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def load_env(path):
    """Read simple KEY=value settings without evaluating any shell expressions."""
    values = {}
    if path.exists():
        for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, separator, value = line.partition("=")
            if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key.strip()):
                raise ValueError(f"Invalid .env assignment at line {number}")
            value = value.strip()
            if value[:1] in ("'", '"'):
                if len(value) < 2 or value[-1] != value[0]:
                    raise ValueError(f"Unclosed .env quote at line {number}")
                value = value[1:-1]
            values[key.strip()] = value
    return {**values, **os.environ}


def validate_config(config):
    errors = []
    if not isinstance(config, dict):
        return ["Client configuration must be a JSON object"]
    for key in ("client_id", "business_name", "timezone", "location", "support_contact"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            errors.append(f"{key} must be non-empty text")
    for key, maximum in (("business_name", 120), ("location", 300), ("support_contact", 120),
                         ("privacy_notice_url", 500), ("client_id", 80), ("timezone", 80)):
        value = config.get(key, "")
        if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
            errors.append(f"{key} must be single-line text of at most {maximum} characters")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", str(config.get("client_id", ""))):
        errors.append("client_id must be a lowercase URL-safe slug")
    if config.get("calendar_provider") != "google" or config.get("booking_channel") != "whatsapp":
        errors.append("Initial implementation targets Google Calendar + WhatsApp")
    services = config.get("services")
    if not isinstance(services, list) or not services:
        errors.append("At least one service is required")
        services = []
    if len(services) > 20:
        errors.append("Use at most 20 services so the WhatsApp menu fits in one message")
    ids = set()
    for service in services:
        if not isinstance(service, dict):
            errors.append("Each service must be an object")
            continue
        sid = service.get("id")
        if not isinstance(sid, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", sid):
            errors.append("Each service needs a lowercase URL-safe id")
        elif sid in ids:
            errors.append("Service ids must be unique")
        else:
            ids.add(sid)
        if not isinstance(service.get("name"), str) or not service["name"].strip():
            errors.append("Each service needs a name")
        elif len(service["name"]) > 80 or any(ord(c) < 32 for c in service["name"]):
            errors.append("Service names must be single-line text of at most 80 characters")
        for field, low, high in (("duration_minutes", 1, 1440),
                                 ("buffer_before_minutes", 0, 1440),
                                 ("buffer_after_minutes", 0, 1440)):
            value = service.get(field)
            if type(value) is not int or not low <= value <= high:
                errors.append(f"Service {field} must be an integer between {low} and {high}")
    hours = config.get("weekly_hours", {})
    if not isinstance(hours, dict) or set(hours) != set(DAYS):
        errors.append("weekly_hours must define all seven lowercase weekday names")
        hours = {}
    for day, windows in hours.items():
        if not isinstance(windows, list):
            errors.append(f"{day}: opening windows must be a list")
            continue
        previous_end = None
        for window in windows:
            try:
                if not isinstance(window, list) or len(window) != 2:
                    raise ValueError
                if any(not isinstance(v, str) or not re.fullmatch(r"\d{2}:\d{2}", v) for v in window):
                    raise ValueError
                start, end = map(time.fromisoformat, window)
                if start >= end or (previous_end is not None and start < previous_end):
                    raise ValueError
                previous_end = end
            except (ValueError, TypeError):
                errors.append(f"{day}: use ordered, non-overlapping same-day HH:MM windows")
    closed = config.get("closed_dates")
    if not isinstance(closed, list):
        errors.append("closed_dates must be a list")
    else:
        for value in closed:
            try:
                if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError
                date.fromisoformat(value)
            except (ValueError, TypeError):
                errors.append("closed_dates entries must be real YYYY-MM-DD dates")
    rules = config.get("booking_rules", {})
    if not isinstance(rules, dict):
        errors.append("booking_rules must be an object")
        rules = {}
    for key, low, high in (("slot_interval_minutes", 1, 1440),
                           ("minimum_notice_minutes", 0, 525600),
                           ("maximum_advance_days", 1, 365),
                           ("offer_expiry_minutes", 1, 60),
                           ("maximum_slots_per_message", 1, 10),
                           ("cancellation_notice_minutes", 0, 525600)):
        value = rules.get(key)
        if type(value) is not int or not low <= value <= high:
            errors.append(f"{key} must be an integer between {low} and {high}")
    if rules.get("after_hours_mode", "allow") not in ("allow", "closed"):
        errors.append("after_hours_mode must be allow or closed")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Also require live settings (no network calls)")
    args = parser.parse_args()
    errors, warnings = [], []
    for folder in ("workflows", "tools", ".tmp", "config/clients", "data", "tests"):
        if not (ROOT / folder).is_dir():
            errors.append(f"Missing directory: {folder}")
    try:
        env = load_env(ROOT / ".env")
        config_path = ROOT / env.get("CLIENT_CONFIG", "config/clients/example.json")
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        errors.extend(validate_config(config))
    except (OSError, ValueError):
        print("FAIL: Cannot read valid .env and client configuration; check their format and paths.")
        return 1
    if not (ROOT / ".env").is_file():
        errors.append("Missing .env: copy .env.example to .env")
    if env.get("DRY_RUN", "").lower() not in ("true", "false"):
        errors.append("DRY_RUN must be true or false")
    if isinstance(config, dict) and isinstance(config.get("timezone"), str):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(config["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            # Windows often has no system IANA database. Never assume an invalid zone is valid.
            message = "Timezone not verified: install requirements (tzdata) and check the IANA timezone name"
            (errors if args.live else warnings).append(message)
    if args.live:
        for key in ("GOOGLE_CALENDAR_ID", "WHATSAPP_ACCESS_TOKEN",
                    "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_ACCOUNT_ID", "META_APP_SECRET",
                    "WEBHOOK_VERIFY_TOKEN", "META_GRAPH_API_VERSION", "PUBLIC_BASE_URL", "ADMIN_TOKEN"):
            if not env.get(key, "").strip():
                errors.append(f"Missing live setting: {key}")
        if env.get("DRY_RUN", "").lower() != "false":
            errors.append("Live mode requires DRY_RUN=false")
        url = urlparse(env.get("PUBLIC_BASE_URL", ""))
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            errors.append("PUBLIC_BASE_URL must be an HTTPS URL without embedded credentials")
        if not re.fullmatch(r"v\d+\.\d+", env.get("META_GRAPH_API_VERSION", "")):
            errors.append("META_GRAPH_API_VERSION must look like vNN.N")
        if len(env.get("ADMIN_TOKEN", "")) < 32:
            errors.append("ADMIN_TOKEN must be a random secret of at least 32 characters")
        if isinstance(config, dict):
            privacy = urlparse(str(config.get("privacy_notice_url", "")))
            if privacy.scheme != "https" or not privacy.hostname:
                errors.append("Set a client privacy_notice_url before going live")
            if config.get("client_id") == "example-business":
                errors.append("Replace the example client configuration before going live")
        if env.get("GOOGLE_AUTH_MODE") != "oauth":
            errors.append("Production calendar invitations require GOOGLE_AUTH_MODE=oauth")
        for key in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN"):
            if not env.get(key, "").strip():
                errors.append(f"Missing live setting: {key}")
    for message in warnings:
        print(f"WARN: {message}")
    for message in errors:
        print(f"FAIL: {message}")
    if errors:
        return 1
    print("PASS: Scaffold and client configuration checks passed.")
    print("No external APIs called. Calendar access, WhatsApp delivery, and booking are not tested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
