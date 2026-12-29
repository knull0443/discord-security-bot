"""Anti-nuke configuration: view, set, enable, disable and reset per-action policies."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.commands.configuration.common import build_action_config, policy_help_text, policy_summary
from vigil.core.defaults import ALL_ACTIONS, ANTINUKE_KEYS, antinuke_key, PUNISHMENT_CHOICES
from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.models import ActionConfig
from vigil.security.sanctions import describe_punishment
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot


def _mapped_hint(action_key: str) -> str | None:
    if action_key == "ban":
        return "The `ban` command and `softban` command count against this same quota."
    if action_key == "kick":
        return "The `kick` command counts against this same quota."
    if action_key == "bot_add":
        return "Unknown bots added by non-trusted members are removed and counted here."
    return None


class AntiNukeCommands(VigilCog):
    """Owner/authorized configuration of the anti-nuke engine."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    def _overview_embed(self, bundle: GuildBundle) -> discord.Embed:
        active = sum(1 for key in ANTINUKE_KEYS if bundle.actions[key].enabled)
        embed = EmbedFactory.base(
            "🛡️ Anti-Nuke Policies",
            f"**{active}/{len(ANTINUKE_KEYS)}** policies enabled. {policy_help_text()}",
            color=bundle.settings.theme_color,
        )
        for key in ANTINUKE_KEYS:
            definition = ALL_ACTIONS[key]
            EmbedFactory.add_field(
                embed,
                f"{definition.label} (`{key}`)",
                f"{policy_summary(bundle.actions[key])}\n{definition.description}",
                inline=False,
            )
        return embed

    def _policy_embed(self, bundle: GuildBundle, key: str, title: str) -> discord.Embed:
        definition = ALL_ACTIONS[key]
        cfg = bundle.actions[key]
        embed = EmbedFactory.base(title, f"**{definition.label}** (`{key}`) — {definition.description}", color=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Status", "✅ Enabled" if cfg.enabled else "🚫 Disabled")
        EmbedFactory.add_field(embed, "Threshold", f"**{cfg.threshold}** action(s)")
        EmbedFactory.add_field(embed, "Reset Window", f"{format_duration(cfg.window_seconds)} ({cfg.window_seconds}s rolling)")
        EmbedFactory.add_field(embed, "Punishment", describe_punishment(cfg.punishment, cfg.duration_seconds))
        hint = _mapped_hint(key)
        if hint:
            EmbedFactory.add_field(embed, "Note", hint, inline=False)
        if not cfg.enabled:
            EmbedFactory.add_field(
                embed,
                "Policy Disabled",
                f"While disabled, `{key}` is not counted, enforced or sanctioned and "
                f"`{bundle.settings.prefix}antinuke enable {key}` turns it back on.",
                inline=False,
            )
        return embed

    # -------------------------------------------------------------------- group
    @commands.hybrid_group(
        name="antinuke",
        description="View and configure per-action anti-nuke limits and punishments.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def antinuke(self, ctx: commands.Context) -> None:
        """Shows the anti-nuke overview when invoked without a subcommand."""
        bundle, _ = await self.check_access(ctx, "antinuke")
        if ctx.invoked_subcommand is not None:
            return
        await self.respond(ctx, self._overview_embed(bundle), ephemeral=True)

    @antinuke.command(name="view", description="Show every anti-nuke policy with its limit, window and punishment.")
    @commands.guild_only()
    async def antinuke_view(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "antinuke")
        await self.respond(ctx, self._overview_embed(bundle), ephemeral=True)

    @antinuke.command(
        name="set",
        description="Set one anti-nuke policy: action, threshold, reset window, punishment and optional duration.",
    )
    @commands.guild_only()
    @app_commands.choices(
        action=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in ANTINUKE_KEYS],
        punishment=[app_commands.Choice(name=value, value=value) for value in PUNISHMENT_CHOICES],
    )
    @app_commands.describe(
        action="Action to configure: ban, kick, channel_create, channel_update, channel_delete, role_create, role_delete, webhook_create, bot_add.",
        threshold="How many actions within the window trigger the punishment (1–1000).",
        window="Rolling reset window, e.g. 10m, 1h (10s–24h).",
        punishment="ban, kick, jail, mute (Muted role) or jail_mute (jail + Muted role).",
        duration="Duration for jail, mute or jail_mute, e.g. 10m, 1d (1 minute–28 days). Not used for ban/kick.",
    )
    async def antinuke_set(
        self,
        ctx: commands.Context,
        action: str,
        threshold: int,
        window: str,
        punishment: str,
        duration: str | None = None,
    ) -> None:
        bundle, _ = await self.check_access(ctx, "antinuke")
        guild = ctx.guild
        assert guild is not None
        key = antinuke_key(action)
        updated = build_action_config(bundle.actions[key], threshold, window, punishment, duration)
        bundle = await self.bot.config.save_action(guild.id, key, updated)
        embed = self._policy_embed(bundle, key, "✅ Anti-Nuke Policy Updated")
        ignored_duration = duration and updated.duration_seconds == 0 and updated.punishment in {"ban", "kick"}
        if ignored_duration:
            EmbedFactory.add_field(
                embed, "Duration", "Not used for `ban`/`kick` punishments and was ignored.", inline=False
            )
        await self.respond(ctx, embed, ephemeral=True)

    @antinuke.command(name="enable", description="Enable one anti-nuke policy or all of them.")
    @commands.guild_only()
    @app_commands.choices(
        action=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in (*ANTINUKE_KEYS, "all")],
    )
    @app_commands.describe(action="Action to enable, or `all`.")
    async def antinuke_enable(self, ctx: commands.Context, action: str) -> None:
        await self._set_enabled(ctx, action, True)

    @antinuke.command(name="disable", description="Disable one anti-nuke policy or all of them.")
    @commands.guild_only()
    @app_commands.choices(
        action=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in (*ANTINUKE_KEYS, "all")],
    )
    @app_commands.describe(action="Action to disable, or `all`.")
    async def antinuke_disable(self, ctx: commands.Context, action: str) -> None:
        await self._set_enabled(ctx, action, False)

    async def _set_enabled(self, ctx: commands.Context, action: str, enabled: bool) -> None:
        bundle, _ = await self.check_access(ctx, "antinuke")
        guild = ctx.guild
        assert guild is not None
        if action.strip().lower() == "all":
            keys = list(ANTINUKE_KEYS)
            title = "✅ All Anti-Nuke Policies Enabled" if enabled else "🚫 All Anti-Nuke Policies Disabled"
        else:
            keys = [antinuke_key(action)]
            title = (
                f"✅ Anti-Nuke Policy Enabled — {ALL_ACTIONS[keys[0]].label}"
                if enabled
                else f"🚫 Anti-Nuke Policy Disabled — {ALL_ACTIONS[keys[0]].label}"
            )
        for key in keys:
            current = bundle.actions[key]
            if current.enabled == enabled:
                continue
            updated = ActionConfig(
                enabled=enabled,
                threshold=current.threshold,
                window_seconds=current.window_seconds,
                punishment=current.punishment,
                duration_seconds=current.duration_seconds,
            )
            bundle = await self.bot.config.save_action(guild.id, key, updated)
        embed = EmbedFactory.base(title, color=bundle.settings.theme_color)
        if len(keys) == 1:
            key = keys[0]
            EmbedFactory.add_field(embed, "Policy", policy_summary(bundle.actions[key]) + "\n" + ALL_ACTIONS[key].description, inline=False)
            hint = _mapped_hint(key)
            if hint:
                EmbedFactory.add_field(embed, "Note", hint, inline=False)
            if not enabled:
                EmbedFactory.add_field(
                    embed, "Effect",
                    f"`{key}` is no longer counted, enforced or sanctioned until re-enabled. "
                    "Existing counters are ignored while the policy is off.",
                    inline=False,
                )
        else:
            for key in keys:
                EmbedFactory.add_field(embed, f"{ALL_ACTIONS[key].label} (`{key}`)", policy_summary(bundle.actions[key]), inline=False)
        await self.respond(ctx, embed, ephemeral=True)

    @antinuke.command(name="reset", description="Reset one anti-nuke policy (or all of them) to the default values.")
    @commands.guild_only()
    @app_commands.choices(
        action=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in ANTINUKE_KEYS],
    )
    @app_commands.describe(action="Action to reset. Omit to reset every anti-nuke policy.")
    async def antinuke_reset(self, ctx: commands.Context, action: str | None = None) -> None:
        bundle, _ = await self.check_access(ctx, "antinuke")
        guild = ctx.guild
        assert guild is not None
        if action is None:
            for key in ANTINUKE_KEYS:
                bundle = await self.bot.config.reset_action(guild.id, key)
            embed = EmbedFactory.base(
                "♻️ Anti-Nuke Policies Reset",
                "Every anti-nuke policy was restored to its default limit, window and punishment.",
                color=bundle.settings.theme_color,
            )
            for key in ANTINUKE_KEYS:
                EmbedFactory.add_field(
                    embed, f"{ALL_ACTIONS[key].label} (`{key}`)", policy_summary(bundle.actions[key]), inline=False
                )
        else:
            key = antinuke_key(action)
            bundle = await self.bot.config.reset_action(guild.id, key)
            embed = self._policy_embed(bundle, key, "♻️ Anti-Nuke Policy Reset to Default")
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(AntiNukeCommands(bot))
