"""Typed domain models used by the services and repositories."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping

from vigil.constants import (
    BRAND_COLOR,
    DEFAULT_PREFIX,
    MAX_ACCOUNT_AGE_DAYS,
    MAX_LOCKDOWN_SECONDS,
    MAX_RAID_JOIN_THRESHOLD,
    MAX_RAID_WINDOW_SECONDS,
    MAX_SANCTION_SECONDS,
    MAX_THRESHOLD,
    MAX_WINDOW_SECONDS,
    MIN_LOCKDOWN_SECONDS,
    MIN_RAID_JOIN_THRESHOLD,
    MIN_RAID_WINDOW_SECONDS,
    MIN_SANCTION_SECONDS,
    MIN_THRESHOLD,
    MIN_WINDOW_SECONDS,
)
from vigil.core.errors import ValidationError


class PunishmentType(StrEnum):
    BAN = "ban"
    KICK = "kick"
    JAIL = "jail"
    MUTE = "mute"
    JAIL_MUTE = "jail_mute"


PUNISHMENT_LABELS: dict[str, str] = {
    PunishmentType.BAN: "Ban",
    PunishmentType.KICK: "Kick",
    PunishmentType.JAIL: "Jail (strip roles)",
    PunishmentType.MUTE: "Mute (role)",
    PunishmentType.JAIL_MUTE: "Jail + Mute (role)",
}
TEMPORARY_PUNISHMENTS = frozenset(
    {PunishmentType.JAIL, PunishmentType.MUTE, PunishmentType.JAIL_MUTE}
)


@dataclass(slots=True)
class ActionConfig:
    enabled: bool = True
    threshold: int = 5
    window_seconds: int = 600
    punishment: str = PunishmentType.BAN
    duration_seconds: int = 0

    def normalized(self) -> "ActionConfig":
        if self.punishment not in {item.value for item in PunishmentType}:
            raise ValidationError(
                "Unknown punishment. Use one of: ban, kick, jail, mute, jail_mute."
            )
        if not MIN_THRESHOLD <= int(self.threshold) <= MAX_THRESHOLD:
            raise ValidationError(
                f"Threshold must be between {MIN_THRESHOLD} and {MAX_THRESHOLD}."
            )
        if not MIN_WINDOW_SECONDS <= int(self.window_seconds) <= MAX_WINDOW_SECONDS:
            raise ValidationError(
                "The reset window must be between 10 seconds and 24 hours (86400s)."
            )
        duration = int(self.duration_seconds or 0)
        if self.punishment in TEMPORARY_PUNISHMENTS:
            if not MIN_SANCTION_SECONDS <= duration <= MAX_SANCTION_SECONDS:
                raise ValidationError(
                    "This punishment needs a duration between 1 minute and 28 days."
                )
        else:
            duration = 0
        return ActionConfig(
            enabled=bool(self.enabled),
            threshold=int(self.threshold),
            window_seconds=int(self.window_seconds),
            punishment=str(self.punishment),
            duration_seconds=duration,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "threshold": self.threshold,
            "window_seconds": self.window_seconds,
            "punishment": self.punishment,
            "duration_seconds": self.duration_seconds,
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None, fallback: "ActionConfig") -> "ActionConfig":
        if not data:
            return ActionConfig(**fallback.to_dict())
        return cls(
            enabled=bool(data.get("enabled", fallback.enabled)),
            threshold=int(data.get("threshold", fallback.threshold)),
            window_seconds=int(data.get("window_seconds", fallback.window_seconds)),
            punishment=str(data.get("punishment", fallback.punishment)),
            duration_seconds=int(data.get("duration_seconds", fallback.duration_seconds)),
        )


@dataclass(slots=True)
class AntiRaidConfig:
    enabled: bool = True
    join_threshold: int = 10
    join_window_seconds: int = 10
    auto_lockdown: bool = True
    lockdown_duration_seconds: int = 600
    min_account_age_days: int = 0
    raid_account_age_days: int = 7
    kick_suspicious: bool = True

    def validate(self) -> "AntiRaidConfig":
        if not MIN_RAID_JOIN_THRESHOLD <= int(self.join_threshold) <= MAX_RAID_JOIN_THRESHOLD:
            raise ValidationError(
                f"Join threshold must be between {MIN_RAID_JOIN_THRESHOLD} and {MAX_RAID_JOIN_THRESHOLD}."
            )
        if not MIN_RAID_WINDOW_SECONDS <= int(self.join_window_seconds) <= MAX_RAID_WINDOW_SECONDS:
            raise ValidationError(
                f"Join window must be between {MIN_RAID_WINDOW_SECONDS} and {MAX_RAID_WINDOW_SECONDS} seconds."
            )
        if not MIN_LOCKDOWN_SECONDS <= int(self.lockdown_duration_seconds) <= MAX_LOCKDOWN_SECONDS:
            raise ValidationError(
                "Lockdown duration must be between 1 minute and 24 hours."
            )
        if not 0 <= int(self.min_account_age_days) <= MAX_ACCOUNT_AGE_DAYS:
            raise ValidationError(f"Minimum account age must be between 0 and {MAX_ACCOUNT_AGE_DAYS} days.")
        if not 0 <= int(self.raid_account_age_days) <= MAX_ACCOUNT_AGE_DAYS:
            raise ValidationError(f"Raid account age must be between 0 and {MAX_ACCOUNT_AGE_DAYS} days.")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "join_threshold": self.join_threshold,
            "join_window_seconds": self.join_window_seconds,
            "auto_lockdown": self.auto_lockdown,
            "lockdown_duration_seconds": self.lockdown_duration_seconds,
            "min_account_age_days": self.min_account_age_days,
            "raid_account_age_days": self.raid_account_age_days,
            "kick_suspicious": self.kick_suspicious,
        }

    @classmethod
    def from_json(cls, raw: str | None) -> "AntiRaidConfig":
        if not raw:
            return cls()
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return cls()
        default = cls()
        if not isinstance(data, dict):
            return default
        try:
            return cls(
                enabled=bool(data.get("enabled", default.enabled)),
                join_threshold=int(data.get("join_threshold", default.join_threshold)),
                join_window_seconds=int(data.get("join_window_seconds", default.join_window_seconds)),
                auto_lockdown=bool(data.get("auto_lockdown", default.auto_lockdown)),
                lockdown_duration_seconds=int(
                    data.get("lockdown_duration_seconds", default.lockdown_duration_seconds)
                ),
                min_account_age_days=int(data.get("min_account_age_days", default.min_account_age_days)),
                raid_account_age_days=int(data.get("raid_account_age_days", default.raid_account_age_days)),
                kick_suspicious=bool(data.get("kick_suspicious", default.kick_suspicious)),
            )
        except (TypeError, ValueError):
            return default


def _canonical_domains(values: Any) -> list[str]:
    """Normalise trusted domains the same way AutoMod link checks do.

    Accepts raw URLs, ``www.`` prefixes, leading dots and mixed case, and
    returns a sorted list of unique bare hosts (e.g. ``example.com``).
    """
    from vigil.security.patterns import normalize_domain

    if not isinstance(values, (list, tuple, set)):
        return []
    cleaned = {normalize_domain(item) for item in values if isinstance(item, str)}
    cleaned.discard("")
    return sorted(cleaned)


@dataclass(slots=True)
class AutomodMeta:
    allowed_domains: list[str] = field(default_factory=list)
    ignored_channels: list[int] = field(default_factory=list)

    def to_json(self) -> str:
        channels: set[int] = set()
        for item in self.ignored_channels if isinstance(self.ignored_channels, (list, tuple, set)) else []:
            try:
                channels.add(int(item))
            except (TypeError, ValueError):
                continue
        return json.dumps(
            {
                "allowed_domains": _canonical_domains(self.allowed_domains),
                "ignored_channels": sorted(channels),
            },
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, raw: str | None) -> "AutomodMeta":
        if not raw:
            return cls()
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        channels: list[int] = []
        raw_channels = data.get("ignored_channels", [])
        if isinstance(raw_channels, list):
            for item in raw_channels:
                try:
                    channels.append(int(item))
                except (TypeError, ValueError):
                    continue
        return cls(
            allowed_domains=_canonical_domains(data.get("allowed_domains", [])),
            ignored_channels=sorted(set(channels)),
        )


@dataclass(slots=True)
class GuildSettings:
    guild_id: int
    prefix: str = DEFAULT_PREFIX
    theme_color: int = BRAND_COLOR
    log_channel_id: int | None = None
    mod_log_channel_id: int | None = None
    jail_role_id: int | None = None
    jail_channel_id: int | None = None
    mute_role_id: int | None = None
    dm_owner_on_actions: bool = True
    bypass_above_bot: bool = True
    bypass_administrators: bool = True
    bypass_whitelist: bool = True
    antiraid: AntiRaidConfig = field(default_factory=AntiRaidConfig)
    automod: AutomodMeta = field(default_factory=AutomodMeta)
    created_at: int = 0
    updated_at: int = 0
    removed_at: int | None = None

    def effective_mod_log_id(self) -> int | None:
        return self.mod_log_channel_id or self.log_channel_id

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "GuildSettings":
        return cls(
            guild_id=int(row["guild_id"]),
            prefix=str(row["prefix"]),
            theme_color=int(row["theme_color"]),
            log_channel_id=row["log_channel_id"],
            mod_log_channel_id=row["mod_log_channel_id"],
            jail_role_id=row["jail_role_id"],
            jail_channel_id=row["jail_channel_id"],
            mute_role_id=row["mute_role_id"],
            dm_owner_on_actions=bool(row["dm_owner_on_actions"]),
            bypass_above_bot=bool(row["bypass_above_bot"]),
            bypass_administrators=bool(row["bypass_administrators"]),
            bypass_whitelist=bool(row["bypass_whitelist"]),
            antiraid=AntiRaidConfig.from_json(row["antiraid_json"]),
            automod=AutomodMeta.from_json(row["automod_json"]),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
            removed_at=row["removed_at"],
        )


@dataclass(frozen=True, slots=True)
class WhitelistEntry:
    guild_id: int
    target_type: str
    target_id: int
    added_by: int
    note: str | None
    created_at: int


@dataclass(frozen=True, slots=True)
class CommandGrant:
    guild_id: int
    command_key: str
    target_type: str
    target_id: int
    unlimited: bool
    added_by: int
    created_at: int


@dataclass(frozen=True, slots=True)
class ModerationCase:
    id: int
    guild_id: int
    action: str
    target_id: int | None
    moderator_id: int
    reason: str | None
    duration_seconds: int | None
    metadata: dict[str, Any]
    created_at: int


@dataclass(frozen=True, slots=True)
class WarningEntry:
    id: int
    guild_id: int
    user_id: int
    moderator_id: int
    reason: str
    case_id: int | None
    created_at: int


@dataclass(frozen=True, slots=True)
class JailRecord:
    guild_id: int
    user_id: int
    role_ids: tuple[int, ...]
    jailed_by: int
    reason: str | None
    jailed_at: int
    expires_at: int | None


@dataclass(frozen=True, slots=True)
class MuteRecord:
    guild_id: int
    user_id: int
    muted_by: int
    reason: str | None
    muted_at: int
    expires_at: int | None


@dataclass(frozen=True, slots=True)
class AccessDecision:
    allowed: bool
    unlimited: bool = False
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SanctionResult:
    success: bool
    punishment: str
    detail: str
    case_id: int | None = None
