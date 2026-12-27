"""Welcome DM sent to the server owner whenever Vigil joins a guild."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from vigil.constants import BRAND_COLOR
from vigil.core.embeds import EmbedFactory

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.welcome")


class WelcomeService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    def build_embed(
        self, *, guild_name: str, prefix: str, created: bool, restored: bool
    ) -> discord.Embed:
        name = self.bot.brand_name
        status = "Your settings were restored." if restored else "Protection is ready to configure."
        return EmbedFactory.base(
            f"{name} · {guild_name}",
            f"{status} Open `{prefix}help` for commands or `{prefix}config view` for your settings.\n\n"
            "Move the bot's role above the roles it needs to moderate. "
            f"If the bot leaves, server data is kept for {self.bot.settings.config_retention_days} days.",
            color=BRAND_COLOR,
        )

    async def send_join_welcome(
        self, guild: discord.Guild, *, created: bool, restored: bool, prefix: str
    ) -> bool:
        embed = self.build_embed(guild_name=guild.name, prefix=prefix, created=created, restored=restored)
        sent = await self.bot.notifications.dm_owner(guild, embed)
        if not sent:
            log.info("Welcome DM could not be delivered for guild %s", guild.id)
        return sent
