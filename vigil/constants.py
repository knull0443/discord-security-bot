"""Static constants shared across the bot."""

from __future__ import annotations

# BOT_NAME overrides it; when blank the bot account's own Discord username is
# used at runtime. FALLBACK_BOT_NAME only applies before login.
FALLBACK_BOT_NAME = "Security Bot"
BRAND_TAGLINE = "Discord server protection and moderation"
VERSION = "1.0.0"

_runtime_bot_name: str | None = None


def set_bot_name(name: str | None) -> None:
    """Remember the active bot name for helpers that do not receive the bot."""
    global _runtime_bot_name
    clean = " ".join((name or "").split()).strip()
    _runtime_bot_name = clean or None


def get_bot_name() -> str:
    """Return the configured/account bot name, or a neutral fallback."""
    return _runtime_bot_name or FALLBACK_BOT_NAME

BRAND_COLOR = 0xFFD700
COLORS: dict[str, int] = {
    "brand": BRAND_COLOR,
    "success": 0xFFD700,   # gold
    "warning": 0xFFC300,   # amber yellow
    "danger": 0xFFB300,    # deep golden yellow
    "info": 0xFFE999,      # pale yellow
    "neutral": 0xD4B106,   # muted gold
    "jail": 0xF2B705,      # dark amber
    "black": 0x2B2200,     # Sentinel dark gold
}

DEFAULT_PREFIX = ","
DEFAULT_TIMEZONE = "UTC"

# Anti-nuke limitation windows. Every action owns its own limit and window.
MIN_WINDOW_SECONDS = 10
MAX_WINDOW_SECONDS = 24 * 60 * 60  # 24 hours
DEFAULT_WINDOW_SECONDS = 10 * 60  # 10 minutes
MIN_THRESHOLD = 1
MAX_THRESHOLD = 1000

# Temporary sanctions (jail / mute role). 28 days mirrors Discord's timeout limit.
MIN_SANCTION_SECONDS = 60
MAX_SANCTION_SECONDS = 28 * 24 * 60 * 60

# Anti-raid bounds.
MIN_RAID_JOIN_THRESHOLD = 3
MAX_RAID_JOIN_THRESHOLD = 250
MIN_RAID_WINDOW_SECONDS = 3
MAX_RAID_WINDOW_SECONDS = 300
MIN_LOCKDOWN_SECONDS = 60
MAX_LOCKDOWN_SECONDS = 24 * 60 * 60
MAX_ACCOUNT_AGE_DAYS = 365

# AutoMod fixed trigger heuristics (the response is configurable per filter).
SPAM_TRIGGER_MESSAGES = 5
SPAM_TRIGGER_WINDOW_SECONDS = 5
MENTION_TRIGGER_COUNT = 5
CAPS_TRIGGER_MIN_LENGTH = 12
CAPS_TRIGGER_PERCENT = 0.70

# Retention of per-guild configuration after the bot is removed.
DEFAULT_CONFIG_RETENTION_DAYS = 3

# Discord embed limits.
MAX_FIELD_VALUE = 1024
MAX_DESCRIPTION = 4096
MAX_EMBED_TITLE = 256
MAX_LIST_PAGE_SIZE = 10
