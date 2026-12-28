"""Consistent error responses for prefix, hybrid and slash invocations."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.constants import BRAND_COLOR
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import VigilError

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.errors")


def unwrap_error(error: BaseException) -> BaseException:
    """Strip command-invocation wrappers to reach the original exception."""
    current: BaseException = error
    for _ in range(8):
        original = getattr(current, "original", None)
        if isinstance(original, BaseException) and original is not current:
            current = original
            continue
        # Hybrid slash commands wrap converter failures in a TransformerError
        # whose ``__cause__`` is the underlying ConversionError/VigilError.
        if isinstance(current, app_commands.TransformerError):
            cause = current.__cause__
            if isinstance(cause, BaseException) and cause is not current:
                current = cause
                continue
        break
    return current


def _friendly_message(error: BaseException) -> tuple[str, bool]:
    """Return ``(message, expected)`` for an unwrapped exception."""
    if isinstance(error, VigilError):
        return error.message, True
    if isinstance(error, commands.NoPrivateMessage):
        return "This command can only be used inside a server.", True
    if isinstance(error, commands.MissingRequiredArgument):
        return f"Missing a required argument: `{error.param.name}`. Use `help <command>` for usage.", True
    if isinstance(error, (commands.BadArgument, commands.BadUnionArgument, app_commands.TransformerError)):
        text = str(error) or "One of the provided arguments is invalid."
        return text, True
    if isinstance(error, commands.MissingPermissions):
        missing = ", ".join(f"**{perm.replace('_', ' ').title()}**" for perm in error.missing_permissions)
        return f"You are missing the required permission(s): {missing}.", True
    if isinstance(error, commands.BotMissingPermissions):
        missing = ", ".join(f"**{perm.replace('_', ' ').title()}**" for perm in error.missing_permissions)
        return f"I am missing the required permission(s): {missing}.", True
    if isinstance(error, commands.CommandOnCooldown):
        return f"That command is on cooldown. Try again in {error.retry_after:.1f}s.", True
    if isinstance(error, commands.MaxConcurrencyReached):
        return "That command is already running. Please wait for it to finish.", True
    if isinstance(error, commands.CheckFailure):
        return "You cannot use this command here.", True
    if isinstance(error, app_commands.CheckFailure):
        return "You cannot use this command here.", True
    if isinstance(error, app_commands.MissingPermissions):
        missing = ", ".join(f"**{perm.replace('_', ' ').title()}**" for perm in error.missing_permissions)
        return f"You are missing the required permission(s): {missing}.", True
    if isinstance(error, app_commands.BotMissingPermissions):
        missing = ", ".join(f"**{perm.replace('_', ' ').title()}**" for perm in error.missing_permissions)
        return f"I am missing the required permission(s): {missing}.", True
    if isinstance(error, discord.Forbidden):
        return (
            "Discord denied the action. I am probably missing a permission or my role is too low "
            "for the target.",
            True,
        )
    if isinstance(error, discord.NotFound):
        return "The requested Discord resource no longer exists.", True
    if isinstance(error, discord.HTTPException):
        return "Discord returned an error while processing the request. Please try again.", True
    if isinstance(error, asyncio.TimeoutError):
        return "Discord did not respond in time. Please try again.", True
    return "An unexpected error occurred. The incident was logged for review.", False


def _theme_for(bot: "VigilBot", guild_id: int | None) -> int:
    if guild_id is None:
        return BRAND_COLOR
    cached = bot.config.peek(guild_id)
    if cached is not None:
        return cached.settings.theme_color
    return BRAND_COLOR


def _log_unexpected(error: BaseException, where: str) -> None:
    log.error(
        "Unhandled command error in %s: %s: %s",
        where, type(error).__name__, error,
        exc_info=(type(error), error, error.__traceback__),
    )


async def handle_prefix_error(bot: "VigilBot", ctx: commands.Context, error: BaseException) -> None:
    original = unwrap_error(error)
    if isinstance(original, (commands.CommandNotFound, commands.DisabledCommand)):
        return
    command_name = ctx.command.qualified_name if ctx.command is not None else "unknown"
    theme = _theme_for(bot, ctx.guild.id if ctx.guild else None)
    message, expected = _friendly_message(original)
    if isinstance(original, commands.MissingRequiredArgument):
        prefix = bot.config.peek(ctx.guild.id).settings.prefix if ctx.guild and bot.config.peek(ctx.guild.id) else bot.settings.default_prefix
        message = (
            f"Missing a required argument: `{original.param.name}`. "
            f"Use `{prefix}help {command_name}` for usage."
        )
    elif isinstance(original, commands.BadArgument) and not str(original):
        prefix = bot.config.peek(ctx.guild.id).settings.prefix if ctx.guild and bot.config.peek(ctx.guild.id) else bot.settings.default_prefix
        message = f"Invalid argument. Use `{prefix}help {command_name}` for usage."
    embed = EmbedFactory.base(
        "ℹ️ Command Notice" if expected else "❌ Something Went Wrong", message, color=theme
    )
    if not expected:
        _log_unexpected(original, f"prefix command {command_name}")
    try:
        await ctx.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.HTTPException:
        log.warning("Could not deliver an error message for prefix command %s", command_name)


async def handle_tree_error(
    bot: "VigilBot", interaction: discord.Interaction, error: BaseException
) -> None:
    original = unwrap_error(error)
    theme = _theme_for(bot, interaction.guild_id)
    message, expected = _friendly_message(original)
    if isinstance(original, commands.MissingRequiredArgument):
        message = f"Missing a required argument: `{original.param.name}`."
    embed = EmbedFactory.base(
        "ℹ️ Command Notice" if expected else "❌ Something Went Wrong", message, color=theme
    )
    command_name = getattr(getattr(interaction, "command", None), "qualified_name", "unknown")
    if not expected:
        _log_unexpected(original, f"slash command {command_name}")
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except discord.HTTPException:
        log.warning("Could not deliver an error message for slash command %s", command_name)
