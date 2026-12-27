"""Shared helpers for every command cog.

All user-facing commands call :meth:`VigilCog.check_access` first. It applies
the centralized access policy (owners, default bypass, explicit grants and
command enable/disable) and returns the cached guild bundle for the rest of
the command.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable

import discord
from discord.ext import commands

from vigil.constants import BRAND_COLOR
from vigil.core.defaults import COMMAND_KEYS
from vigil.core.duration import parse_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import AccessDenied, SanctionError, ValidationError

if TYPE_CHECKING:
    from vigil.bot import VigilBot
    from vigil.services.config_service import GuildBundle
    from vigil.security.policy import PolicyService

NO_REASON = "No reason provided"


def clean_reason(raw: str | None, *, default: str = NO_REASON, limit: int = 480) -> str:
    text = " ".join((raw or "").split()).strip()
    if not text:
        text = default
    return text[:limit]


def parse_snowflake(raw: str, *, label: str = "ID") -> int:
    """Parse a raw snowflake, mention or ``<@!id>`` / ``<@&id>`` / ``<#id>`` token."""
    text = (raw or "").strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    if text.startswith("@"):
        text = text[1:]
    text = text.lstrip("&!#")
    if not text.isdigit() or not (15 <= len(text) <= 21):
        raise ValidationError(f"Invalid {label}. Provide a Discord ID (15–21 digits) or a mention.")
    value = int(text)
    if value <= 0:
        raise ValidationError(f"Invalid {label}.")
    return value


def require_bot_permissions(guild: discord.Guild, *permissions: str) -> None:
    """Raise a clear error when the bot is missing required guild permissions."""
    me = guild.me
    if me is None:
        raise SanctionError("I could not resolve my own member in this server.")
    missing = [
        attribute.replace("_", " ").title() for attribute in permissions
        if not getattr(me.guild_permissions, attribute, False)
    ]
    if missing:
        formatted = ", ".join(f"**{item}**" for item in missing)
        raise SanctionError(f"I am missing the required permission(s): {formatted}.")


def split_optional_duration(
    token: str | None,
    rest: str | None,
    *,
    minimum: int = 60,
    maximum: int = 28 * 24 * 60 * 60,
    allow_zero: bool = True,
) -> tuple[int, str]:
    """Parse an optional leading duration token for commands like jail/lock.

    If ``token`` is not a valid duration it is treated as the first word of the
    reason, so both ``jail @user 1h spamming`` and ``jail @user spamming`` work.
    """
    default_reason = clean_reason(rest)
    if token is None or not str(token).strip():
        return 0, default_reason
    raw = str(token).strip()
    if raw.lower() in {"0", "none", "off", "perm", "permanent", "forever"}:
        return 0, default_reason
    try:
        seconds = parse_duration(raw, minimum=minimum, maximum=maximum, allow_zero=allow_zero, label="duration")
    except ValidationError:
        combined = f"{raw} {rest}".strip() if rest else raw
        return 0, clean_reason(combined)
    return seconds, default_reason


class VigilCog(commands.Cog):
    """Base cog with access control, theming and response helpers."""

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    # ------------------------------------------------------------------- access
    @property
    def policy(self) -> "PolicyService":
        return self.bot.policy

    async def _author_member(self, ctx: commands.Context) -> discord.Member:
        guild = ctx.guild
        if guild is None:
            raise AccessDenied("This command can only be used inside a server.")
        author = ctx.author
        if isinstance(author, discord.Member) and author.guild.id == guild.id:
            return author
        member = guild.get_member(author.id)
        if member is None:
            try:
                member = await guild.fetch_member(author.id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
                raise AccessDenied("I could not verify your membership in this server.") from exc
        return member

    def _prefix(self, ctx: commands.Context) -> str:
        if ctx.guild is not None:
            cached = self.bot.config.peek(ctx.guild.id)
            if cached is not None:
                return cached.settings.prefix
        return self.bot.settings.default_prefix

    async def check_access(
        self, ctx: commands.Context, command_key: str
    ) -> tuple["GuildBundle", discord.Member]:
        """Verify the invoking member may use ``command_key``.

        Returns the guild configuration bundle and the invoking member, or
        raises :class:`AccessDenied` with a user-safe explanation.
        """
        if command_key not in COMMAND_KEYS:  # pragma: no cover - programming error
            raise AccessDenied(f"Unknown command key `{command_key}`.")
        guild = ctx.guild
        if guild is None:
            raise AccessDenied("This command can only be used inside a server.")
        if not self.bot.is_active_guild(guild.id):
            raise AccessDenied("This bot is inactive in this server.")
        member = await self._author_member(ctx)
        bundle = await self.bot.config.get(guild.id)
        decision = self.bot.policy.can_use_command(guild, member, bundle, command_key)
        if not decision.allowed:
            prefix = bundle.settings.prefix
            if decision.reason == "command_disabled":
                raise AccessDenied(
                    f"The `{command_key}` command is disabled in this server. "
                    f"An authorized user can re-enable it with `{prefix}access enable {command_key}`."
                )
            raise AccessDenied(
                f"You do not have access to `{command_key}` in this server. "
                f"Ask an administrator for a command grant (for example `{prefix}access grantrole {command_key} @Role`)."
            )
        return bundle, member

    # -------------------------------------------------------------------- theme
    async def theme_color(self, ctx: commands.Context) -> int:
        if ctx.guild is None:
            return BRAND_COLOR
        cached = self.bot.config.peek(ctx.guild.id)
        if cached is not None:
            return cached.settings.theme_color
        bundle = await self.bot.config.get(ctx.guild.id)
        return bundle.settings.theme_color

    # ---------------------------------------------------------------- responses
    async def respond(
        self,
        ctx: commands.Context,
        embed: discord.Embed,
        *,
        ephemeral: bool = False,
        delete_after: float | None = None,
        view: discord.ui.View | None = None,
    ) -> discord.Message | None:
        """Send an embed safely for prefix and slash invocations."""
        if ctx.interaction is not None:
            return await ctx.send(embed=embed, ephemeral=ephemeral, view=view)
        return await ctx.send(
            embed=embed,
            delete_after=delete_after,
            allowed_mentions=discord.AllowedMentions.none(),
            view=view,
        )

    async def notify(
        self,
        ctx: commands.Context,
        title: str,
        description: str | None = None,
        *,
        fields: Iterable[tuple[str, Any, bool]] | None = None,
        ephemeral: bool = False,
        delete_after: float | None = None,
    ) -> discord.Message | None:
        """Send an embed using the guild's theme colour."""
        color = await self.theme_color(ctx)
        embed = EmbedFactory.base(title, description, color=color)
        if fields:
            for name, value, inline in fields:
                EmbedFactory.add_field(embed, name, value, inline=inline)
        return await self.respond(ctx, embed, ephemeral=ephemeral, delete_after=delete_after)

    async def respond_to_moderation(
        self,
        ctx: commands.Context,
        confirmation: str,
        log_embed: discord.Embed,
        *,
        log_channel: str = "moderation",
        ephemeral: bool = False,
        owner_dm: bool = True,
    ) -> None:
        """Let a log posted in the prefix command's channel serve as its confirmation."""
        assert ctx.guild is not None
        logged_in = await self.bot.notifications.send_command_log(
            ctx.guild, log_embed, log_channel, owner_dm=owner_dm
        )
        if ctx.interaction is None and logged_in == ctx.channel.id:
            return
        await ctx.send(
            confirmation,
            ephemeral=ephemeral,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def confirm(self, ctx: commands.Context, title: str, description: str, **kwargs: Any) -> None:
        await self.notify(ctx, f"✅ {title}", description, **kwargs)

    async def fail(self, ctx: commands.Context, title: str, description: str, **kwargs: Any) -> None:
        await self.notify(ctx, f"❌ {title}", description, **kwargs)
