"""Environment-backed runtime settings.

Only infrastructure settings live here. Every per-guild option lives in the
database and is editable through the configuration commands.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

@dataclass(frozen=True, slots=True)
class Settings:
    token: str
    guild_id: int | None
    bot_name: str | None
    database_path: Path = BASE_DIR / "data" / "bot.db"
    default_prefix: str = ","
    log_level: str = "INFO"
    config_retention_days: int = 7


def load_settings() -> Settings:
    raw_guild_id = os.getenv("GUILD_ID", "").strip()
    if raw_guild_id and not re.fullmatch(r"[1-9][0-9]{14,19}", raw_guild_id):
        raise ValueError("GUILD_ID must be a Discord server ID or blank.")
    return Settings(
        token=os.getenv("DISCORD_TOKEN", "").strip(),
        guild_id=int(raw_guild_id) if raw_guild_id else None,
        bot_name=os.getenv("BOT_NAME", "").strip() or None,
    )
