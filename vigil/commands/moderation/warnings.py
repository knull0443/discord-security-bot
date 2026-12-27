"""Warning commands: warn, warnings, delwarn."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, clean_reason
from vigil.commands.moderation.common import build_moderation_embed
from vigil.commands.targets import MemberTarget, UserTarget
from vigil.core.embeds import EmbedFactory, truncate
from vigil.core.errors import HierarchyError, NotFoundError

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.commands.moderation.warnings")


def _stamp(ts: int) -> str:
    return f"<t:{int(ts)}:f> (<t:{int(ts)}:R>)"


class WarningCommands(VigilCog):
    """Persistent warnings with case links and moderation logging."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    @commands.hybrid_command(
        name="warn",
        description="Warn a member and store the warning in their record.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        member="Member to warn: mention, raw ID or username.",
        reason="Optional reason for the warning.",
    )
    async def warn(self, ctx: commands.Context, member: MemberTarget, *, reason: str = "") -> None:
        """Adds a warning, logs it and sends a best-effort DM to the member."""
        bundle, actor = await self.check_access(ctx, "warn")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, member, bundle)
        if not allowed:
            raise HierarchyError(why)
        clean = clean_reason(reason)
        await ctx.defer()
        case = await self.bot.moderation_repo.create_case(
            guild.id, "warn", member.id, actor.id, reason=clean,
            metadata={"source": "command", "channel_id": getattr(ctx.channel, "id", None)},
        )
        warning = await self.bot.moderation_repo.create_warning(
            guild.id, member.id, actor.id, clean, case_id=case.id
        )
        total = await self.bot.moderation_repo.count_warnings(guild.id, member.id)

        # Best-effort DM so the member knows why they were warned.
        dm_embed = EmbedFactory.warning(
            f"⚠️ You were warned in {guild.name}",
            f"**Reason:** {clean}\n**Total warnings here:** {total}",
            color=bundle.settings.theme_color,
        )
        dm_embed.set_footer(text=f"Warning #{warning.id} · Case #{case.id}")
        try:
            await member.send(embed=dm_embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            pass

        embed = build_moderation_embed(
            title="Warning Issued",
            color=bundle.settings.theme_color, actor=actor, target=member, action="Warn",
            reason=clean,
            outcome=f"Warning **#{warning.id}** issued to **{member}**. Total warnings on record: **{total}**.",
            case=case,
        )
        confirm = f"**Warning #{warning.id} issued.** {member.mention} · {total} on record · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)

    @commands.hybrid_command(
        name="warnings",
        description="List the newest warnings for a member.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(user="Member or user whose warnings should be listed: mention, raw ID or username.")
    async def warnings(self, ctx: commands.Context, user: UserTarget) -> None:
        """Shows up to the 10 newest warnings with IDs, moderators and dates."""
        bundle, _ = await self.check_access(ctx, "warnings")
        guild = ctx.guild
        assert guild is not None
        entries = await self.bot.moderation_repo.list_warnings(guild.id, user.id, limit=10)
        total = await self.bot.moderation_repo.count_warnings(guild.id, user.id)
        if not entries:
            embed = EmbedFactory.base(
                "📋 Warnings",
                f"**{user}** has no warnings in this server.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        embed = EmbedFactory.base(
            f"📋 Warnings for {user}",
            f"Total warnings: **{total}** · showing the **{len(entries)}** newest. "
            f"Remove one with `{bundle.settings.prefix}delwarn <warning_id>`.",
            color=bundle.settings.theme_color,
        )
        for warning in entries:
            case_text = f" · Case #{warning.case_id}" if warning.case_id else ""
            EmbedFactory.add_field(
                embed,
                f"Warning #{warning.id}{case_text}",
                f"**Moderator:** <@{warning.moderator_id}> (`{warning.moderator_id}`)\n"
                f"**When:** {_stamp(warning.created_at)}\n"
                f"**Reason:** {truncate(warning.reason, 400)}",
                inline=False,
            )
        await self.respond(ctx, embed, ephemeral=True)

    @commands.hybrid_command(
        name="delwarn",
        description="Delete a warning by its warning ID.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        warning_id="The numeric warning ID shown by the warnings command.",
        reason="Optional reason for removing the warning.",
    )
    async def delwarn(self, ctx: commands.Context, warning_id: int, *, reason: str = "") -> None:
        """Removes a warning from the record and logs the removal."""
        bundle, actor = await self.check_access(ctx, "delwarn")
        guild = ctx.guild
        assert guild is not None
        warning = await self.bot.moderation_repo.delete_warning(guild.id, warning_id)
        if warning is None:
            raise NotFoundError(f"Warning **#{warning_id}** was not found in this server.")
        clean = clean_reason(reason, default="Warning removed")
        case = await self.bot.moderation_repo.create_case(
            guild.id, "delwarn", warning.user_id, actor.id, reason=clean,
            metadata={
                "source": "command",
                "warning_id": warning_id,
                "warning_reason": warning.reason,
                "warning_moderator_id": warning.moderator_id,
            },
        )
        remaining = await self.bot.moderation_repo.count_warnings(guild.id, warning.user_id)
        embed = build_moderation_embed(
            title="Warning Removed",
            color=bundle.settings.theme_color, actor=actor,
            target=f"<@{warning.user_id}> (`{warning.user_id}`)",
            action=f"Delete warning #{warning.id}", reason=clean,
            outcome=(
                f"Warning **#{warning.id}** was removed. Remaining warnings: **{remaining}**. "
                f"Original reason: {truncate(warning.reason, 300)}"
            ),
            case=case,
        )
        confirm = f"**Warning #{warning.id} removed.** {remaining} on record · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(WarningCommands(bot))
