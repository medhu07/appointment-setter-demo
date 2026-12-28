"""Import a downloaded service-account JSON into .env without printing its contents.

python -m tools.configure_google "C:\\path\\to\\downloaded-key.json"
Existing credentials are preserved unless --replace is explicitly supplied.
"""
import argparse
import json
from pathlib import Path

from tools.check_setup import ROOT, load_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key_file", type=Path)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    env_path = ROOT / ".env"
    try:
        info = json.loads(args.key_file.read_text(encoding="utf-8-sig"))
        if not isinstance(info, dict) or info.get("type") != "service_account" or not all(info.get(k) for k in ("client_email", "private_key", "token_uri")):
            raise ValueError
    except (OSError, ValueError):
        raise SystemExit("Could not read a valid Google service-account key file. No settings changed.") from None
    current = load_env(env_path)
    if current.get("GOOGLE_SERVICE_ACCOUNT_JSON") and not args.replace:
        raise SystemExit("Google credentials already exist. Use --replace only if you intend to rotate them.")
    text = env_path.read_text(encoding="utf-8-sig") if env_path.exists() else (ROOT / ".env.example").read_text()
    # JSON strings use double quotes; escaping apostrophes keeps the outer env quote safe.
    value = json.dumps(info, separators=(",", ":")).replace("'", "\\u0027")
    assignment = "GOOGLE_SERVICE_ACCOUNT_JSON='" + value + "'"
    lines = text.splitlines()
    updated, found = [], False
    for line in lines:
        if line.partition("=")[0].strip() == "GOOGLE_SERVICE_ACCOUNT_JSON":
            if not found:
                updated.append(assignment)
            found = True
        else:
            updated.append(line)
    if not found:
        updated.append(assignment)
    env_path.write_text("\n".join(updated) + "\n", encoding="utf-8")
    print("Google credentials saved to the gitignored .env. No network calls made and no key contents printed.")
    print("Next: share the calendar with the service-account email and set GOOGLE_CALENDAR_ID in .env.")


if __name__ == "__main__":
    main()
