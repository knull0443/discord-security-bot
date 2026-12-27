"""Log channel and owner-DM delivery."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.notifications")


class NotificationService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._warned: set[tuple[int, int]] = set()

    async def _send_channel(self, guild: discord.Guild, channel_id: int | None, embed: discord.Embed) -> bool:
        if not channel_id:
            return False
        channel = guild.get_channel(channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return False
        if not isinstance(channel, (discord.TextChannel, discord.Thread, discord.VoiceChannel)):
            return False
        me = guild.me
        if me is not None:
            perms = channel.permissions_for(me)
            if not (perms.send_messages and perms.embed_links):
                key = (guild.id, channel.id)
                if key not in self._warned:
                    self._warned.add(key)
                    log.warning(
                        "Missing Send Messages / Embed Links in channel %s of guild %s",
                        channel.id, guild.id,
                    )
                return False
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return True
        except discord.HTTPException as exc:
            log.warning("Failed to send log to channel %s: %s", channel_id, exc)
            return False

    async def bundle(self, guild_id: int) -> GuildBundle:
        return await self.bot.config.get(guild_id)

    async def send_security(self, guild: discord.Guild, embed: discord.Embed) -> bool:
        return await self._post_log(guild, embed, "security") is not None

    async def send_moderation(self, guild: discord.Guild, embed: discord.Embed) -> bool:
        return await self._post_log(guild, embed, "moderation") is not None

    async def dm_owner(self, guild: discord.Guild, embed: discord.Embed) -> bool:
        try:
            owner = guild.owner or await guild.fetch_member(guild.owner_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Could not resolve owner of guild %s", guild.id)
            return False
        if owner is None:
            return False
        try:
            await owner.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            return True
        except (discord.Forbidden, discord.HTTPException):
            log.info("Owner DMs are closed in guild %s", guild.id)
            return False

    async def notify_owner(self, guild: discord.Guild, embed: discord.Embed, *, mandatory: bool = False) -> bool:
        if not mandatory:
            bundle = await self.bundle(guild.id)
            if not bundle.settings.dm_owner_on_actions:
                return False
        return await self.dm_owner(guild, embed)

    async def send_alert(
        self, guild: discord.Guild, embed: discord.Embed, *, log_channel: str = "security",
        mandatory_dm: bool = False,
    ) -> tuple[bool, bool]:
        """Send to log channel + owner DM. Returns (logged, dmed)."""
        channel_id = await self._post_log(guild, embed, log_channel)
        dmed = await self.notify_owner(guild, embed, mandatory=mandatory_dm)
        return channel_id is not None, dmed

    async def send_command_log(
        self, guild: discord.Guild, embed: discord.Embed, log_channel: str, *, owner_dm: bool = True,
    ) -> int | None:
        """Return the channel ID if the command log was delivered."""
        channel_id = await self._post_log(guild, embed, log_channel)
        if owner_dm:
            await self.notify_owner(guild, embed)
        return channel_id

    async def _post_log(self, guild: discord.Guild, embed: discord.Embed, log_channel: str) -> int | None:
        settings = (await self.bundle(guild.id)).settings
        if log_channel == "moderation":
            channel_id = settings.effective_mod_log_id()
        else:
            channel_id = settings.log_channel_id or settings.mod_log_channel_id
        logged = await self._send_channel(guild, channel_id, embed)
        return channel_id if logged else None
