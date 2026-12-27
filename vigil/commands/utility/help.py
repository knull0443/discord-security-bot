"""Access-aware help command backed by the static catalogue in ``help_data.py``."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.commands.utility.help_data import (
    CATEGORIES,
    COMMANDS,
    CommandHelp,
    resolve_command_help,
)
from vigil.core.defaults import COMMAND_KEYS
from vigil.core.embeds import EmbedFactory, chunk_lines
from vigil.core.errors import AccessDenied, NotFoundError
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot


class HelpCommands(VigilCog):
    """Lists only the commands the invoking member is allowed to use."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    # -------------------------------------------------------------------- access
    def _can_see(
        self, guild: discord.Guild, member: discord.Member, bundle: GuildBundle, entry: CommandHelp
    ) -> bool:
        if entry.key not in COMMAND_KEYS:  # pragma: no cover - catalogue guard
            return False
        return self.bot.policy.can_use_command(guild, member, bundle, entry.key).allowed

    # ------------------------------------------------------------------ builders
    def _overview_embed(
        self, guild: discord.Guild, member: discord.Member, bundle: GuildBundle
    ) -> discord.Embed:
        prefix = bundle.settings.prefix
        embed = EmbedFactory.base(
            "Commands",
            f"Use `/help command` or `{prefix}help command` for syntax and options.",
            color=bundle.settings.theme_color,
        )
        for category in CATEGORIES:
            visible = [
                entry for entry in COMMANDS
                if entry.category == category.id and self._can_see(guild, member, bundle, entry)
            ]
            if visible:
                names = "  ".join(f"`{entry.key}`" for entry in visible)
                EmbedFactory.add_field(embed, category.title, names, inline=False)
        return embed

    def _detail_embed(self, bundle: GuildBundle, entry: CommandHelp) -> discord.Embed:
        prefix = bundle.settings.prefix
        embed = EmbedFactory.base(
            entry.key,
            f"{entry.summary}\n\n`{prefix}{entry.usage}`",
            color=bundle.settings.theme_color,
        )
        if entry.aliases:
            aliases = ", ".join(f"`{prefix}{alias}`" for alias in entry.aliases)
            EmbedFactory.add_field(embed, "Aliases", aliases, inline=False)
        if entry.details:
            EmbedFactory.add_field(embed, "Notes", "\n".join(entry.details), inline=False)
        if entry.subcommands:
            lines = [f"`{prefix}{syntax}` · {summary}" for syntax, summary in entry.subcommands]
            chunks = chunk_lines(lines, 1000)
            for index, chunk in enumerate(chunks[:6]):
                name = "Subcommands" if len(chunks) == 1 else f"Subcommands ({index + 1}/{min(len(chunks), 6)})"
                EmbedFactory.add_field(embed, name, chunk, inline=False)
        if entry.examples:
            EmbedFactory.add_field(embed, "Example", f"`{prefix}{entry.examples[0]}`", inline=False)
        return embed

    # ------------------------------------------------------------------- command
    @commands.hybrid_command(
        name="help",
        description="Show the command list or detailed help for one command.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(command="Optional command name to get detailed help (for example ban or antinuke).")
    async def help(self, ctx: commands.Context, *, command: str | None = None) -> None:
        """Access-aware help: lists only commands the member may use."""
        bundle, member = await self.check_access(ctx, "help")
        guild = ctx.guild
        assert guild is not None
        if command is None:
            await self.respond(ctx, self._overview_embed(guild, member, bundle), ephemeral=True)
            return
        name = command.strip()
        for marker in (bundle.settings.prefix, "/"):
            if marker and name.startswith(marker):
                name = name[len(marker):].strip()
                break
        entry = resolve_command_help(name)
        if entry is None:
            raise NotFoundError(
                f"Unknown command `{command.strip()}`. Use `{bundle.settings.prefix}help` to see the commands "
                "available to you."
            )
        if not self._can_see(guild, member, bundle, entry):
            raise AccessDenied(
                f"You do not have access to `{entry.key}` in this server. Ask an administrator for a "
                "command grant if you need it."
            )
        await self.respond(ctx, self._detail_embed(bundle, entry), ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(HelpCommands(bot))
