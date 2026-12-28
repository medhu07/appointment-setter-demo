"""Connect one business calendar owner through Google OAuth on this computer.

Run: python -m tools.google_oauth_setup path/to/desktop-oauth-client.json
The business owner must complete Google's consent screen. Secrets stay in .env.
"""
import argparse
import json
from pathlib import Path

from tools.check_setup import ROOT, load_env


SCOPES = ["https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.freebusy"]


def save_settings(path, values):
    content = path.read_text(encoding="utf-8-sig") if path.exists() else (ROOT / ".env.example").read_text(encoding="utf-8")
    lines = content.splitlines()
    output, seen = [], set()
    for line in lines:
        key = line.partition("=")[0].strip()
        if key in values:
            if key not in seen:
                output.append(f"{key}={values[key]}")
                seen.add(key)
        else:
            output.append(line)
    for key, value in values.items():
        if key not in seen:
            output.append(f"{key}={value}")
    path.write_text("\n".join(output) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client_json", type=Path, help="Downloaded Google OAuth Desktop app credentials")
    parser.add_argument("--replace", action="store_true", help="Replace an existing refresh token")
    args = parser.parse_args()
    env_path = ROOT / ".env"
    if load_env(env_path).get("GOOGLE_OAUTH_REFRESH_TOKEN") and not args.replace:
        raise SystemExit("An OAuth connection already exists. Use --replace to reconnect it.")
    try:
        info = json.loads(args.client_json.read_text(encoding="utf-8-sig"))
        client = info["installed"]
        if not client.get("client_id") or not client.get("client_secret"):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit("Provide a valid downloaded Google OAuth Desktop app JSON file.") from None
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_config(info, scopes=SCOPES)
    credentials = flow.run_local_server(host="localhost", port=0, open_browser=True,
                                       authorization_prompt_message="Open this Google authorization URL in a browser: {url}")
    if not credentials.refresh_token:
        raise SystemExit("Google did not provide offline access. Revoke the prior grant and reconnect.")
    save_settings(env_path, {"GOOGLE_AUTH_MODE": "oauth", "GOOGLE_OAUTH_CLIENT_ID": client["client_id"],
                             "GOOGLE_OAUTH_CLIENT_SECRET": client["client_secret"],
                             "GOOGLE_OAUTH_REFRESH_TOKEN": credentials.refresh_token})
    print("Business Google Calendar authorization saved privately in .env. No token was printed.")
    print("Set GOOGLE_CALENDAR_ID to the business calendar, then run check-calendar and check-calendar-write.")


if __name__ == "__main__":
    main()
