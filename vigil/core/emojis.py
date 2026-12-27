"""Central emoji registry with optional custom Discord emoji overrides.

Every embed and status string uses one of the default Unicode emojis below.
To use custom server emojis instead, map a semantic name to its full Discord
emoji token (``<:name:id>`` or ``<a:name:id>``) in any of these ways:

* ``custom_emojis.json`` in the project root, e.g.
  ``{"shield": "<:security_shield:123456789012345678>"}``
* the ``CUSTOM_EMOJIS`` environment variable containing the same JSON object
* individual ``EMOJI_<NAME>`` environment variables, e.g.
  ``EMOJI_SHIELD=<:security_shield:123456789012345678>``

Unmapped emojis keep their default Unicode character.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("vigil.emojis")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CUSTOM_EMOJI_FILE = PROJECT_ROOT / "custom_emojis.json"

# Semantic name -> default Unicode emoji.
DEFAULT_EMOJIS: dict[str, str] = {
    "check": "✅",
    "block": "🚫",
    "shield": "🛡️",
    "alert": "🚨",
    "unlock": "🔓",
    "broom": "🧹",
    "recycle": "♻️",
    "warning": "⚠️",
    "lock": "🔒",
    "cross": "❌",
    "clipboard": "📋",
    "chains": "⛓️",
    "mute": "🔇",
    "snail": "🐌",
    "lock_key": "🔐",
    "hourglass": "⏳",
    "infinity": "♾️",
    "gear": "⚙️",
    "folder": "📁",
    "book": "📖",
    "memo": "📝",
    "swords": "⚔️",
    "pencil": "✏️",
    "globe": "🌐",
    "palette": "🎨",
    "ping_pong": "🏓",
    "castle": "🏰",
    "crown": "👑",
    "boot": "👢",
    "person": "👤",
    "pin": "📌",
    "mailbox": "📬",
    "speaker": "🔊",
    "search": "🔍",
    "mag": "🔎",
    "abc": "🔤",
    "hammer": "🔨",
    "cabinet": "🗄️",
    "wastebasket": "🗑️",
    "see_no_evil": "🙈",
    "rocket": "🚀",
    "police_car": "🚔",
    "tools": "🛠️",
    "robot": "🤖",
    "arrow_right": "→",
}

_STRIP_VARIATION = "\ufe0f"
_overrides: dict[str, str] | None = None
_pattern: re.Pattern[str] | None = None


def _load_overrides() -> dict[str, str]:
    """Read custom emoji overrides from file, JSON env var and EMOJI_* vars."""
    overrides: dict[str, str] = {}
    if CUSTOM_EMOJI_FILE.exists():
        try:
            raw = json.loads(CUSTOM_EMOJI_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                overrides.update({str(k): str(v) for k, v in raw.items() if v})
        except (OSError, ValueError):
            log.warning("Could not parse %s; using default emojis", CUSTOM_EMOJI_FILE)

    env_json = os.getenv("CUSTOM_EMOJIS", "").strip()
    if env_json:
        try:
            raw = json.loads(env_json)
            if isinstance(raw, dict):
                overrides.update({str(k): str(v) for k, v in raw.items() if v})
        except ValueError:
            log.warning("CUSTOM_EMOJIS is not valid JSON; ignoring it")

    prefix = "EMOJI_"
    for key, value in os.environ.items():
        if key.startswith(prefix) and value.strip():
            name = key[len(prefix):].lower()
            if name in DEFAULT_EMOJIS:
                overrides[name] = value.strip()
    return {k: v for k, v in overrides.items() if k in DEFAULT_EMOJIS}


def reload_emojis() -> None:
    """Forget cached overrides so the next render picks up new IDs."""
    global _overrides, _pattern
    _overrides = None
    _pattern = None


def emoji_overrides() -> dict[str, str]:
    global _overrides
    if _overrides is None:
        _overrides = _load_overrides()
    return _overrides


def _build_pattern() -> re.Pattern[str]:
    tokens: dict[str, str] = {}
    for name, value in DEFAULT_EMOJIS.items():
        base = value.replace(_STRIP_VARIATION, "")
        tokens.setdefault(base, name)
    # Longest first so multi-character sequences win over their prefixes.
    alternatives = sorted((re.escape(token) for token in tokens), key=len, reverse=True)
    return re.compile("|".join(f"(?:{item})\ufe0f?" for item in alternatives))


def emojify(text: str) -> str:
    """Replace default Unicode emojis with configured custom emoji tokens."""
    if not text:
        return text
    overrides = emoji_overrides()
    if not overrides:
        return text
    global _pattern
    if _pattern is None:
        _pattern = _build_pattern()
    base_lookup = {
        value.replace(_STRIP_VARIATION, ""): name for name, value in DEFAULT_EMOJIS.items()
    }

    def replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        name = base_lookup.get(raw.replace(_STRIP_VARIATION, ""))
        if name and name in overrides:
            return overrides[name]
        return raw

    return _pattern.sub(replace, text)
