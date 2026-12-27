"""Message pipeline: prefix commands first, AutoMod for everything else."""

from __future__ import annotations

import logging
from collections import OrderedDict
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.events.messages")


class MessageEvents(commands.Cog):
    """Routes incoming messages.

    Recognized commands go to the command handler. Other messages in active
    servers go through AutoMod.
    """

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._recent_commands: OrderedDict[int, None] = OrderedDict()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or not self.bot.is_active_guild(message.guild.id):
            return
        if message.author.bot or message.author.system or message.webhook_id is not None:
            return
        try:
            ctx = await self.bot.get_context(message)
        except Exception:
            log.exception("Failed to build context for message %s", message.id)
            return
        if ctx.valid:
            # Claim the message before invoking, even if two handlers overlap.
            if message.id in self._recent_commands:
                return
            self._recent_commands[message.id] = None
            if len(self._recent_commands) > 8192:
                self._recent_commands.popitem(last=False)
            try:
                await self.bot.invoke(ctx)
            except Exception:
                log.exception("Command processing failed for message %s in guild %s", message.id, message.guild.id if message.guild else "DM")
            return
        try:
            await self.bot.automod.handle_message(message)
        except Exception:
            log.exception("AutoMod failed for message %s in guild %s", message.id, message.guild.id)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(MessageEvents(bot))
