"""Default per-guild security policies.

Every action has its own limit, reset window and punishment. Nothing is shared.
"""

from __future__ import annotations

from dataclasses import dataclass

from vigil.core.models import ActionConfig, PunishmentType


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    key: str
    label: str
    description: str
    default: ActionConfig
    group: str


def _cfg(
    threshold: int,
    window: int,
    punishment: str,
    duration: int = 0,
    enabled: bool = True,
) -> ActionConfig:
    return ActionConfig(
        enabled=enabled,
        threshold=threshold,
        window_seconds=window,
        punishment=punishment,
        duration_seconds=duration,
    )


_ANTINUKE: tuple[ActionDefinition, ...] = (
    ActionDefinition(
        "ban", "Mass Ban", "Bans performed by a member (manual or command).", _cfg(5, 600, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "kick", "Mass Kick", "Kicks performed by a member (manual or command).", _cfg(5, 600, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "channel_delete", "Channel Delete", "Channels deleted by a member.", _cfg(3, 86400, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "channel_create", "Channel Create", "Channels created by a member.", _cfg(5, 86400, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "channel_update", "Channel Update",
        "Channels edited by a member (name, topic, permissions/overwrites, slowmode, NSFW, category, etc.).",
        _cfg(5, 86400, PunishmentType.BAN), "antinuke",
    ),
    ActionDefinition(
        "role_delete", "Role Delete", "Roles deleted by a member.", _cfg(3, 86400, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "role_create", "Role Create", "Roles created by a member.", _cfg(5, 86400, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "role_update", "Role Update", "Roles edited by a member.",
        _cfg(5, 86400, PunishmentType.BAN), "antinuke",
    ),
    ActionDefinition(
        "webhook_create", "Webhook Create", "Webhooks created by a member.", _cfg(3, 86400, PunishmentType.BAN), "antinuke"
    ),
    ActionDefinition(
        "bot_add", "Unauthorized Bot",
        "Unknown bots added by non-trusted members. The bot is removed and the adder is sanctioned per this policy.",
        _cfg(1, 600, PunishmentType.JAIL, 86400), "antinuke",
    ),
)

_FILTERS: tuple[ActionDefinition, ...] = (
    ActionDefinition(
        "filter_invites", "Invite Links", "Discord server invite links (discord.gg, discord.com/invite, dsc.gg).",
        _cfg(1, 60, PunishmentType.MUTE, 600), "automod",
    ),
    ActionDefinition(
        "filter_links", "External Links", "Any http(s) link not in the trusted domains list.",
        _cfg(1, 60, PunishmentType.MUTE, 600, enabled=False), "automod",
    ),
    ActionDefinition(
        "filter_everyone", "Mass Ping", "@everyone and @here mentions.",
        _cfg(3, 120, PunishmentType.MUTE, 600), "automod",
    ),
    ActionDefinition(
        "filter_mentions", "Mass Mentions", "Messages pinging 5 or more unique members.",
        _cfg(3, 120, PunishmentType.MUTE, 600), "automod",
    ),
    ActionDefinition(
        "filter_spam", "Message Spam", "Rapid message bursts (5 messages within 5 seconds).",
        _cfg(3, 60, PunishmentType.MUTE, 600), "automod",
    ),
    ActionDefinition(
        "filter_caps", "Excessive Caps", "Messages with at least 12 letters and 70% uppercase.",
        _cfg(2, 120, PunishmentType.MUTE, 300, enabled=False), "automod",
    ),
)

ALL_ACTIONS: dict[str, ActionDefinition] = {d.key: d for d in (*_ANTINUKE, *_FILTERS)}
ANTINUKE_KEYS: tuple[str, ...] = tuple(d.key for d in _ANTINUKE)
AUTOMOD_FILTER_NAMES: tuple[str, ...] = tuple(d.key.removeprefix("filter_") for d in _FILTERS)
ANTINUKE_ACTION_NAMES: tuple[str, ...] = ANTINUKE_KEYS


def _clean_key(name: str) -> str:
    return name.strip().lower().lstrip("/,").replace("-", "_").replace(" ", "_")


def filter_key(name: str) -> str:
    from vigil.core.errors import ValidationError

    clean = _clean_key(name).removeprefix("filter_")
    key = f"filter_{clean}"
    if key not in ALL_ACTIONS or ALL_ACTIONS[key].group != "automod":
        raise ValidationError(
            f"Unknown filter `{name}`. Valid filters: {', '.join(AUTOMOD_FILTER_NAMES)}."
        )
    return key


def antinuke_key(name: str) -> str:
    from vigil.core.errors import ValidationError

    clean = _clean_key(name)
    if clean not in ALL_ACTIONS or ALL_ACTIONS[clean].group != "antinuke":
        raise ValidationError(
            f"Unknown anti-nuke action `{name}`. Valid actions: {', '.join(ANTINUKE_KEYS)}."
        )
    return clean


def normalize_command_key(name: str) -> str:
    from vigil.core.errors import ValidationError

    clean = _clean_key(name)
    if clean not in COMMAND_KEYS:
        raise ValidationError(
            f"Unknown command `{name}`. Valid commands: {', '.join(COMMAND_KEYS)}."
        )
    return clean


# Moderation commands that consume an anti-nuke action budget.
COMMAND_ACTION_MAP: dict[str, str] = {
    "ban": "ban",
    "softban": "ban",
    "kick": "kick",
}

COMMAND_KEYS: tuple[str, ...] = (
    "ban", "unban", "softban", "kick", "mute", "unmute", "jail", "unjail",
    "warn", "warnings", "delwarn", "clear", "lock", "unlock", "lockall", "unlockall",
    "slowmode", "cases", "userinfo", "serverinfo", "help", "security", "ping", "botinfo", "invite",
    "config", "antinuke", "antiraid", "automod", "whitelist", "access",
)

PUNISHMENT_CHOICES: tuple[str, ...] = tuple(item.value for item in PunishmentType)
