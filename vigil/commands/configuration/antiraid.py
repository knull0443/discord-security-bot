"""Anti-raid configuration: join-rate thresholds, raid mode, age gates and auto lockdown."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.constants import (
    MAX_ACCOUNT_AGE_DAYS,
    MAX_LOCKDOWN_SECONDS,
    MAX_RAID_JOIN_THRESHOLD,
    MAX_RAID_WINDOW_SECONDS,
    MIN_LOCKDOWN_SECONDS,
    MIN_RAID_JOIN_THRESHOLD,
    MIN_RAID_WINDOW_SECONDS,
)
from vigil.core.duration import format_duration, parse_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.models import AntiRaidConfig
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot


def _on_off(flag: bool) -> str:
    return "✅ Enabled" if flag else "🚫 Disabled"


class AntiRaidCommands(VigilCog):
    """Configuration for join-rate detection and the automatic raid response."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    async def _overview_embed(
        self, guild: discord.Guild, bundle: GuildBundle, *, title: str = "🚨 Anti-Raid Settings",
        description: str | None = None,
    ) -> discord.Embed:
        cfg = bundle.settings.antiraid
        prefix = bundle.settings.prefix
        raid_active = self.bot.antiraid.is_raid_active(guild.id)
        recent = self.bot.antiraid.recent_join_count(guild.id, cfg.join_window_seconds)
        locked = len(await self.bot.lockdown_repo.list_guild(guild.id))
        embed = EmbedFactory.base(
            title,
            description
            or (
                "Protects the server against join raids. When the join-rate threshold is reached, "
                "raid mode activates: the server can be locked down automatically and new suspicious "
                "accounts are removed. Locked channels restore themselves from saved snapshots."
            ),
            color=bundle.settings.theme_color,
        )
        EmbedFactory.add_field(embed, "Protection", _on_off(cfg.enabled))
        EmbedFactory.add_field(
            embed, "Raid Mode", "🚨 **ACTIVE**" if raid_active else "Inactive (automatic)", inline=True
        )
        EmbedFactory.add_field(
            embed, "Join Rate",
            f"**{cfg.join_threshold}** joins / **{format_duration(cfg.join_window_seconds)}**\n"
            f"Current window: **{recent}** / {cfg.join_threshold}",
        )
        EmbedFactory.add_field(
            embed, "Auto Lockdown",
            f"{_on_off(cfg.auto_lockdown)}\nDuration: **{format_duration(cfg.lockdown_duration_seconds)}** "
            f"({cfg.lockdown_duration_seconds}s)",
        )
        EmbedFactory.add_field(
            embed, "Minimum Account Age",
            "Off" if cfg.min_account_age_days <= 0 else f"**{cfg.min_account_age_days} day(s)** — younger accounts are kicked on join",
        )
        EmbedFactory.add_field(
            embed, "Raid-Mode Account Age",
            f"**{cfg.raid_account_age_days} day(s)** — accounts younger than this are kicked while raid mode is active"
            if cfg.kick_suspicious
            else f"**{cfg.raid_account_age_days} day(s)** · kicks disabled",
        )
        EmbedFactory.add_field(
            embed, "Suspicious Account Kicks", _on_off(cfg.kick_suspicious)
        )
        EmbedFactory.add_field(embed, "Currently Locked Channels", f"**{locked}**")
        EmbedFactory.add_field(
            embed, "Configure",
            f"`{prefix}antiraid trigger <joins> <window>` · `{prefix}antiraid lockdown <on|off> [duration]`\n"
            f"`{prefix}antiraid minage <days>` · `{prefix}antiraid raidage <days>` · `{prefix}antiraid kick <on|off>`\n"
            f"`{prefix}antiraid enable` · `{prefix}antiraid disable` · `{prefix}antiraid reset`",
            inline=False,
        )
        return embed

    # -------------------------------------------------------------------- group
    @commands.hybrid_group(
        name="antiraid",
        description="View and configure anti-raid: join-rate detection, raid mode, age gates and lockdown.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def antiraid(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        if ctx.invoked_subcommand is not None:
            return
        embed = await self._overview_embed(ctx.guild, bundle)
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="view", description="Show the anti-raid configuration and current raid-mode status.")
    @commands.guild_only()
    async def antiraid_view(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        embed = await self._overview_embed(ctx.guild, bundle)
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="enable", description="Enable anti-raid protection on this server.")
    @commands.guild_only()
    async def antiraid_enable(self, ctx: commands.Context) -> None:
        await self._toggle(ctx, True)

    @antiraid.command(name="disable", description="Disable anti-raid protection on this server.")
    @commands.guild_only()
    async def antiraid_disable(self, ctx: commands.Context) -> None:
        await self._toggle(ctx, False)

    async def _toggle(self, ctx: commands.Context, enabled: bool) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        if bundle.settings.antiraid.enabled != enabled:
            bundle = await self.bot.config.update_antiraid(guild.id, enabled=enabled)
        embed = await self._overview_embed(
            guild, bundle,
            title="✅ Anti-Raid Enabled" if enabled else "🚫 Anti-Raid Disabled",
            description=(
                "Anti-raid protection is now active."
                if enabled
                else "Anti-raid protection is now off. Join-rate detection, raid mode and the age gates will not run."
            ),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="trigger", description="Set how many joins within a window trigger raid mode.")
    @commands.guild_only()
    @app_commands.describe(
        joins=f"Number of joins that triggers a raid ({MIN_RAID_JOIN_THRESHOLD}–{MAX_RAID_JOIN_THRESHOLD}).",
        window=f"Rolling join window, e.g. 10s or 60s ({MIN_RAID_WINDOW_SECONDS}–{MAX_RAID_WINDOW_SECONDS} seconds).",
    )
    async def antiraid_trigger(self, ctx: commands.Context, joins: int, window: str) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        seconds = parse_duration(
            window, minimum=MIN_RAID_WINDOW_SECONDS, maximum=MAX_RAID_WINDOW_SECONDS, label="join window"
        )
        bundle = await self.bot.config.update_antiraid(
            guild.id, join_threshold=int(joins), join_window_seconds=seconds
        )
        embed = await self._overview_embed(
            guild, bundle,
            title="✅ Raid Trigger Updated",
            description=(
                f"Raid mode now activates after **{joins} joins within {format_duration(seconds)}** "
                f"({seconds}s rolling window)."
            ),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="lockdown", description="Turn automatic raid lockdown on or off and optionally set its duration.")
    @commands.guild_only()
    @app_commands.describe(
        enabled="Turn automatic lockdown during a raid on or off.",
        duration=f"Optional lockdown duration ({format_duration(MIN_LOCKDOWN_SECONDS)}–{format_duration(MAX_LOCKDOWN_SECONDS)}), e.g. 10m or 1h.",
    )
    async def antiraid_lockdown(
        self, ctx: commands.Context, enabled: bool, duration: str | None = None
    ) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        changes: dict[str, object] = {"auto_lockdown": enabled}
        seconds: int | None = None
        if duration is not None:
            seconds = parse_duration(
                duration, minimum=MIN_LOCKDOWN_SECONDS, maximum=MAX_LOCKDOWN_SECONDS, label="lockdown duration"
            )
            changes["lockdown_duration_seconds"] = seconds
        cfg = AntiRaidConfig(**{**bundle.settings.antiraid.to_dict(), **changes}).validate()
        bundle = await self.bot.config.update_antiraid(guild.id, **changes)
        duration_text = format_duration(cfg.lockdown_duration_seconds)
        description = (
            f"Automatic lockdown during raids is now **{'enabled' if enabled else 'disabled'}**. "
            f"Duration: **{duration_text}** ({cfg.lockdown_duration_seconds}s). "
            "Raids lock every channel except the jail channel; channels unlock automatically from saved snapshots."
        )
        embed = await self._overview_embed(
            guild, bundle,
            title="✅ Raid Lockdown Updated" if enabled else "🚫 Raid Lockdown Disabled",
            description=description,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="minage", description="Set the minimum account age required to join (0 disables the check).")
    @commands.guild_only()
    @app_commands.describe(days=f"Minimum account age in days (0–{MAX_ACCOUNT_AGE_DAYS}). 0 turns the check off.")
    async def antiraid_minage(self, ctx: commands.Context, days: int) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        bundle = await self.bot.config.update_antiraid(guild.id, min_account_age_days=int(days))
        text = (
            f"New accounts younger than **{days} day(s)** are kicked on join (exempt members are never affected)."
            if days > 0
            else "The minimum account age check is now **off**."
        )
        embed = await self._overview_embed(guild, bundle, title="✅ Minimum Account Age Updated", description=text)
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="raidage", description="Set the account age below which accounts are kicked while raid mode is active.")
    @commands.guild_only()
    @app_commands.describe(days=f"Account age threshold in days (0–{MAX_ACCOUNT_AGE_DAYS}).")
    async def antiraid_raidage(self, ctx: commands.Context, days: int) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        bundle = await self.bot.config.update_antiraid(guild.id, raid_account_age_days=int(days))
        embed = await self._overview_embed(
            guild, bundle,
            title="✅ Raid-Mode Account Age Updated",
            description=(
                f"While raid mode is active, accounts younger than **{days} day(s)** are kicked on join."
                if days > 0
                else "Raid-mode account age kicks are effectively off (threshold is 0 day(s))."
            ),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="kick", description="Enable or disable suspicious-account kicks during raid mode.")
    @commands.guild_only()
    @app_commands.describe(enabled="Whether suspicious accounts are kicked while raid mode is active.")
    async def antiraid_kick(self, ctx: commands.Context, enabled: bool) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        bundle = await self.bot.config.update_antiraid(guild.id, kick_suspicious=enabled)
        embed = await self._overview_embed(
            guild, bundle,
            title="✅ Suspicious Account Kicks Updated",
            description=(
                f"Suspicious-account kicks are now **{'enabled' if enabled else 'disabled'}**."
            ),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @antiraid.command(name="reset", description="Reset every anti-raid setting to its default value.")
    @commands.guild_only()
    async def antiraid_reset(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "antiraid")
        guild = ctx.guild
        assert guild is not None
        defaults = AntiRaidConfig()
        changes = defaults.to_dict()
        bundle = await self.bot.config.update_antiraid(guild.id, **changes)
        embed = await self._overview_embed(
            guild, bundle,
            title="♻️ Anti-Raid Settings Reset",
            description="Every anti-raid setting was restored to its default value.",
        )
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(AntiRaidCommands(bot))
