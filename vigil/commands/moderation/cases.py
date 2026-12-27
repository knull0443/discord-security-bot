"""Moderation case history browser."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.commands.targets import UserTarget
from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory, truncate
from vigil.core.errors import ValidationError

if TYPE_CHECKING:
    from vigil.bot import VigilBot

PAGE_SIZE = 10

ACTION_LABELS: dict[str, str] = {
    "ban": "Ban",
    "unban": "Unban",
    "softban": "Softban",
    "kick": "Kick",
    "mute": "Mute (role)",
    "unmute": "Unmute",
    "jail": "Jail",
    "unjail": "Unjail",
    "warn": "Warn",
    "delwarn": "Warning Removed",
    "clear": "Messages Cleared",
    "lock": "Channel Locked",
    "unlock": "Channel Unlocked",
    "lockall": "Server Locked",
    "unlockall": "Server Unlocked",
    "slowmode": "Slowmode",
    "antinuke_ban": "Anti-Nuke: Ban",
    "antinuke_kick": "Anti-Nuke: Kick",
    "antinuke_jail": "Anti-Nuke: Jail",
    "antinuke_mute": "Anti-Nuke: Mute",
    "antinuke_jail_mute": "Anti-Nuke: Jail + Mute",
    "automod_ban": "AutoMod: Ban",
    "automod_kick": "AutoMod: Kick",
    "automod_jail": "AutoMod: Jail",
    "automod_mute": "AutoMod: Mute",
    "automod_jail_mute": "AutoMod: Jail + Mute",
}


def action_label(action: str) -> str:
    return ACTION_LABELS.get(action, action.replace("_", " ").title())


class CaseCommands(VigilCog):
    """Paginated view over moderation cases stored in SQLite."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    @commands.hybrid_command(
        name="cases",
        description="Browse moderation cases for the server (optionally filtered to one user).",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        user="Optional: only show cases targeting this user (mention, ID or username).",
        page="Page number (10 cases per page).",
    )
    async def cases(
        self,
        ctx: commands.Context,
        user: UserTarget | None = None,
        page: int = 1,
    ) -> None:
        """Lists cases newest first with action, target, moderator, reason and case ID."""
        bundle, _ = await self.check_access(ctx, "cases")
        guild = ctx.guild
        assert guild is not None
        if page < 1:
            raise ValidationError("Page numbers start at 1.")
        target_id = user.id if user is not None else None
        total = await self.bot.moderation_repo.count_cases(guild.id, target_id=target_id)
        if total == 0:
            embed = EmbedFactory.base(
                "📁 Moderation Cases",
                (
                    f"No moderation cases found for **{user}**."
                    if user is not None
                    else "No moderation cases have been recorded in this server yet."
                ),
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        pages = max(1, math.ceil(total / PAGE_SIZE))
        if page > pages:
            raise ValidationError(
                f"Page **{page}** does not exist. There {'is' if pages == 1 else 'are'} **{pages}** page(s)."
            )
        entries = await self.bot.moderation_repo.list_cases(
            guild.id, target_id=target_id, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
        )
        scope = f" for **{user}**" if user is not None else ""
        embed = EmbedFactory.base(
            f"📁 Moderation Cases{scope}",
            f"Total cases: **{total}** · showing {len(entries)} per page",
            color=bundle.settings.theme_color,
        )
        for case in entries:
            target_text = f"<@{case.target_id}> (`{case.target_id}`)" if case.target_id else "—"
            lines = [
                f"**Target:** {target_text}",
                f"**Moderator:** <@{case.moderator_id}> (`{case.moderator_id}`)",
                f"**When:** <t:{case.created_at}:f> (<t:{case.created_at}:R>)",
                f"**Reason:** {truncate(case.reason or 'No reason provided', 240)}",
            ]
            if case.duration_seconds:
                lines.append(f"**Duration:** {format_duration(case.duration_seconds)}")
            EmbedFactory.add_field(
                embed,
                f"Case #{case.id} · {action_label(case.action)}",
                "\n".join(lines),
                inline=False,
            )
        embed.set_footer(text=f"{self.bot.brand_name} • Page {page}/{pages} • {total} case(s)")
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(CaseCommands(bot))
