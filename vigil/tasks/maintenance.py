"""Periodic maintenance: expiries, retention purge and in-memory cleanup."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from vigil.core.embeds import EmbedFactory
from vigil.core.errors import JailError, MuteError

if TYPE_CHECKING:
    from vigil.bot import VigilBot
    from vigil.database.repositories.lockdown import LockdownState
    from vigil.core.models import JailRecord, MuteRecord

log = logging.getLogger("vigil.tasks.maintenance")

MAINTENANCE_INTERVAL_SECONDS = 30.0


def _relative(value: int | None) -> str:
    if value is None:
        return "Never"
    moment = datetime.fromtimestamp(int(value), tz=timezone.utc)
    return f"{discord.utils.format_dt(moment, 'f')} ({discord.utils.format_dt(moment, 'R')})"


class Maintenance(commands.Cog):
    """Releases expired jails, mutes and lockdowns and purges expired guild data."""

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._task: asyncio.Task[None] | None = None

    async def cog_load(self) -> None:
        self._task = asyncio.create_task(self._run(), name="vigil-maintenance")

    async def cog_unload(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _run(self) -> None:
        try:
            await self.bot.wait_until_ready()
        except RuntimeError:
            # The bot was closed before it ever logged in; nothing to maintain.
            return
        while not self.bot.is_closed():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Maintenance cycle failed")
            await asyncio.sleep(MAINTENANCE_INTERVAL_SECONDS)

    async def run_once(self, now: int | None = None) -> None:
        ts = int(now if now is not None else time.time())
        await self.expire_jails(ts)
        await self.expire_mutes(ts)
        await self.expire_lockdowns(ts)
        await self.purge_expired_guilds(ts)
        self.cleanup_memory()

    # ------------------------------------------------------------------- jails
    async def expire_jails(self, now: int) -> int:
        released = 0
        for record in await self.bot.jail_repo.list_all():
            if record.expires_at is None or record.expires_at > now:
                continue
            guild = self.bot.get_guild(record.guild_id)
            if guild is None or not self.bot.is_active_guild(guild.id):
                continue
            member = guild.get_member(record.user_id)
            if member is None:
                # Keep the record: if the member rejoins before the sentence
                # expires, reapply_on_rejoin handles it and expired records are
                # cleared there. The row is also removed by retention purge.
                continue
            await self._release_expired_jail(guild, record, member)
            released += 1
        return released

    async def _release_expired_jail(
        self, guild: discord.Guild, record: "JailRecord", member: discord.Member
    ) -> None:
        try:
            had_record, message, restored = await self.bot.jail.unjail(
                guild,
                record.user_id,
                reason="Jail sentence expired",
                member=member,
                restore_roles=True,
                clear_timeout=True,
            )
        except JailError as exc:
            log.warning(
                "Could not release expired jail for %s in guild %s: %s",
                record.user_id, guild.id, exc.message,
            )
            return
        except Exception:
            log.exception(
                "Unexpected error releasing expired jail for %s in guild %s",
                record.user_id, guild.id,
            )
            return
        if not had_record:
            return
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.log("⛓️ Jail • Sentence Expired", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{self.bot.brand_name} (automated release)\n`{self.bot.user.id if self.bot.user else 0}`")
        EmbedFactory.add_field(embed, "Target", f"{member.mention}\n`{member.id}`")
        EmbedFactory.add_field(embed, "Action", "Timed jail expired")
        EmbedFactory.add_field(embed, "Jailed", _relative(record.jailed_at))
        EmbedFactory.add_field(embed, "Expired", _relative(record.expires_at))
        EmbedFactory.add_field(embed, "Outcome", f"{message} Restored **{restored}** role(s).")
        EmbedFactory.add_field(embed, "Reason", record.reason or "No reason recorded", inline=False)
        await self.bot.notifications.send_security(guild, embed)

    # ------------------------------------------------------------------- mutes
    async def expire_mutes(self, now: int) -> int:
        released = 0
        for record in await self.bot.mute_repo.list_all():
            if record.expires_at is None or record.expires_at > now:
                continue
            guild = self.bot.get_guild(record.guild_id)
            if guild is None or not self.bot.is_active_guild(guild.id):
                continue
            member = guild.get_member(record.user_id)
            if member is None:
                # Keep the record so a later rejoin drops it as expired instead
                # of re-applying a stale mute.
                continue
            await self._release_expired_mute(guild, record, member)
            released += 1
        return released

    async def _release_expired_mute(
        self, guild: discord.Guild, record: "MuteRecord", member: discord.Member
    ) -> None:
        try:
            had_mute, message = await self.bot.mute.unmute(
                guild, record.user_id, reason="Mute expired", member=member
            )
        except MuteError as exc:
            log.warning(
                "Could not release expired mute for %s in guild %s: %s",
                record.user_id, guild.id, exc.message,
            )
            return
        except Exception:
            log.exception(
                "Unexpected error releasing expired mute for %s in guild %s",
                record.user_id, guild.id,
            )
            return
        if not had_mute:
            return
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.log("🔇 Mute • Mute Expired", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{self.bot.brand_name} (automated release)\n`{self.bot.user.id if self.bot.user else 0}`")
        EmbedFactory.add_field(embed, "Target", f"{member.mention}\n`{member.id}`")
        EmbedFactory.add_field(embed, "Action", "Temporary mute expired")
        EmbedFactory.add_field(embed, "Muted", _relative(record.muted_at))
        EmbedFactory.add_field(embed, "Expired", _relative(record.expires_at))
        EmbedFactory.add_field(embed, "Outcome", f"{message} The Muted role was removed.")
        EmbedFactory.add_field(embed, "Reason", record.reason or "No reason recorded", inline=False)
        await self.bot.notifications.send_security(guild, embed)

    # --------------------------------------------------------------- lockdowns
    async def expire_lockdowns(self, now: int) -> int:
        expired = await self.bot.lockdown.expire_due(now)
        for state in expired:
            await self._log_expired_lockdown(state)
        return len(expired)

    async def _log_expired_lockdown(self, state: "LockdownState") -> None:
        guild = self.bot.get_guild(state.guild_id)
        if guild is None or not self.bot.is_active_guild(guild.id):
            return
        bundle = await self.bot.config.get(guild.id)
        channel = guild.get_channel(state.channel_id)
        channel_text = channel.mention if hasattr(channel, "mention") else f"`{state.channel_id}`"
        embed = EmbedFactory.log("🔓 Lockdown • Temporary Lockdown Expired", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{self.bot.brand_name} (automated unlock)\n`{self.bot.user.id if self.bot.user else 0}`")
        EmbedFactory.add_field(embed, "Channel", channel_text)
        EmbedFactory.add_field(embed, "Locked By", f"<@{state.locked_by}>\n`{state.locked_by}`")
        EmbedFactory.add_field(embed, "Locked At", _relative(state.locked_at))
        EmbedFactory.add_field(embed, "Expired", _relative(state.expires_at))
        EmbedFactory.add_field(
            embed,
            "Outcome",
            "Channel overwrites restored from the saved snapshot."
            if channel is not None
            else "The channel no longer exists; the stale snapshot was removed.",
            inline=False,
        )
        if state.reason:
            EmbedFactory.add_field(embed, "Reason", state.reason, inline=False)
        await self.bot.notifications.send_security(guild, embed)

    # ---------------------------------------------------------------- retention
    async def purge_expired_guilds(self, now: int) -> int:
        cutoff = now - self.bot.config.retention_seconds
        purged = 0
        for guild_id in await self.bot.guild_repo.list_removed_before(cutoff):
            if self.bot.get_guild(guild_id) is not None:
                continue
            await self.bot.config.purge(guild_id)
            purged += 1
            log.info("Purged expired configuration for guild %s", guild_id)
        return purged

    # ------------------------------------------------------------------ memory
    def cleanup_memory(self) -> None:
        self.bot.action_meter.purge()
        self.bot.filter_meter.purge()
        self.bot.antiraid.purge_expired()
        self.bot.automod.purge_expired()


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(Maintenance(bot))
