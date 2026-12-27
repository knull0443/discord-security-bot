"""Channel and server lockdown commands with snapshot restoration."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, clean_reason, split_optional_duration
from vigil.commands.moderation.common import build_moderation_embed
from vigil.constants import MAX_LOCKDOWN_SECONDS, MIN_LOCKDOWN_SECONDS
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import NotFoundError, SanctionError

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.commands.moderation.locks")


def _expiry_text(timestamp: int | None) -> str:
    if timestamp is None:
        return "Until manually unlocked"
    moment = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
    return f"{discord.utils.format_dt(moment, 'f')} ({discord.utils.format_dt(moment, 'R')})"


class LockCommands(VigilCog):
    """Locks deny Send Messages for @everyone and save the previous overwrite.

    Unlocking restores the saved snapshot exactly, including removing the
    overwrite altogether when there was none before the lockdown.
    """

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    def _require_manage_overwrites(self, channel: discord.abc.GuildChannel) -> None:
        guild = channel.guild
        me = guild.me
        if me is None or not channel.permissions_for(me).manage_roles:
            raise SanctionError(
                f"I need **Manage Roles** (Manage Permissions) in {channel.mention} to change its overwrites."
            )

    # --------------------------------------------------------------------- lock
    @commands.hybrid_command(
        name="lock",
        description="Lock a channel by denying Send Messages for @everyone (saves a restorable snapshot).",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        channel="Channel to lock (defaults to the current channel).",
        duration="Optional auto-unlock delay (for example 10m, 1h). Omit or use `perm` for no expiry.",
        reason="Reason shown in logs.",
    )
    async def lock(
        self,
        ctx: commands.Context,
        channel: discord.abc.GuildChannel | None = None,
        duration: str | None = None,
        *,
        reason: str = "",
    ) -> None:
        """Locks one channel, optionally for a limited time."""
        bundle, actor = await self.check_access(ctx, "lock")
        guild = ctx.guild
        assert guild is not None
        target = channel or ctx.channel
        if not isinstance(target, discord.abc.GuildChannel) or not self.bot.lockdown.is_lockable(target):
            raise SanctionError("That channel type cannot be locked. Pick a text, voice or stage channel.")
        self._require_manage_overwrites(target)
        seconds, clean = split_optional_duration(
            duration, reason, minimum=MIN_LOCKDOWN_SECONDS, maximum=MAX_LOCKDOWN_SECONDS
        )
        clean = clean_reason(clean, default="Channel locked by moderator")
        await ctx.defer()
        newly_locked = await self.bot.lockdown.lock_channel(
            guild, target, locked_by=actor.id, reason=clean[:400], duration_seconds=seconds
        )
        now = int(time.time())
        expires = now + seconds if seconds else None
        if not newly_locked:
            if seconds:
                embed = EmbedFactory.warning(
                    "🔒 Channel Already Locked — Expiry Extended",
                    f"{target.mention} was already locked. Automatic unlock is now scheduled for {_expiry_text(expires)}.",
                    color=bundle.settings.theme_color,
                )
                await self.respond(ctx, embed)
                return
            embed = EmbedFactory.warning(
                "🔒 Channel Already Locked",
                f"{target.mention} is already locked. Use `{bundle.settings.prefix}unlock {target.id}` to restore it.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed)
            return

        case = await self.bot.moderation_repo.create_case(
            guild.id, "lock", None, actor.id, reason=clean,
            metadata={"source": "command", "channel_id": target.id, "expires_at": expires},
        )
        embed = build_moderation_embed(
            title="Channel Locked",
            color=bundle.settings.theme_color, actor=actor, target=f"{target.mention}\n`{target.id}`",
            action="Lock channel (@everyone: Send Messages denied, snapshot saved)",
            reason=clean,
            outcome=(
                f"{target.mention} is locked. Automatic unlock: {_expiry_text(expires)}."
            ),
            case=case,
        )
        confirm = f"**Channel locked.** {target.mention} · {_expiry_text(expires)} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed, log_channel="security")

    # ------------------------------------------------------------------- unlock
    @commands.hybrid_command(
        name="unlock",
        description="Unlock a channel and restore the overwrite saved when it was locked.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(channel="Channel to unlock (defaults to the current channel).", reason="Reason shown in logs.")
    async def unlock(
        self,
        ctx: commands.Context,
        channel: discord.abc.GuildChannel | None = None,
        *,
        reason: str = "",
    ) -> None:
        """Restores the saved @everyone overwrite snapshot for one channel."""
        bundle, actor = await self.check_access(ctx, "unlock")
        guild = ctx.guild
        assert guild is not None
        target = channel or ctx.channel
        if not isinstance(target, discord.abc.GuildChannel) or not self.bot.lockdown.is_lockable(target):
            raise SanctionError("That channel type cannot be unlocked.")
        self._require_manage_overwrites(target)
        clean = clean_reason(reason, default="Channel unlocked by moderator")
        await ctx.defer()
        unlocked = await self.bot.lockdown.unlock_channel(guild, target, reason=clean[:400])
        if not unlocked:
            raise NotFoundError(f"{target.mention} is not currently locked.")
        case = await self.bot.moderation_repo.create_case(
            guild.id, "unlock", None, actor.id, reason=clean,
            metadata={"source": "command", "channel_id": target.id},
        )
        embed = build_moderation_embed(
            title="Channel Unlocked",
            color=bundle.settings.theme_color, actor=actor, target=f"{target.mention}\n`{target.id}`",
            action="Unlock channel (@everyone overwrite restored from snapshot)",
            reason=clean,
            outcome=f"{target.mention} was unlocked and its previous permissions were restored.",
            case=case,
        )
        confirm = f"**Channel unlocked.** {target.mention} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed, log_channel="security")

    # ------------------------------------------------------------------ lockall
    @commands.hybrid_command(
        name="lockall",
        description="Lock every channel in the server (emergency lockdown) with an optional auto-unlock delay.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        duration="Optional auto-unlock delay for every channel (for example 15m, 1h). Omit or use `perm` for none.",
        reason="Reason shown in logs.",
    )
    async def lockall(
        self,
        ctx: commands.Context,
        duration: str | None = None,
        *,
        reason: str = "",
    ) -> None:
        """Locks all lockable channels; each channel keeps its own snapshot."""
        bundle, actor = await self.check_access(ctx, "lockall")
        guild = ctx.guild
        assert guild is not None
        seconds, clean = split_optional_duration(
            duration, reason, minimum=MIN_LOCKDOWN_SECONDS, maximum=MAX_LOCKDOWN_SECONDS
        )
        clean = clean_reason(clean, default="Server lockdown by moderator")
        await ctx.defer()
        locked, existing = await self.bot.lockdown.lock_guild(
            guild, locked_by=actor.id, reason=clean[:400], duration_seconds=seconds
        )
        if locked == 0 and existing == 0:
            raise SanctionError(
                "No channels could be locked. Check that I have **Manage Roles** and can view the channels."
            )
        now = int(time.time())
        expires = now + seconds if seconds else None
        case = await self.bot.moderation_repo.create_case(
            guild.id, "lockall", None, actor.id, reason=clean,
            metadata={
                "source": "command", "locked": locked, "already_locked": existing,
                "expires_at": expires,
            },
        )
        embed = build_moderation_embed(
            title="Server Locked",
            color=bundle.settings.theme_color, actor=actor, target=f"**{guild.name}**\n`{guild.id}`",
            action="Lock all channels (@everyone: Send Messages denied)",
            reason=clean,
            outcome=(
                f"Locked **{locked}** channel(s); **{existing}** were already locked. "
                f"Auto unlock: {_expiry_text(expires)}."
            ),
            case=case,
        )
        confirm = f"**Server locked.** {locked} channels locked · {_expiry_text(expires)} · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed, log_channel="security")

    # ---------------------------------------------------------------- unlockall
    @commands.hybrid_command(
        name="unlockall",
        description="Lift the server lockdown and restore every locked channel from its snapshot.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(reason="Reason shown in logs.")
    async def unlockall(self, ctx: commands.Context, *, reason: str = "") -> None:
        """Restores all channel snapshots stored for this server."""
        bundle, actor = await self.check_access(ctx, "unlockall")
        guild = ctx.guild
        assert guild is not None
        clean = clean_reason(reason, default="Server lockdown lifted by moderator")
        await ctx.defer()
        restored = await self.bot.lockdown.unlock_guild(guild, reason=clean[:400])
        if restored == 0:
            raise NotFoundError("No channels are currently locked in this server.")
        case = await self.bot.moderation_repo.create_case(
            guild.id, "unlockall", None, actor.id, reason=clean,
            metadata={"source": "command", "restored": restored},
        )
        embed = build_moderation_embed(
            title="Server Unlocked",
            color=bundle.settings.theme_color, actor=actor, target=f"**{guild.name}**\n`{guild.id}`",
            action="Unlock all channels (overwrites restored from snapshots)",
            reason=clean,
            outcome=f"Restored **{restored}** channel(s) from their saved snapshots.",
            case=case,
        )
        confirm = f"**Server unlocked.** {restored} channels restored · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed, log_channel="security")


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(LockCommands(bot))
