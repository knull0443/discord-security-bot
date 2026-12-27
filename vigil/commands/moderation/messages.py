"""Message and channel utilities: clear and slowmode."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.commands.targets import MemberTarget
from vigil.core.duration import format_duration, parse_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import SanctionError, ValidationError
from vigil.security.sanctions import audit_reason

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.commands.moderation.messages")

MAX_CLEAR_AMOUNT = 1000
MAX_SLOWMODE_SECONDS = 21600  # Discord's 6 hour limit


def _can_purge(channel: discord.abc.GuildChannel, guild: discord.Guild) -> bool:
    me = guild.me
    if me is None:
        return False
    perms = channel.permissions_for(me)
    return bool(perms.manage_messages and perms.read_message_history)


class MessageCommands(VigilCog):
    """Bulk message removal and slowmode control."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    @commands.hybrid_command(
        name="clear",
        description="Bulk delete recent messages, optionally only from one member.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        amount="How many recent messages to scan (1–1000).",
        user="Optional: only delete messages authored by this member (mention, ID or username).",
    )
    async def clear(
        self, ctx: commands.Context, amount: int, user: MemberTarget | None = None
    ) -> None:
        """Deletes up to ``amount`` recent messages from the current channel."""
        bundle, actor = await self.check_access(ctx, "clear")
        guild = ctx.guild
        assert guild is not None
        channel = ctx.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            raise ValidationError("Messages can only be cleared in text channels and threads.")
        if not 1 <= amount <= MAX_CLEAR_AMOUNT:
            raise ValidationError(f"Amount must be between 1 and {MAX_CLEAR_AMOUNT}.")
        if guild.me is None or not channel.permissions_for(guild.me).manage_messages:
            raise SanctionError(
                f"I need **Manage Messages** and **Read Message History** in {channel.mention} to clear messages."
            )
        if not _can_purge(channel, guild):
            raise SanctionError(
                f"I need **Read Message History** in {channel.mention} to clear messages."
            )
        await ctx.defer(ephemeral=True)
        reason_text = audit_reason(f"{actor} ({actor.id}): clear command")
        try:
            if user is not None:
                deleted = await channel.purge(
                    limit=amount,
                    check=lambda message: message.author.id == user.id,
                    bulk=True,
                    reason=reason_text,
                )
            else:
                deleted = await channel.purge(limit=amount, bulk=True, reason=reason_text)
        except discord.Forbidden as exc:
            raise SanctionError(
                f"Discord denied message deletion in {channel.mention}. Check my permissions."
            ) from exc
        except discord.HTTPException as exc:
            raise SanctionError("Discord rejected the purge request. Try again shortly.") from exc

        count = len(deleted)
        filter_text = f"messages from {user.mention}" if user is not None else "all messages"
        case = await self.bot.moderation_repo.create_case(
            guild.id, "clear", user.id if user is not None else None, actor.id,
            reason=f"Cleared {count} message(s) ({filter_text}, scanned up to {amount})",
            metadata={
                "source": "command", "channel_id": channel.id, "amount": amount,
                "deleted": count, "user_filter": user.id if user is not None else None,
            },
        )
        embed = EmbedFactory.log("Messages Cleared", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{actor.mention}\n`{actor.id}`")
        EmbedFactory.add_field(embed, "Target", f"{channel.mention}\n`{channel.id}`")
        EmbedFactory.add_field(embed, "Action", "Clear messages")
        EmbedFactory.add_field(embed, "Requested Scan", f"**{amount}** message(s)")
        EmbedFactory.add_field(embed, "Deleted", f"**{count}** message(s)")
        EmbedFactory.add_field(embed, "Filter", filter_text)
        EmbedFactory.add_field(embed, "Outcome", f"Deleted **{count}** message(s) from {channel.mention}.", inline=False)
        EmbedFactory.add_field(embed, "Case", f"#{case.id}")
        confirm = f"**Messages cleared.** Deleted {count} in {channel.mention} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed, ephemeral=True, owner_dm=False)

    @commands.hybrid_command(
        name="slowmode",
        description="Set, change or disable slowmode for a text channel.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        duration="Delay per message (for example 5s, 30s, 2m) or `off`. Omit to view the current setting.",
        channel="Text channel to change (defaults to the current channel).",
    )
    async def slowmode(
        self,
        ctx: commands.Context,
        duration: str | None = None,
        channel: discord.TextChannel | None = None,
    ) -> None:
        """Sets slowmode between 0 and 6 hours; use ``off``/``0`` to disable."""
        bundle, actor = await self.check_access(ctx, "slowmode")
        guild = ctx.guild
        assert guild is not None
        target = channel or ctx.channel
        if not isinstance(target, discord.TextChannel):
            raise ValidationError("Slowmode can only be set on text channels.")
        if duration is None:
            embed = EmbedFactory.base(
                "🐌 Slowmode",
                f"{target.mention} currently has a slowmode of **{format_duration(target.slowmode_delay)}** "
                f"({target.slowmode_delay}s).\n"
                f"Usage: `{bundle.settings.prefix}slowmode <duration|off> [#channel]` — for example "
                f"`{bundle.settings.prefix}slowmode 10s` or `{bundle.settings.prefix}slowmode off`.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        try:
            seconds = parse_duration(
                duration, minimum=1, maximum=MAX_SLOWMODE_SECONDS, allow_zero=True, label="slowmode"
            )
        except ValidationError as exc:
            raise ValidationError(
                f"{exc.message} Maximum slowmode is 6 hours (6h)."
            ) from exc
        me = guild.me
        if me is None or not target.permissions_for(me).manage_channels:
            raise SanctionError(f"I need **Manage Channels** in {target.mention} to change slowmode.")
        previous = target.slowmode_delay
        await ctx.defer(ephemeral=True)
        try:
            await target.edit(
                slowmode_delay=seconds,
                reason=audit_reason(f"{actor} ({actor.id}): slowmode set to {seconds}s"),
            )
        except discord.Forbidden as exc:
            raise SanctionError(f"Discord denied editing slowmode in {target.mention}.") from exc
        except discord.HTTPException as exc:
            raise SanctionError("Discord rejected the slowmode update. Try again shortly.") from exc

        case = await self.bot.moderation_repo.create_case(
            guild.id, "slowmode", None, actor.id,
            reason=f"Slowmode changed from {previous}s to {seconds}s",
            metadata={"source": "command", "channel_id": target.id, "previous": previous, "seconds": seconds},
        )
        embed = EmbedFactory.log("Slowmode Updated", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{actor.mention}\n`{actor.id}`")
        EmbedFactory.add_field(embed, "Target", f"{target.mention}\n`{target.id}`")
        EmbedFactory.add_field(embed, "Action", "Slowmode")
        EmbedFactory.add_field(embed, "Previous", f"{format_duration(previous)} ({previous}s)")
        EmbedFactory.add_field(embed, "New", f"{format_duration(seconds)} ({seconds}s)")
        EmbedFactory.add_field(
            embed, "Outcome",
            "Slowmode disabled." if seconds == 0 else f"Members must wait {format_duration(seconds)} between messages.",
        )
        EmbedFactory.add_field(embed, "Case", f"#{case.id}")
        confirm = f"**Slowmode updated.** {target.mention} · {format_duration(seconds)} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed, ephemeral=True, owner_dm=False)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(MessageCommands(bot))
