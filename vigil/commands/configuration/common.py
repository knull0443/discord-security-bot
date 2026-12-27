"""Shared helpers for the policy configuration commands (anti-nuke and AutoMod)."""

from __future__ import annotations

from vigil.constants import MAX_SANCTION_SECONDS, MAX_WINDOW_SECONDS, MIN_SANCTION_SECONDS, MIN_WINDOW_SECONDS
from vigil.core.defaults import PUNISHMENT_CHOICES
from vigil.core.duration import format_duration, parse_duration
from vigil.core.errors import ValidationError
from vigil.core.models import (
    PUNISHMENT_LABELS,
    TEMPORARY_PUNISHMENTS,
    ActionConfig,
)
from vigil.security.sanctions import describe_punishment

TEMPORARY_VALUES = frozenset(item.value for item in TEMPORARY_PUNISHMENTS)


def build_action_config(
    current: ActionConfig,
    threshold: int,
    window: str,
    punishment: str,
    duration: str | None,
) -> ActionConfig:
    """Validate user input for ``set`` and return the normalized policy.

    The enabled flag of the existing policy is preserved; ``enable``/``disable``
    subcommands control it separately.
    """
    kind = (punishment or "").strip().lower()
    if kind not in PUNISHMENT_CHOICES:
        raise ValidationError(
            f"Unknown punishment `{punishment}`. Choose one of: {', '.join(PUNISHMENT_CHOICES)}."
        )
    window_seconds = parse_duration(
        window,
        minimum=MIN_WINDOW_SECONDS,
        maximum=MAX_WINDOW_SECONDS,
        label="reset window",
    )
    if kind in TEMPORARY_VALUES:
        if not duration or not str(duration).strip():
            raise ValidationError(
                f"`{kind}` is a temporary punishment and needs a duration between 1 minute and "
                "28 days — for example `10m`, `1h`, `1d` or `7d`."
            )
        duration_seconds = parse_duration(
            duration,
            minimum=MIN_SANCTION_SECONDS,
            maximum=MAX_SANCTION_SECONDS,
            label="punishment duration",
        )
    else:
        duration_seconds = 0
    return ActionConfig(
        enabled=current.enabled,
        threshold=int(threshold),
        window_seconds=window_seconds,
        punishment=kind,
        duration_seconds=duration_seconds,
    ).normalized()


def policy_summary(cfg: ActionConfig) -> str:
    """One-line summary used in policy overviews and confirmations."""
    status = "✅ Enabled" if cfg.enabled else "🚫 Disabled"
    return (
        f"{status} · Limit **{cfg.threshold}** per **{format_duration(cfg.window_seconds)}** "
        f"· Response: **{describe_punishment(cfg.punishment, cfg.duration_seconds)}**"
    )


def policy_help_text() -> str:
    return (
        "Every action has its own independent limit, reset window and punishment — nothing is shared. "
        f"Windows: {format_duration(MIN_WINDOW_SECONDS)} to {format_duration(MAX_WINDOW_SECONDS)}. "
        f"Punishments: {', '.join(PUNISHMENT_LABELS[key].lower() for key in PUNISHMENT_LABELS)}."
    )
