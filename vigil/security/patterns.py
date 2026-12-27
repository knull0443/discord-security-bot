"""Pure content heuristics for AutoMod (no Discord state, easy to unit test)."""

from __future__ import annotations

import re

from vigil.constants import (
    CAPS_TRIGGER_MIN_LENGTH,
    CAPS_TRIGGER_PERCENT,
    MENTION_TRIGGER_COUNT,
    SPAM_TRIGGER_MESSAGES,
)

# The leading lookbehind stops look-alike hosts such as ``notdiscord.gg`` or
# ``evil-discord.gg`` from matching from the ``discord.gg`` part onwards.
_HOST_START = r"(?<![A-Za-z0-9.\-_])"
_INVITE_RE = re.compile(
    _HOST_START
    + r"(?:https?://)?(?:www\.)?"
    r"(?:discord(?:app)?\.(?:gg|com/invite)|discord\.me|dsc\.gg|dis\.gd|discord\.gg/invite)"
    r"/[A-Za-z0-9\-_]{2,}",
    re.IGNORECASE,
)
# Also cover discord.gg/<code> (the pattern above expects a slash after .gg).
_INVITE_DIRECT_RE = re.compile(
    _HOST_START + r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord\.me|dsc\.gg|dis\.gd)/[A-Za-z0-9\-_]{2,}",
    re.IGNORECASE,
)
_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s<>()]+",
    re.IGNORECASE,
)
_EVERYONE_RE = re.compile(r"@(?:everyone|here)\b", re.IGNORECASE)
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$", re.IGNORECASE)


def normalize_domain(value: str) -> str:
    text = (value or "").strip().lower()
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0].split(":", 1)[0]
    if text.startswith("www."):
        text = text[4:]
    return text.strip(".")


def is_valid_domain(value: str) -> bool:
    return bool(_DOMAIN_RE.match(normalize_domain(value)))


def domain_allowed(host: str, allowed_domains: list[str] | set[str]) -> bool:
    host = normalize_domain(host)
    if not host:
        return True
    for allowed in allowed_domains:
        clean = normalize_domain(allowed)
        if not clean:
            continue
        if host == clean or host.endswith("." + clean):
            return True
    return False


def extract_domains(content: str) -> list[str]:
    domains: list[str] = []
    for match in _URL_RE.finditer(content or ""):
        domains.append(normalize_domain(match.group(0)))
    return [d for d in domains if d]


def is_invite(content: str) -> bool:
    text = content or ""
    return bool(_INVITE_RE.search(text) or _INVITE_DIRECT_RE.search(text))


def has_everyone(content: str) -> bool:
    return bool(_EVERYONE_RE.search(content or ""))


def has_mass_mentions(unique_mention_count: int) -> bool:
    return unique_mention_count >= MENTION_TRIGGER_COUNT


def is_excessive_caps(content: str) -> bool:
    letters = [ch for ch in (content or "") if ch.isalpha()]
    if len(letters) < CAPS_TRIGGER_MIN_LENGTH:
        return False
    upper = sum(1 for ch in letters if ch.isupper())
    return (upper / len(letters)) >= CAPS_TRIGGER_PERCENT


def is_spam_burst(recent_count: int) -> bool:
    """``recent_count`` includes the message currently being checked."""
    return recent_count >= SPAM_TRIGGER_MESSAGES
