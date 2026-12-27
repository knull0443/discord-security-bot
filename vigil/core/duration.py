"""Duration and colour parsing utilities."""

from __future__ import annotations

import re

from vigil.constants import MAX_SANCTION_SECONDS
from vigil.core.errors import ValidationError

_DURATION_TOKEN = re.compile(r"(\d+)\s*(w|d|h|m|s)", re.IGNORECASE)
_UNIT_SECONDS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
_DURATION_MAX = MAX_SANCTION_SECONDS


def parse_duration(
    raw: str,
    *,
    minimum: int = 1,
    maximum: int = _DURATION_MAX,
    allow_zero: bool = False,
    label: str = "duration",
) -> int:
    """Parse strings such as ``10m``, ``1h30m`` or ``2d`` into seconds."""
    text = (raw or "").strip().lower().replace(" ", "")
    if not text:
        raise ValidationError(f"Please provide a {label} (for example `10m`, `1h30m` or `2d`).")
    if text in {"0", "0s", "none", "off"}:
        if allow_zero:
            return 0
        raise ValidationError(f"The {label} must be greater than zero.")
    if text.isdigit():
        total = int(text)
    else:
        tokens = list(_DURATION_TOKEN.finditer(text))
        if not tokens or "".join(match.group(0) for match in tokens) != text:
            raise ValidationError(
                f"Invalid {label}. Use compact units such as `30s`, `10m`, `1h30m`, `2d` or `1w`."
            )
        total = sum(int(match.group(1)) * _UNIT_SECONDS[match.group(2).lower()] for match in tokens)

    if total < minimum or total > maximum:
        raise ValidationError(
            f"The {label} must be between {format_duration(minimum)} and {format_duration(maximum)}."
        )
    return total


def format_duration(seconds: int | None) -> str:
    """Format seconds into a compact human-readable value."""
    if seconds is None:
        return "0s"
    seconds = int(seconds)
    if seconds <= 0:
        return "0s"
    units = (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60), ("s", 1))
    parts: list[str] = []
    remaining = seconds
    for suffix, size in units:
        value, remaining = divmod(remaining, size)
        if value:
            parts.append(f"{value}{suffix}")
        if len(parts) == 2:
            break
    return " ".join(parts) if parts else "0s"


def parse_color(raw: str) -> int:
    """Parse ``#RRGGBB``, ``RRGGBB`` or ``0xRRGGBB`` into an integer colour."""
    text = (raw or "").strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    text = text.lstrip("#")
    if len(text) != 6 or any(ch not in "0123456789abcdef" for ch in text):
        raise ValidationError("Invalid colour. Use a hex value such as `#FFD700`.")
    return int(text, 16)


def color_to_hex(value: int) -> str:
    return f"#{int(value) & 0xFFFFFF:06X}"
