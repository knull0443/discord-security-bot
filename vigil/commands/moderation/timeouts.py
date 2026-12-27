"""Mute commands: mute (Muted role) and unmute."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, clean_reason, require_bot_permissions, split_optional_duration
from vigil.commands.moderation.common import build_moderation_embed
from vigil.commands.targets import MemberTarget
from vigil.constants import MAX_SANCTION_SECONDS, MIN_SANCTION_SECONDS
from vigil.core.errors import HierarchyError, NotFoundError
from vigil.security.mute import MUTE_ROLE_NAME

if TYPE_CHECKING:
    from vigil.bot import VigilBot


def expiry_text(timestamp: int | None) -> str:
    if timestamp is None:
        return "Indefinite (until unmuted)"
    moment = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    return f"{discord.utils.format_dt(moment, 'f')} ({discord.utils.format_dt(moment, 'R')})"


class TimeoutCommands(VigilCog):
    """Role-based mutes: the bot-managed Muted role blocks writing and speaking.

    The role and its channel overwrites are created on first use. Mutes are
    stored in SQLite so they survive rejoins and expire automatically.
    """

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    @commands.hybrid_command(
        name="mute",
        description="Mute a member with the Muted role so they cannot send messages, react or speak.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        member="Member to mute: mention, raw ID or username.",
        duration="Optional duration (10m, 1h, 2d; 1 minute to 28 days). Omit, or use `perm`, for an indefinite mute.",
        reason="Optional reason shown in the case and logs.",
    )
    async def mute(
        self, ctx: commands.Context, member: MemberTarget, duration: str | None = None, *, reason: str = ""
    ) -> None:
        """Gives the member the Muted role. Omit the duration for an indefinite mute."""
        bundle, actor = await self.check_access(ctx, "mute")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, member, bundle)
        if not allowed:
            raise HierarchyError(why)
        seconds, clean = split_optional_duration(
            duration, reason, minimum=MIN_SANCTION_SECONDS, maximum=MAX_SANCTION_SECONDS
        )
        require_bot_permissions(guild, "manage_roles")
        await ctx.defer()
        record = await self.bot.mute.mute(
            guild, member, duration_seconds=seconds, moderator_id=actor.id, reason=clean
        )
        updated = await self.bot.config.get(guild.id)
        role_id = updated.settings.mute_role_id
        role_text = f"<@&{role_id}>" if role_id else f"`{MUTE_ROLE_NAME}`"
        case = await self.bot.moderation_repo.create_case(
            guild.id, "mute", member.id, actor.id, reason=clean,
            duration_seconds=seconds or None,
            metadata={
                "source": "command",
                "role_id": role_id,
                "expires_at": record.expires_at,
            },
        )
        embed = build_moderation_embed(
            title="Member Muted",
            color=bundle.settings.theme_color, actor=actor, target=member,
            action="Mute (role)", duration_seconds=seconds or None, reason=clean,
            outcome=(
                f"**{member}** received the {role_text} role and can no longer send messages, "
                f"react or speak. Release: {expiry_text(record.expires_at)}."
            ),
            case=case,
        )
        confirm = f"**Member muted.** {member.mention} · {expiry_text(record.expires_at)} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)

    @commands.hybrid_command(
        name="unmute",
        description="Remove the Muted role and any lingering timeout from a member.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        member="Member to unmute: mention, raw ID or username.",
        reason="Optional reason shown in the case and logs.",
    )
    async def unmute(self, ctx: commands.Context, member: MemberTarget, *, reason: str = "") -> None:
        """Removes the Muted role and clears any lingering native timeout."""
        bundle, actor = await self.check_access(ctx, "unmute")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, member, bundle)
        if not allowed:
            raise HierarchyError(why)
        clean = clean_reason(reason)
        require_bot_permissions(guild, "manage_roles")
        await ctx.defer()
        had_mute, message = await self.bot.mute.unmute(guild, member.id, reason=clean, member=member)
        if not had_mute:
            raise NotFoundError(f"**{member}** is not muted.")
        case = await self.bot.moderation_repo.create_case(
            guild.id, "unmute", member.id, actor.id, reason=clean,
            metadata={"source": "command"},
        )
        embed = build_moderation_embed(
            title="Member Unmuted",
            color=bundle.settings.theme_color, actor=actor, target=member,
            action="Unmute (Muted role removed, lingering timeout cleared)", reason=clean,
            outcome=f"{message} **{member}** can write and speak again.",
            case=case,
        )
        confirm = f"**Member unmuted.** {member.mention} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(TimeoutCommands(bot))
