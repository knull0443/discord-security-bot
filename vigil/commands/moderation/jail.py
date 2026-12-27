"""Jail commands: jail (strip roles, isolate) and unjail (restore roles)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, clean_reason, require_bot_permissions, split_optional_duration
from vigil.commands.moderation.common import build_moderation_embed
from vigil.commands.targets import MemberTarget, UserTarget
from vigil.constants import MAX_SANCTION_SECONDS, MIN_SANCTION_SECONDS
from vigil.core.emojis import emojify
from vigil.core.errors import HierarchyError, NotFoundError

if TYPE_CHECKING:
    from vigil.bot import VigilBot


def expiry_text(timestamp: int | None) -> str:
    if timestamp is None:
        return "Indefinite (until unjailed)"
    moment = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    return f"{discord.utils.format_dt(moment, 'f')} ({discord.utils.format_dt(moment, 'R')})"


class JailCommands(VigilCog):
    """Jail removes all removable roles and gives the member the Jail role.

    The removed role IDs are stored so ``unjail`` (or the automatic expiry
    task) restores them. Jail records survive rejoins.
    """

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    @commands.hybrid_command(
        name="jail",
        description="Jail a member: strip their roles and isolate them until unjail or expiry.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        member="Member to jail: mention, raw ID or username.",
        duration="Optional duration (10m, 1h, 1d…). Omit, or use `perm`, for an indefinite jail.",
        reason="Optional reason shown in the case and logs.",
    )
    async def jail(
        self, ctx: commands.Context, member: MemberTarget, duration: str | None = None, *, reason: str = ""
    ) -> None:
        """Jails a member. Removed roles are saved and restored on release."""
        bundle, actor = await self.check_access(ctx, "jail")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, member, bundle)
        if not allowed:
            raise HierarchyError(why)
        require_bot_permissions(guild, "manage_roles")
        seconds, clean = split_optional_duration(
            duration, reason, minimum=MIN_SANCTION_SECONDS, maximum=MAX_SANCTION_SECONDS
        )
        await ctx.defer()
        record = await self.bot.jail.jail(
            guild, member, duration_seconds=seconds, moderator_id=actor.id, reason=clean
        )
        jail_channel_id = bundle.settings.jail_channel_id
        if ctx.interaction is not None or jail_channel_id != ctx.channel.id:
            await member_add_jail_notice(guild, member, jail_channel_id, timed=record.expires_at is not None)
        case = await self.bot.moderation_repo.create_case(
            guild.id, "jail", member.id, actor.id, reason=clean,
            duration_seconds=seconds or None,
            metadata={
                "source": "command",
                "saved_role_ids": list(record.role_ids),
                "expires_at": record.expires_at,
            },
        )
        embed = build_moderation_embed(
            title="Member Jailed",
            color=bundle.settings.theme_color, actor=actor, target=member,
            action="Jail (roles stripped, jail role applied)", reason=clean,
            outcome=(
                f"**{member}** was jailed. **{len(record.role_ids)}** role(s) saved for restoration. "
                f"Release: {expiry_text(record.expires_at)}."
            ),
            duration_seconds=seconds or None, case=case,
        )
        confirm = f"**Member jailed.** {member.mention} · {expiry_text(record.expires_at)} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)

    @commands.hybrid_command(
        name="unjail",
        description="Release a jailed member and restore the roles saved when they were jailed.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        member="Member to release: mention, raw ID or username.",
        reason="Optional reason shown in the case and logs.",
    )
    async def unjail(self, ctx: commands.Context, member: UserTarget, *, reason: str = "") -> None:
        """Restores saved roles, removes the jail role and clears any timeout."""
        bundle, actor = await self.check_access(ctx, "unjail")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, member, bundle)
        if not allowed:
            raise HierarchyError(why)
        require_bot_permissions(guild, "manage_roles")
        clean = clean_reason(reason)
        await ctx.defer()
        had_record, message, restored = await self.bot.jail.unjail(
            guild, member.id, reason=clean
        )
        if not had_record:
            raise NotFoundError(f"**{member}** is not in this server's jail records.")
        case = await self.bot.moderation_repo.create_case(
            guild.id, "unjail", member.id, actor.id, reason=clean,
            metadata={"source": "command", "restored_roles": restored},
        )
        embed = build_moderation_embed(
            title="Member Unjailed",
            color=bundle.settings.theme_color, actor=actor, target=member,
            action="Unjail (jail role removed, saved roles restored, timeout cleared)",
            reason=clean,
            outcome=f"{message} Restored **{restored}** role(s).",
            case=case,
        )
        confirm = f"**Member released.** {member.mention} · {restored} roles restored · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)


async def member_add_jail_notice(
    guild: discord.Guild, member: discord.Member, jail_channel_id: int | None, *, timed: bool
) -> None:
    """Best-effort heads-up in the jail channel (never fails the command)."""
    if not jail_channel_id:
        return
    channel = guild.get_channel(jail_channel_id)
    if not isinstance(channel, discord.TextChannel):
        return
    release = (
        "You will be released automatically when your sentence ends."
        if timed else "A moderator can release you."
    )
    try:
        await channel.send(
            emojify(
                f"⛓️ {member.mention} you have been jailed by the moderation team. {release}"
            ),
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
    except (discord.Forbidden, discord.HTTPException):
        pass


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(JailCommands(bot))
