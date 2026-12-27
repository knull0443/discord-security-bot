"""Mute subsystem: a persistent, auto-expiring role that blocks communication."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

import discord

from vigil.core.errors import MuteError
from vigil.core.models import MuteRecord

if TYPE_CHECKING:
    from vigil.bot import VigilBot
    from vigil.services.config_service import GuildBundle

log = logging.getLogger("vigil.mute")

MUTE_ROLE_NAME = "Muted"
MUTE_ROLE_COLOR = 0xD4B106

# Denies applied to every channel for the mute role. Permission bits that do
# not apply to a given channel type are simply ignored by Discord.
MUTE_DENIES: tuple[str, ...] = (
    "send_messages",
    "send_messages_in_threads",
    "create_public_threads",
    "create_private_threads",
    "add_reactions",
    "speak",
    "stream",
)


def _already_denied(overwrite: discord.PermissionOverwrite) -> bool:
    return all(getattr(overwrite, name) is False for name in MUTE_DENIES)


def _deny(overwrite: discord.PermissionOverwrite) -> discord.PermissionOverwrite:
    for name in MUTE_DENIES:
        setattr(overwrite, name, False)
    return overwrite


class MuteService:
    """Creates and maintains the Muted role and its channel overwrites."""

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[guild_id] = lock
        return lock

    async def ensure_ready(self, guild: discord.Guild) -> discord.Role:
        """Return the configured mute role, creating and applying it if needed."""
        lock = self._lock(guild.id)
        async with lock:
            bundle = await self.bot.config.get(guild.id)
            return await self._ensure_setup(guild, bundle)

    async def _ensure_setup(self, guild: discord.Guild, bundle: GuildBundle) -> discord.Role:
        me = guild.me
        if me is None:
            raise MuteError("The bot member is not available in this server.")
        if not me.guild_permissions.manage_roles:
            raise MuteError("I need the **Manage Roles** permission to manage the mute role.")
        settings = bundle.settings

        role = guild.get_role(settings.mute_role_id) if settings.mute_role_id else None
        role_is_new = False
        if role is None:
            role = discord.utils.get(guild.roles, name=MUTE_ROLE_NAME)
        if role is None:
            try:
                role = await guild.create_role(
                    name=MUTE_ROLE_NAME, permissions=discord.Permissions.none(),
                    colour=discord.Colour(MUTE_ROLE_COLOR), mentionable=False,
                    reason=f"{self.bot.brand_name}: mute role setup",
                )
                role_is_new = True
            except discord.Forbidden as exc:
                raise MuteError("I lack permission to create the mute role.") from exc
            except discord.HTTPException as exc:
                raise MuteError("Discord rejected the mute role creation. Try again shortly.") from exc

        # Keep the mute role below the bot's top role so it can be assigned/removed.
        if role.position >= me.top_role.position and me.top_role.position > 1:
            try:
                await guild.edit_role_positions(
                    positions={role: me.top_role.position - 1},
                    reason=f"{self.bot.brand_name}: position mute role below bot",
                )
                role = guild.get_role(role.id) or role
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not reposition mute role in guild %s", guild.id)

        role_changed = settings.mute_role_id != role.id
        if role_changed:
            await self.bot.config.update_settings(guild.id, mute_role_id=role.id)
        if role_is_new or role_changed:
            await self._apply_denies(guild, role)
        return role

    async def apply_selected_role(self, guild: discord.Guild, mute_role: discord.Role) -> None:
        """Apply mute overwrites immediately after the owner selects a mute role."""
        async with self._lock(guild.id):
            await self._apply_denies(guild, mute_role)

    async def _apply_denies(self, guild: discord.Guild, mute_role: discord.Role) -> None:
        sem = asyncio.Semaphore(5)

        async def deny(channel: discord.abc.GuildChannel) -> None:
            async with sem:
                await self._deny_channel(
                    channel, mute_role, f"{self.bot.brand_name}: block muted members from communicating"
                )

        targets = [c for c in guild.channels if not isinstance(c, discord.CategoryChannel)]
        if targets:
            await asyncio.gather(*(deny(c) for c in targets), return_exceptions=True)

    async def _deny_channel(
        self, channel: discord.abc.GuildChannel, mute_role: discord.Role, reason: str
    ) -> bool:
        try:
            overwrite = channel.overwrites_for(mute_role)
            if _already_denied(overwrite):
                return False
            _deny(overwrite)
            await channel.set_permissions(mute_role, overwrite=overwrite, reason=reason)
            return True
        except (discord.Forbidden, discord.HTTPException):
            log.warning(
                "Could not apply the mute role overwrite to channel %s in guild %s",
                channel.id, getattr(channel.guild, "id", "?"),
            )
            return False

    async def mute(
        self, guild: discord.Guild, member: discord.Member, *,
        duration_seconds: int = 0, moderator_id: int, reason: str | None = None,
    ) -> MuteRecord:
        me = guild.me
        if me is None:
            raise MuteError("The bot member is not available in this server.")
        if member.top_role.position >= me.top_role.position:
            raise MuteError(
                "Target is above or equal to the bot's highest role. Move the bot's role to the top in "
                "**Server Settings → Roles** and try again."
            )
        role = await self.ensure_ready(guild)
        if role.position >= me.top_role.position:
            raise MuteError(
                "The mute role must be below the bot's highest role to assign it. "
                "Move the bot's role to the top in **Server Settings → Roles** (above the mute role) and try again."
            )
        existing = await self.bot.mute_repo.get(guild.id, member.id)
        try:
            if role not in member.roles:
                await member.add_roles(
                    role, reason=f"Mute by {self.bot.brand_name}: {reason or 'No reason provided'}"
                )
            # A native Discord timeout left from before the role system would
            # keep the target restricted after unmute; the Muted role replaces it.
            if member.timed_out_until is not None and me.guild_permissions.moderate_members:
                await member.timeout(None, reason=f"{self.bot.brand_name} mute: replaced by the Muted role")
        except discord.Forbidden as exc:
            raise MuteError("I lack permission to assign the mute role.") from exc
        except discord.HTTPException as exc:
            raise MuteError("Discord rejected the mute role update. Try again shortly.") from exc

        now = int(time.time())
        # Re-muting keeps the original timestamp so the audit trail stays intact.
        record = MuteRecord(
            guild_id=guild.id,
            user_id=member.id,
            muted_by=moderator_id,
            reason=reason,
            muted_at=existing.muted_at if existing is not None else now,
            expires_at=now + int(duration_seconds) if duration_seconds and duration_seconds > 0 else None,
        )
        await self.bot.mute_repo.upsert(record)
        return record

    async def unmute(
        self, guild: discord.Guild, user_id: int, *, reason: str | None = None,
        member: discord.Member | None = None, clear_timeout: bool = True,
    ) -> tuple[bool, str]:
        """Remove the mute role and any lingering native timeout.

        Returns ``(had_mute, message)``. Works for members muted by the bot and
        for holders of the mute role that have no stored record.
        """
        record = await self.bot.mute_repo.get(guild.id, user_id)
        member = member or guild.get_member(user_id)
        if member is None:
            if record is None:
                return False, "That member is not muted."
            await self.bot.mute_repo.delete(guild.id, user_id)
            return True, "Member is no longer in the server; mute record removed."

        me = guild.me
        if me is None:
            raise MuteError("The bot member is not available in this server.")
        bundle = await self.bot.config.get(guild.id)
        mute_role = guild.get_role(bundle.settings.mute_role_id) if bundle.settings.mute_role_id else None
        has_role = mute_role is not None and mute_role in member.roles
        has_timeout = member.timed_out_until is not None
        if record is None and not has_role and not has_timeout:
            return False, "That member is not muted."

        if has_role and mute_role is not None:
            try:
                await member.remove_roles(
                    mute_role, reason=f"Unmute by {self.bot.brand_name}: {reason or 'No reason provided'}"
                )
            except discord.Forbidden as exc:
                raise MuteError("I lack permission to remove the mute role.") from exc
            except discord.HTTPException as exc:
                raise MuteError("Discord rejected the unmute update. Try again shortly.") from exc

        timeout_cleared = False
        if clear_timeout and has_timeout and me.guild_permissions.moderate_members:
            try:
                await member.timeout(None, reason=f"{self.bot.brand_name} unmute: clear lingering timeout")
                timeout_cleared = True
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not clear timeout for %s in guild %s", member.id, guild.id)

        if record is not None:
            await self.bot.mute_repo.delete(guild.id, user_id)
        if has_role and timeout_cleared:
            return True, "Member unmuted."
        if has_role:
            return True, "The Muted role was removed."
        return True, "The lingering Discord timeout was cleared."

    async def reapply_on_rejoin(self, guild: discord.Guild, member: discord.Member) -> bool:
        """Re-apply an active mute after a rejoin (or keep it across unjail).

        Without an active record the Muted role is stripped, so an expired mute
        is never left behind after an unjail and never restored on rejoin.
        """
        record = await self.bot.mute_repo.get(guild.id, member.id)
        now = int(time.time())
        if record is None or (record.expires_at is not None and record.expires_at <= now):
            if record is not None:
                await self.bot.mute_repo.delete(guild.id, member.id)
            await self._strip_role(guild, member)
            return False
        try:
            role = await self.ensure_ready(guild)
            me = guild.me
            if me is None or role.position >= me.top_role.position:
                log.warning(
                    "Mute role sits above the bot's highest role in guild %s; cannot reapply", guild.id
                )
                return False
            if role not in member.roles:
                await member.add_roles(role, reason=f"{self.bot.brand_name}: mute persists across rejoin")
            return True
        except (MuteError, discord.Forbidden, discord.HTTPException) as exc:
            log.warning("Could not reapply mute for %s in guild %s: %s", member.id, guild.id, exc)
            return False

    async def _strip_role(self, guild: discord.Guild, member: discord.Member) -> None:
        """Remove the configured mute role from a member if they still hold it."""
        bundle = await self.bot.config.get(guild.id)
        role_id = bundle.settings.mute_role_id
        role = guild.get_role(role_id) if role_id else discord.utils.get(guild.roles, name=MUTE_ROLE_NAME)
        if role is None or role not in member.roles:
            return
        try:
            await member.remove_roles(role, reason=f"{self.bot.brand_name}: mute is no longer active")
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.warning("Could not remove the stale mute role from %s in guild %s: %s", member.id, guild.id, exc)

    async def handle_new_channel(self, guild: discord.Guild, channel: discord.abc.GuildChannel) -> None:
        if isinstance(channel, discord.CategoryChannel):
            return
        # Serialize with mute setup so a channel created while the role is being
        # provisioned is still covered once the configuration write lands.
        async with self._lock(guild.id):
            bundle = await self.bot.config.get(guild.id)
            role_id = bundle.settings.mute_role_id
            if not role_id:
                return
            role = guild.get_role(role_id)
            if role is None:
                return
            await self._deny_channel(
                channel, role, f"{self.bot.brand_name}: block muted members from communicating"
            )
