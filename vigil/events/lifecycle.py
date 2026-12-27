"""Guild lifecycle events: join, removal and welcome DM delivery."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

if TYPE_CHECKING:
    from vigil.bot import VigilBot

class LifecycleEvents(commands.Cog):
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self.bot.reconcile_guilds()

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild) -> None:
        self.bot.antiraid.forget(guild.id)
        await self.bot.reconcile_guilds()


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(LifecycleEvents(bot))
