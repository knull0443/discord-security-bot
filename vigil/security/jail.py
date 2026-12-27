"""Jail subsystem: strip roles, isolate member, restore roles on release."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

import discord

from vigil.core.errors import JailError
from vigil.core.models import JailRecord
from vigil.security.mute import MUTE_ROLE_NAME

if TYPE_CHECKING:
    from vigil.bot import VigilBot
    from vigil.services.config_service import GuildBundle

log = logging.getLogger("vigil.jail")

JAIL_ROLE_NAME = "Jail"


def _is_mute_role(role: discord.Role, mute_role_id: int | None) -> bool:
    """True when ``role`` is (or will be adopted as) the bot-managed mute role."""
    if mute_role_id is not None:
        return role.id == mute_role_id
    return role.name == MUTE_ROLE_NAME


class JailService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[guild_id] = lock
        return lock

    async def ensure_ready(self, guild: discord.Guild) -> tuple[discord.Role, discord.TextChannel | None]:
        lock = self._lock(guild.id)
        async with lock:
            bundle = await self.bot.config.get(guild.id)
            return await self._ensure_setup(guild, bundle)

    async def _ensure_setup(
        self, guild: discord.Guild, bundle: GuildBundle
    ) -> tuple[discord.Role, discord.TextChannel | None]:
        me = guild.me
        if me is None:
            raise JailError("The bot member is not available in this server.")
        if not me.guild_permissions.manage_roles:
            raise JailError("I need the **Manage Roles** permission to manage the jail system.")
        settings = bundle.settings

        # The jail channel is optional and owner-selected; it is never created
        # automatically. Without one, jail still strips roles and hides channels.
        channel = guild.get_channel(settings.jail_channel_id) if settings.jail_channel_id else None
        jail_channel = channel if isinstance(channel, discord.TextChannel) else None

        role = guild.get_role(settings.jail_role_id) if settings.jail_role_id else None
        role_is_new = False
        if role is None:
            role = discord.utils.get(guild.roles, name=JAIL_ROLE_NAME)
        if role is None:
            try:
                role = await guild.create_role(
                    name=JAIL_ROLE_NAME, permissions=discord.Permissions.none(),
                    colour=discord.Colour(0xB8860B), mentionable=False,
                    reason=f"{self.bot.brand_name}: jail role setup",
                )
                role_is_new = True
            except discord.Forbidden as exc:
                raise JailError("I lack permission to create the jail role.") from exc
            except discord.HTTPException as exc:
                raise JailError("Discord rejected the jail role creation. Try again shortly.") from exc

        # Keep the jail role below the bot's top role so it can be assigned/removed.
        if role.position >= me.top_role.position and me.top_role.position > 1:
            try:
                await guild.edit_role_positions(
                    positions={role: me.top_role.position - 1},
                    reason=f"{self.bot.brand_name}: position jail role below bot",
                )
                # Discord returns fresh role objects; refresh so the new position is seen.
                role = guild.get_role(role.id) or role
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not reposition jail role in guild %s", guild.id)

        if settings.jail_role_id != role.id:
            await self.bot.config.update_settings(guild.id, jail_role_id=role.id)

        if role_is_new or settings.jail_role_id != role.id:
            await self._apply_denies(guild, role, jail_channel)
        # When a jail channel is selected, keep jail role access there and hide
        # it from @everyone. With no channel selected, jail still works normally.
        if jail_channel is not None:
            await self._apply_channel_access(guild, role, jail_channel)
        return role, jail_channel

    async def _apply_channel_access(
        self, guild: discord.Guild, jail_role: discord.Role, channel: discord.TextChannel
    ) -> None:
        """Grant the jail role access to its channel and hide it from @everyone."""
        try:
            everyone = channel.overwrites_for(guild.default_role)
            if everyone.view_channel is not False:
                everyone.view_channel = False
                await channel.set_permissions(
                    guild.default_role, overwrite=everyone,
                    reason=f"{self.bot.brand_name}: hide the jail channel from @everyone",
                )
            overwrite = channel.overwrites_for(jail_role)
            if not (
                overwrite.view_channel is True
                and overwrite.send_messages is True
                and overwrite.read_message_history is True
            ):
                overwrite.view_channel = True
                overwrite.send_messages = True
                overwrite.read_message_history = True
                await channel.set_permissions(
                    jail_role, overwrite=overwrite, reason=f"{self.bot.brand_name}: jail channel access"
                )
            me = guild.me
            if me is not None:
                bot_overwrite = channel.overwrites_for(me)
                if not (
                    bot_overwrite.view_channel is True
                    and bot_overwrite.send_messages is True
                    and bot_overwrite.read_message_history is True
                ):
                    bot_overwrite.view_channel = True
                    bot_overwrite.send_messages = True
                    bot_overwrite.read_message_history = True
                    await channel.set_permissions(
                        me, overwrite=bot_overwrite, reason=f"{self.bot.brand_name}: jail channel access for the bot"
                    )
        except (discord.Forbidden, discord.HTTPException):
            log.warning("Could not apply jail channel overwrites in guild %s", guild.id)

    async def apply_selected_role(self, guild: discord.Guild, role: discord.Role) -> None:
        """Apply jail visibility immediately after the owner selects a jail role."""
        async with self._lock(guild.id):
            bundle = await self.bot.config.get(guild.id)
            channel = (
                guild.get_channel(bundle.settings.jail_channel_id)
                if bundle.settings.jail_channel_id else None
            )
            jail_channel = channel if isinstance(channel, discord.TextChannel) else None
            await self._apply_denies(guild, role, jail_channel)
            if jail_channel is not None:
                await self._apply_channel_access(guild, role, jail_channel)

    async def apply_selected_channel(
        self, guild: discord.Guild, channel: discord.TextChannel | None
    ) -> bool:
        """Save the optional jail channel and update the jail role's visibility.

        Returns False when no jail role exists yet; the access rules are applied
        automatically the first time the jail role is created/adopted.
        """
        async with self._lock(guild.id):
            bundle = await self.bot.config.get(guild.id)
            await self.bot.config.update_settings(guild.id, jail_channel_id=channel.id if channel else None)
            role = guild.get_role(bundle.settings.jail_role_id) if bundle.settings.jail_role_id else None
            if role is None:
                role = discord.utils.get(guild.roles, name=JAIL_ROLE_NAME)
                if role is not None:
                    await self.bot.config.update_settings(guild.id, jail_role_id=role.id)
            if role is None:
                return False
            if channel is not None:
                await self._apply_channel_access(guild, role, channel)
            await self._apply_denies(guild, role, channel)
            return True

    async def _apply_denies(
        self, guild: discord.Guild, jail_role: discord.Role,
        jail_channel: discord.TextChannel | None = None,
    ) -> None:
        sem = asyncio.Semaphore(5)

        async def deny(channel: discord.abc.GuildChannel) -> None:
            if (jail_channel is not None and channel.id == jail_channel.id) or isinstance(channel, discord.CategoryChannel):
                return
            async with sem:
                try:
                    overwrite = channel.overwrites_for(jail_role)
                    if overwrite.view_channel is False:
                        return
                    overwrite.view_channel = False
                    await channel.set_permissions(
                        jail_role, overwrite=overwrite, reason=f"{self.bot.brand_name}: hide channels from jailed members"
                    )
                except (discord.Forbidden, discord.HTTPException):
                    log.warning("Could not hide channel %s from jail role in guild %s", channel.id, guild.id)

        targets = [c for c in guild.channels if not isinstance(c, discord.CategoryChannel)]
        if targets:
            await asyncio.gather(*(deny(c) for c in targets), return_exceptions=True)

    async def jail(
        self, guild: discord.Guild, member: discord.Member, *,
        duration_seconds: int = 0, moderator_id: int, reason: str | None = None,
    ) -> JailRecord:
        me = guild.me
        if me is None:
            raise JailError("The bot member is not available in this server.")
        if member.top_role.position >= me.top_role.position:
            raise JailError(
                "Target is above or equal to the bot's highest role. Move the bot's role to the top in "
                "**Server Settings → Roles** and try again."
            )
        role, _ = await self.ensure_ready(guild)
        if role.position >= me.top_role.position:
            raise JailError(
                "The jail role must be below the bot's highest role to assign it. "
                "Move the bot's role to the top in **Server Settings → Roles** (above the jail role) and try again."
            )
        existing = await self.bot.jail_repo.get(guild.id, member.id)
        bundle = await self.bot.config.get(guild.id)
        mute_role_id = bundle.settings.mute_role_id
        # The mute role is managed by the mute subsystem: it is never stripped
        # or saved for restoration, so an active mute survives jail and an
        # expired one is never brought back by unjail.
        removable = [
            r for r in member.roles
            if r.id != guild.id and r.id != role.id and not r.managed
            and not _is_mute_role(r, mute_role_id)
            and r.position < me.top_role.position
        ]
        try:
            if role not in member.roles:
                await member.add_roles(role, reason=f"Jail by {self.bot.brand_name}: {reason or 'No reason provided'}")
            if removable:
                await member.remove_roles(*removable, reason=f"Jail by {self.bot.brand_name}: {reason or 'No reason provided'}")
        except discord.Forbidden as exc:
            raise JailError("I lack permission to modify this member's roles for jail.") from exc
        except discord.HTTPException as exc:
            raise JailError("Discord rejected the jail role update. Try again shortly.") from exc

        now = int(time.time())
        # Re-jailing keeps previously captured roles so an earlier unjail still
        # restores everything the member had before the first jail.
        saved_roles: list[int] = list(existing.role_ids) if existing is not None else []
        for item in removable:
            if item.id not in saved_roles:
                saved_roles.append(item.id)
        record = JailRecord(
            guild_id=guild.id,
            user_id=member.id,
            role_ids=tuple(saved_roles),
            jailed_by=moderator_id,
            reason=reason,
            jailed_at=existing.jailed_at if existing is not None else now,
            expires_at=now + int(duration_seconds) if duration_seconds and duration_seconds > 0 else None,
        )
        await self.bot.jail_repo.upsert(record)
        return record

    async def unjail(
        self, guild: discord.Guild, user_id: int, *, reason: str | None = None,
        member: discord.Member | None = None, restore_roles: bool = True,
        clear_timeout: bool = True,
    ) -> tuple[bool, str, int]:
        """Release a jailed member. Returns (had_record, message, restored_roles)."""
        record = await self.bot.jail_repo.get(guild.id, user_id)
        if record is None:
            return False, "That member is not in the jail records.", 0
        member = member or guild.get_member(user_id)
        if member is None:
            await self.bot.jail_repo.delete(guild.id, user_id)
            return True, "Member is no longer in the server; jail record removed.", 0

        me = guild.me
        if me is None:
            raise JailError("The bot member is not available in this server.")
        bundle = await self.bot.config.get(guild.id)
        jail_role = guild.get_role(bundle.settings.jail_role_id) if bundle.settings.jail_role_id else None
        restored = 0
        try:
            if restore_roles:
                roles_to_add = []
                for role_id in record.role_ids:
                    candidate = guild.get_role(role_id)
                    if candidate is None or candidate.managed:
                        continue
                    if jail_role is not None and candidate.id == jail_role.id:
                        continue
                    if _is_mute_role(candidate, bundle.settings.mute_role_id):
                        continue
                    if candidate.position >= me.top_role.position:
                        continue
                    roles_to_add.append(candidate)
                if roles_to_add:
                    await member.add_roles(*roles_to_add, reason=f"Unjail by {self.bot.brand_name}: {reason or 'No reason provided'}")
                    restored = len(roles_to_add)
            if jail_role is not None and jail_role in member.roles:
                await member.remove_roles(jail_role, reason=f"Unjail by {self.bot.brand_name}: {reason or 'No reason provided'}")
        except discord.Forbidden as exc:
            raise JailError("I lack permission to restore this member's roles.") from exc
        except discord.HTTPException as exc:
            raise JailError("Discord rejected the unjail update. Try again shortly.") from exc

        # Restore an active mute role if it went missing while jailed; expired
        # mutes are dropped by the mute subsystem and never re-applied.
        try:
            await self.bot.mute.reapply_on_rejoin(guild, member)
        except Exception:
            log.exception("Could not sync the mute role after unjail for %s in guild %s", member.id, guild.id)

        if clear_timeout and member.timed_out_until is not None and me.guild_permissions.moderate_members:
            try:
                await member.timeout(None, reason=f"{self.bot.brand_name} unjail: clear timeout")
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Could not clear timeout for %s in guild %s", member.id, guild.id)

        await self.bot.jail_repo.delete(guild.id, user_id)
        return True, "Member released from jail.", restored

    async def reapply_on_rejoin(self, guild: discord.Guild, member: discord.Member) -> bool:
        record = await self.bot.jail_repo.get(guild.id, member.id)
        if record is None:
            return False
        now = int(time.time())
        if record.expires_at is not None and record.expires_at <= now:
            await self.bot.jail_repo.delete(guild.id, member.id)
            return False
        try:
            role, _ = await self.ensure_ready(guild)
            if role.position < guild.me.top_role.position and role not in member.roles:
                bundle = await self.bot.config.get(guild.id)
                mute_role_id = bundle.settings.mute_role_id
                removable = [
                    r for r in member.roles
                    if r.id != guild.id and r.id != role.id and not r.managed
                    and not _is_mute_role(r, mute_role_id)
                ]
                await member.add_roles(role, reason=f"{self.bot.brand_name}: jail persists across rejoin")
                if removable:
                    await member.remove_roles(*removable, reason=f"{self.bot.brand_name}: jail persists across rejoin")
            return True
        except (JailError, discord.Forbidden, discord.HTTPException) as exc:
            log.warning("Could not reapply jail for %s in guild %s: %s", member.id, guild.id, exc)
            return False

    async def handle_new_channel(self, guild: discord.Guild, channel: discord.abc.GuildChannel) -> None:
        if isinstance(channel, discord.CategoryChannel):
            return
        # Serialize with jail setup so a channel created by the setup itself is
        # recognized as the jail channel once the configuration write lands.
        async with self._lock(guild.id):
            bundle = await self.bot.config.get(guild.id)
            role_id = bundle.settings.jail_role_id
            channel_id = bundle.settings.jail_channel_id
            if not role_id or (channel_id and channel.id == channel_id):
                return
            role = guild.get_role(role_id)
            if role is None:
                return
            try:
                overwrite = channel.overwrites_for(role)
                if overwrite.view_channel is False:
                    return
                overwrite.view_channel = False
                await channel.set_permissions(
                    role, overwrite=overwrite,
                    reason=f"{self.bot.brand_name}: hide channel from jailed members",
                )
            except discord.Forbidden:
                log.warning("Missing Manage Roles to hide channel %s from jailed members", channel.id)
            except discord.HTTPException:
                pass
