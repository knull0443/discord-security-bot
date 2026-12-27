"""Channel lockdown with persistent snapshots and automatic expiry."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING

import discord

from vigil.core.errors import LockdownError
from vigil.database.repositories.lockdown import LockdownState

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.lockdown")

LOCKABLE_TYPES = (
    discord.TextChannel,
    discord.VoiceChannel,
    discord.StageChannel,
)


class LockService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    @staticmethod
    def is_lockable(channel: object) -> bool:
        return isinstance(channel, LOCKABLE_TYPES)

    @staticmethod
    def _serialize_overwrite(channel: discord.abc.GuildChannel, target: discord.Role) -> str | None:
        overwrite = channel.overwrites_for(target)
        if overwrite.is_empty():
            return None
        allow, deny = overwrite.pair()
        return json.dumps({"allow": allow.value, "deny": deny.value}, separators=(",", ":"))

    async def lock_channel(
        self, guild: discord.Guild, channel: discord.abc.GuildChannel, *,
        locked_by: int, reason: str, duration_seconds: int = 0,
    ) -> bool:
        """Lock a channel. Returns False when it was already locked."""
        if not self.is_lockable(channel):
            raise LockdownError(f"{getattr(channel, 'mention', 'That channel')} cannot be locked.")
        existing = await self.bot.lockdown_repo.get(guild.id, channel.id)
        now = int(time.time())
        if existing is not None:
            # Already locked: only extend/clear expiry without overwriting the snapshot.
            if duration_seconds and duration_seconds > 0:
                existing = LockdownState(
                    guild_id=existing.guild_id, channel_id=existing.channel_id,
                    previous_overwrite_json=existing.previous_overwrite_json,
                    locked_by=locked_by, reason=reason, locked_at=existing.locked_at,
                    expires_at=now + duration_seconds,
                )
                await self.bot.lockdown_repo.upsert(existing)
            return False

        default_role = guild.default_role
        snapshot = self._serialize_overwrite(channel, default_role)
        overwrite = channel.overwrites_for(default_role)
        overwrite.send_messages = False
        try:
            await channel.set_permissions(
                default_role, overwrite=overwrite,
                reason=f"Lockdown by {self.bot.brand_name}: {reason}"[:512],
            )
        except discord.Forbidden as exc:
            raise LockdownError(f"I lack permission to edit overwrites in {channel.mention}.") from exc
        except discord.HTTPException as exc:
            raise LockdownError(f"Discord rejected the lockdown for {channel.mention}. Try again.") from exc

        state = LockdownState(
            guild_id=guild.id, channel_id=channel.id, previous_overwrite_json=snapshot,
            locked_by=locked_by, reason=reason, locked_at=now,
            expires_at=now + duration_seconds if duration_seconds > 0 else None,
        )
        # The snapshot table has a foreign key on guilds; make sure the row
        # exists even if the caller did not load the guild configuration first.
        await self.bot.guild_repo.ensure(guild.id)
        await self.bot.lockdown_repo.upsert(state)
        return True

    async def unlock_channel(
        self, guild: discord.Guild, channel: discord.abc.GuildChannel, *, reason: str = "Unlocked"
    ) -> bool:
        """Restore the snapshot for a locked channel. Returns False if it was not locked."""
        state = await self.bot.lockdown_repo.get(guild.id, channel.id)
        if state is None:
            return False
        default_role = guild.default_role
        overwrite = None
        if state.previous_overwrite_json:
            try:
                data = json.loads(state.previous_overwrite_json)
                overwrite = discord.PermissionOverwrite.from_pair(
                    discord.Permissions(int(data.get("allow", 0))),
                    discord.Permissions(int(data.get("deny", 0))),
                )
            except (ValueError, TypeError):
                overwrite = None
        try:
            await channel.set_permissions(
                default_role, overwrite=overwrite,
                reason=f"Lockdown lifted by {self.bot.brand_name}: {reason}"[:512],
            )
        except discord.Forbidden as exc:
            raise LockdownError(f"I lack permission to restore overwrites in {channel.mention}.") from exc
        except discord.HTTPException as exc:
            raise LockdownError(f"Discord rejected unlocking {channel.mention}. Try again.") from exc
        await self.bot.lockdown_repo.delete(guild.id, channel.id)
        return True

    async def lock_guild(
        self, guild: discord.Guild, *, locked_by: int, reason: str, duration_seconds: int = 0,
        skip_channel_id: int | None = None,
    ) -> tuple[int, int]:
        """Lock every lockable channel. Returns (newly_locked, already_locked)."""
        locked = 0
        existing = 0
        for channel in guild.channels:
            if not self.is_lockable(channel) or channel.id == skip_channel_id:
                continue
            try:
                if await self.lock_channel(
                    guild, channel, locked_by=locked_by, reason=reason, duration_seconds=duration_seconds
                ):
                    locked += 1
                else:
                    existing += 1
            except LockdownError as exc:
                log.warning("Guild %s lockdown skipped %s: %s", guild.id, channel.id, exc)
        return locked, existing

    async def unlock_guild(self, guild: discord.Guild, *, reason: str = "Server unlocked") -> int:
        """Restore every locked channel in the guild. Returns restored count."""
        restored = 0
        for state in await self.bot.lockdown_repo.list_guild(guild.id):
            channel = guild.get_channel(state.channel_id)
            if channel is None or not self.is_lockable(channel):
                await self.bot.lockdown_repo.delete(guild.id, state.channel_id)
                continue
            try:
                if await self.unlock_channel(guild, channel, reason=reason):
                    restored += 1
            except LockdownError as exc:
                log.warning("Guild %s unlock failed for %s: %s", guild.id, channel.id, exc)
        return restored

    async def expire_due(self, now: int | None = None) -> list[LockdownState]:
        """Restore channels whose timed lockdown has expired."""
        ts = int(now if now is not None else time.time())
        expired: list[LockdownState] = []
        for state in await self.bot.lockdown_repo.list_all():
            if state.expires_at is None or state.expires_at > ts:
                continue
            guild = self.bot.get_guild(state.guild_id)
            if guild is None or not self.bot.is_active_guild(guild.id):
                continue
            channel = guild.get_channel(state.channel_id)
            if channel is None or not self.is_lockable(channel):
                await self.bot.lockdown_repo.delete(state.guild_id, state.channel_id)
                expired.append(state)
                continue
            try:
                await self.unlock_channel(guild, channel, reason="Temporary lockdown expired")
                expired.append(state)
            except LockdownError as exc:
                log.warning("Expired lockdown restore failed in guild %s: %s", state.guild_id, exc)
        return expired
