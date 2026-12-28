"""Load validated settings. Credential values are never printed."""
from dataclasses import dataclass
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from tools.check_setup import ROOT, load_env, validate_config


@dataclass
class Settings:
    config: dict
    env: dict
    database: Path
    dry_run: bool

    @classmethod
    def load(cls):
        env = load_env(ROOT / ".env")
        config = json.loads((ROOT / env.get("CLIENT_CONFIG", "config/clients/example.json")).read_text(encoding="utf-8-sig"))
        errors = validate_config(config)
        if errors:
            raise ValueError("; ".join(errors))
        ZoneInfo(config["timezone"])
        dry = env.get("DRY_RUN", "true").lower()
        if dry not in ("true", "false"):
            raise ValueError("DRY_RUN must be true or false")
        return cls(config, env, ROOT / env.get("DATABASE_PATH", "data/appointments.sqlite3"), dry == "true")
