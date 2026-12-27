"""Flexible target resolution shared by moderation slash and prefix commands.

Slash commands normally expose member/user pickers, which do not let a
moderator type a raw Discord ID. The converters below are ``commands.Converter``
subclasses, so hybrid commands turn them into plain text options where a
mention, a raw ID, a username or a picker mention all work. The same helpers
are exported for optional parameters (for example the ``clear`` user filter).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from vigil.core.errors import NotFoundError, ValidationError

if TYPE_CHECKING:
    from vigil.bot import VigilBot

_MENTION_RE = re.compile(r"^<@!?(\d{15,21})>$")
_TARGET_HINT = "Use a mention, a raw Discord ID or their exact username."


class UserRef:
    """Minimal snowflake stand-in for a user who cannot be fetched.

    Ban/unban only need ``id``; the extra string fields keep confirmation
    embeds readable when the user is not in the server.
    """

    __slots__ = ("id",)

    def __init__(self, user_id: int) -> None:
        self.id = int(user_id)

    @property
    def mention(self) -> str:
        return f"<@{self.id}>"

    @property
    def name(self) -> str:
        return f"User {self.id}"

    def __str__(self) -> str:
        return self.name


def _parse_user_id(raw: str) -> int | None:
    text = (raw or "").strip()
    match = _MENTION_RE.match(text)
    if match:
        return int(match.group(1))
    if text.isdigit() and 15 <= len(text) <= 21:
        return int(text)
    return None


def _member_names(member: Any) -> set[str]:
    names: set[str] = set()
    for attribute in ("name", "display_name", "nick"):
        value = getattr(member, attribute, None)
        if isinstance(value, str) and value.strip():
            names.add(value.strip().casefold())
    text = str(member).strip().casefold()
    if text:
        names.add(text)
    return names


def _guild_members(guild: Any) -> list[Any]:
    return list(getattr(guild, "members", []) or [])


def _match_member_by_name(guild: Any, raw: str) -> Any | None:
    wanted = raw.strip().lstrip("@").casefold()
    if not wanted:
        raise ValidationError(f"Mention a member, provide their user ID or type their username. {_TARGET_HINT}")
    members = _guild_members(guild)
    exact = [member for member in members if wanted in _member_names(member)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValidationError(f"Multiple members match `{raw}`. {_TARGET_HINT}")
    partial = [member for member in members if any(name.startswith(wanted) for name in _member_names(member))]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise ValidationError(f"Multiple members match `{raw}`. {_TARGET_HINT}")
    raise NotFoundError(f"No member matches `{raw}`. {_TARGET_HINT}")


async def _fetch_member(guild: Any, user_id: int) -> Any | None:
    member = guild.get_member(user_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException, AttributeError):
        return None


async def resolve_member(ctx: commands.Context, raw: Any) -> Any:
    """Resolve a guild member from a mention, ID, username or existing object."""
    if not isinstance(raw, str):
        return raw
    guild = ctx.guild
    if guild is None:
        raise ValidationError("Members can only be resolved inside a server.")
    user_id = _parse_user_id(raw)
    if user_id is not None:
        member = await _fetch_member(guild, user_id)
        if member is None:
            raise NotFoundError(
                f"No member with ID `{user_id}` is in this server. {_TARGET_HINT}"
            )
        return member
    return _match_member_by_name(guild, raw)


async def _fetch_user(bot: "VigilBot | None", guild: Any, user_id: int) -> Any | None:
    member = guild.get_member(user_id) if guild is not None else None
    if member is not None:
        return member
    if bot is None:
        return None
    getter = getattr(bot, "get_user", None)
    if callable(getter):
        user = getter(user_id)
        if user is not None:
            return user
    fetcher = getattr(bot, "fetch_user", None)
    if callable(fetcher):
        try:
            return await fetcher(user_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException, AttributeError, RuntimeError):
            return None
    return None


async def resolve_user(ctx: commands.Context, raw: Any) -> Any:
    """Resolve a user (member or outside the server) from a mention, ID or name.

    Raw IDs fall back to a light snowflake stand-in even when Discord cannot
    return the account (for example, a banned user during ``unban``).
    """
    if not isinstance(raw, str):
        return raw
    guild = ctx.guild
    if guild is None:
        raise ValidationError("Users can only be resolved inside a server.")
    user_id = _parse_user_id(raw)
    if user_id is not None:
        user = await _fetch_user(getattr(ctx, "bot", None), guild, user_id)
        return user if user is not None else UserRef(user_id)
    return _match_member_by_name(guild, raw)


class MemberTarget(commands.Converter):
    """Hybrid-command converter accepting a member mention, ID or name."""

    async def convert(self, ctx: commands.Context, argument: str) -> Any:
        return await resolve_member(ctx, argument)


class UserTarget(commands.Converter):
    """Hybrid-command converter accepting a user mention, ID or name."""

    async def convert(self, ctx: commands.Context, argument: str) -> Any:
        return await resolve_user(ctx, argument)
