"""AutoMod configuration: per-filter policies, trusted domains and ignored channels."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, parse_snowflake
from vigil.commands.configuration.common import build_action_config, policy_summary
from vigil.core.defaults import ALL_ACTIONS, AUTOMOD_FILTER_NAMES, filter_key, PUNISHMENT_CHOICES
from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import NotFoundError, ValidationError
from vigil.core.models import ActionConfig
from vigil.security import patterns
from vigil.security.sanctions import describe_punishment
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot

ALL_FILTER_KEYS: tuple[str, ...] = tuple(filter_key(name) for name in AUTOMOD_FILTER_NAMES)

_FILTER_NOTES: dict[str, str] = {
    "filter_invites": "Invite links are always removed while this filter is enabled; trusted domains do not exempt invites.",
    "filter_links": "Links to trusted domains (and their subdomains) are exempt. Add them with `automod domain add`.",
    "filter_everyone": "Any message containing @everyone or @here is caught, including in code blocks.",
    "filter_mentions": "Triggered by 5 or more unique member/role mentions in a single message.",
    "filter_spam": "Triggered by 5 messages from the same member in the same channel within 5 seconds.",
    "filter_caps": "Triggered by messages with at least 12 letters where 70% or more are uppercase.",
}


def _resolve_filter(raw: str) -> str:
    clean = (raw or "").strip().lower()
    if clean in {"all", "*"}:
        return "all"
    return filter_key(clean)


def _domain_summary(domains: list[str]) -> str:
    if not domains:
        return "None — every external link is treated as untrusted while the External Links filter is on."
    shown = ", ".join(f"`{domain}`" for domain in domains[:15])
    if len(domains) > 15:
        shown += f" and **{len(domains) - 15}** more"
    return shown


class AutoModCommands(VigilCog):
    """Configuration for the six AutoMod content filters."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    # ------------------------------------------------------------------ builders
    def _overview_embed(self, bundle: GuildBundle) -> discord.Embed:
        meta = bundle.settings.automod
        active = sum(1 for key in ALL_FILTER_KEYS if bundle.actions[key].enabled)
        embed = EmbedFactory.base(
            "🧹 AutoMod Filters",
            f"**{active}/{len(ALL_FILTER_KEYS)}** filters enabled. Detection triggers are fixed; "
            "each filter has its own independent limit, reset window and punishment. "
            "Members with bypass (or whitelisted members) are exempt, and ignored channels are skipped entirely.",
            color=bundle.settings.theme_color,
        )
        for key in ALL_FILTER_KEYS:
            definition = ALL_ACTIONS[key]
            EmbedFactory.add_field(
                embed,
                f"{definition.label} (`{key.removeprefix('filter_')}`)",
                f"{policy_summary(bundle.actions[key])}\n{definition.description}",
                inline=False,
            )
        EmbedFactory.add_field(embed, "Trusted Domains", _domain_summary(meta.allowed_domains), inline=False)
        ignored = [f"<#{channel_id}>" for channel_id in meta.ignored_channels[:20]]
        if len(meta.ignored_channels) > 20:
            ignored.append(f"and **{len(meta.ignored_channels) - 20}** more")
        EmbedFactory.add_field(
            embed,
            "Ignored Channels",
            ", ".join(ignored) if ignored else "None — every channel is monitored.",
            inline=False,
        )
        return embed

    def _filter_embed(self, bundle: GuildBundle, key: str, title: str) -> discord.Embed:
        definition = ALL_ACTIONS[key]
        cfg = bundle.actions[key]
        prefix = bundle.settings.prefix
        embed = EmbedFactory.base(
            title,
            f"**{definition.label}** (`{key}`) — {definition.description}",
            color=bundle.settings.theme_color,
        )
        EmbedFactory.add_field(embed, "Status", "✅ Enabled" if cfg.enabled else "🚫 Disabled")
        EmbedFactory.add_field(embed, "Threshold", f"**{cfg.threshold}** message(s)")
        EmbedFactory.add_field(
            embed, "Reset Window", f"{format_duration(cfg.window_seconds)} ({cfg.window_seconds}s rolling)"
        )
        EmbedFactory.add_field(embed, "Punishment", describe_punishment(cfg.punishment, cfg.duration_seconds))
        EmbedFactory.add_field(embed, "Note", _FILTER_NOTES[key], inline=False)
        if not cfg.enabled:
            EmbedFactory.add_field(
                embed,
                "Filter Disabled",
                f"This filter does not delete or sanction anything while disabled. "
                f"Turn it on with `{prefix}automod enable {key.removeprefix('filter_')}`.",
                inline=False,
            )
        return embed

    # --------------------------------------------------------------------- group
    @commands.hybrid_group(
        name="automod",
        description="View and configure AutoMod filters, trusted domains and ignored channels.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def automod(self, ctx: commands.Context) -> None:
        """Root of the AutoMod group. Bare invocation shows the filter overview."""
        bundle, _ = await self.check_access(ctx, "automod")
        if ctx.invoked_subcommand is not None:
            return
        await self.respond(ctx, self._overview_embed(bundle), ephemeral=True)

    @automod.command(name="view", description="Show every AutoMod filter with its trigger, limit and punishment.")
    @commands.guild_only()
    async def automod_view(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        await self.respond(ctx, self._overview_embed(bundle), ephemeral=True)

    @automod.command(
        name="set",
        description="Set one AutoMod filter: filter, threshold, reset window, punishment and optional duration.",
    )
    @commands.guild_only()
    @app_commands.choices(
        filter_name=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in AUTOMOD_FILTER_NAMES],
        punishment=[app_commands.Choice(name=value, value=value) for value in PUNISHMENT_CHOICES],
    )
    @app_commands.describe(
        filter_name="Filter to configure: invites, links, everyone, mentions, spam or caps.",
        threshold="How many matching messages within the window trigger the punishment (1–1000).",
        window="Rolling reset window, e.g. 60s, 10m, 1h (10s–24h).",
        punishment="ban, kick, jail, mute (Muted role) or jail_mute (jail + Muted role).",
        duration="Duration for jail, mute or jail_mute, e.g. 10m, 1h, 1d (1 minute–28 days). Not used for ban/kick.",
    )
    async def automod_set(
        self,
        ctx: commands.Context,
        filter_name: str,
        threshold: int,
        window: str,
        punishment: str,
        duration: str | None = None,
    ) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        key = filter_key(filter_name)
        if key in {"filter_mentions", "filter_everyone"} and threshold < 2:
            raise ValidationError("Mass mention filters require at least 2 matching messages.")
        updated = build_action_config(bundle.actions[key], threshold, window, punishment, duration)
        bundle = await self.bot.config.save_action(guild.id, key, updated)
        embed = self._filter_embed(bundle, key, "✅ AutoMod Filter Updated")
        if duration and updated.duration_seconds == 0 and updated.punishment in {"ban", "kick"}:
            EmbedFactory.add_field(
                embed, "Duration", "Not used for `ban`/`kick` punishments and was ignored.", inline=False
            )
        await self.respond(ctx, embed, ephemeral=True)

    @automod.command(name="enable", description="Enable one AutoMod filter or all of them.")
    @commands.guild_only()
    @app_commands.choices(
        filter_name=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in (*AUTOMOD_FILTER_NAMES, "all")],
    )
    @app_commands.describe(filter_name="Filter to enable (invites, links, everyone, mentions, spam, caps) or `all`.")
    async def automod_enable(self, ctx: commands.Context, filter_name: str) -> None:
        await self._set_enabled(ctx, filter_name, True)

    @automod.command(name="disable", description="Disable one AutoMod filter or all of them.")
    @commands.guild_only()
    @app_commands.choices(
        filter_name=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in (*AUTOMOD_FILTER_NAMES, "all")],
    )
    @app_commands.describe(filter_name="Filter to disable (invites, links, everyone, mentions, spam, caps) or `all`.")
    async def automod_disable(self, ctx: commands.Context, filter_name: str) -> None:
        await self._set_enabled(ctx, filter_name, False)

    async def _set_enabled(self, ctx: commands.Context, raw_filter: str, enabled: bool) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        choice = _resolve_filter(raw_filter)
        keys = list(ALL_FILTER_KEYS) if choice == "all" else [choice]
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

        if len(keys) == 1:
            key = keys[0]
            title = (
                f"✅ AutoMod Filter Enabled — {ALL_ACTIONS[key].label}"
                if enabled
                else f"🚫 AutoMod Filter Disabled — {ALL_ACTIONS[key].label}"
            )
            embed = self._filter_embed(bundle, key, title)
            if not enabled:
                EmbedFactory.add_field(
                    embed,
                    "Effect",
                    "Matching messages are no longer deleted or sanctioned by this filter.",
                    inline=False,
                )
        else:
            title = "✅ All AutoMod Filters Enabled" if enabled else "🚫 All AutoMod Filters Disabled"
            embed = EmbedFactory.base(
                title,
                "Every AutoMod filter is now **enabled**." if enabled else "Every AutoMod filter is now **disabled**; no messages will be filtered.",
                color=bundle.settings.theme_color,
            )
            for key in keys:
                EmbedFactory.add_field(
                    embed, f"{ALL_ACTIONS[key].label} (`{key.removeprefix('filter_')}`)", policy_summary(bundle.actions[key]), inline=False
                )
        await self.respond(ctx, embed, ephemeral=True)

    @automod.command(name="reset", description="Reset one AutoMod filter (or all of them) to the default values.")
    @commands.guild_only()
    @app_commands.choices(
        filter_name=[app_commands.Choice(name=value.replace("_", " ").title(), value=value) for value in AUTOMOD_FILTER_NAMES],
    )
    @app_commands.describe(filter_name="Filter to reset. Omit to reset every AutoMod filter.")
    async def automod_reset(self, ctx: commands.Context, filter_name: str | None = None) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        if filter_name is None:
            for key in ALL_FILTER_KEYS:
                bundle = await self.bot.config.reset_action(guild.id, key)
            embed = EmbedFactory.base(
                "♻️ AutoMod Filters Reset",
                "Every AutoMod filter was restored to its default limit, window, punishment and enabled state.",
                color=bundle.settings.theme_color,
            )
            for key in ALL_FILTER_KEYS:
                EmbedFactory.add_field(
                    embed, f"{ALL_ACTIONS[key].label} (`{key.removeprefix('filter_')}`)", policy_summary(bundle.actions[key]), inline=False
                )
        else:
            key = filter_key(filter_name)
            bundle = await self.bot.config.reset_action(guild.id, key)
            embed = self._filter_embed(bundle, key, "♻️ AutoMod Filter Reset to Default")
        await self.respond(ctx, embed, ephemeral=True)

    # -------------------------------------------------------------------- domain
    @automod.group(
        name="domain",
        description="Manage trusted domains exempt from the External Links filter.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def domain(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        if ctx.invoked_subcommand is not None:
            return
        await self.respond(ctx, self._domains_embed(bundle), ephemeral=True)

    def _domains_embed(self, bundle: GuildBundle, *, title: str = "🌐 Trusted Domains") -> discord.Embed:
        domains = bundle.settings.automod.allowed_domains
        embed = EmbedFactory.base(
            title,
            "Links to these domains and their subdomains are allowed by the **External Links** filter. "
            "Subdomains match automatically (for example `cdn.youtube.com` matches `youtube.com`).",
            color=bundle.settings.theme_color,
        )
        lines = [f"• `{domain}`" for domain in domains[:40]]
        if len(domains) > 40:
            lines.append(f"…and **{len(domains) - 40}** more")
        EmbedFactory.add_field(
            embed,
            f"Allowed Domains ({len(domains)})",
            "\n".join(lines) if lines else "No trusted domains yet. Add one with `automod domain add <domain>`.",
            inline=False,
        )
        links_cfg = bundle.actions["filter_links"]
        EmbedFactory.add_field(
            embed,
            "External Links Filter",
            ("✅ Enabled" if links_cfg.enabled else "🚫 Disabled") + " — trusted domains only matter while this filter is on.",
            inline=False,
        )
        return embed

    @domain.command(name="add", description="Trust a domain so External Links does not flag links to it.")
    @commands.guild_only()
    @app_commands.describe(domain="Domain to trust, e.g. youtube.com (URLs are normalized automatically).")
    async def domain_add(self, ctx: commands.Context, domain: str) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        clean = patterns.normalize_domain(domain)
        if not clean or not patterns.is_valid_domain(clean):
            raise ValidationError(
                "That is not a valid domain. Use a hostname such as `youtube.com` — no paths, ports or wildcards."
            )
        domains = list(bundle.settings.automod.allowed_domains)
        if clean in domains:
            raise ValidationError(f"`{clean}` is already in the trusted domains list.")
        domains.append(clean)
        bundle = await self.bot.config.update_automod_meta(guild.id, allowed_domains=domains)
        embed = self._domains_embed(bundle, title="✅ Trusted Domain Added")
        EmbedFactory.add_field(
            embed, "Added", f"`{clean}` — links to this domain and its subdomains are now exempt.", inline=False
        )
        if not bundle.actions["filter_links"].enabled:
            EmbedFactory.add_field(
                embed,
                "Heads-up",
                "The External Links filter is currently disabled, so this rule is saved but not enforced yet.",
                inline=False,
            )
        await self.respond(ctx, embed, ephemeral=True)

    @domain.command(name="remove", description="Remove a domain from the trusted list.")
    @commands.guild_only()
    @app_commands.describe(domain="Domain to remove from the trusted list, e.g. youtube.com.")
    async def domain_remove(self, ctx: commands.Context, domain: str) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        clean = patterns.normalize_domain(domain)
        domains = list(bundle.settings.automod.allowed_domains)
        if clean not in domains:
            raise NotFoundError(f"`{clean or domain}` is not in the trusted domains list.")
        domains.remove(clean)
        bundle = await self.bot.config.update_automod_meta(guild.id, allowed_domains=domains)
        embed = self._domains_embed(bundle, title="✅ Trusted Domain Removed")
        EmbedFactory.add_field(
            embed, "Removed", f"`{clean}` — links to it are now treated as untrusted by External Links.", inline=False
        )
        await self.respond(ctx, embed, ephemeral=True)

    @domain.command(name="list", description="List every trusted domain.")
    @commands.guild_only()
    async def domain_list(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        await self.respond(ctx, self._domains_embed(bundle), ephemeral=True)

    # -------------------------------------------------------------------- ignore
    @automod.group(
        name="ignore",
        description="Manage channels that AutoMod does not monitor at all.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def ignore(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        if ctx.invoked_subcommand is not None:
            return
        guild = ctx.guild
        assert guild is not None
        await self.respond(ctx, self._ignored_embed(guild, bundle), ephemeral=True)

    def _ignored_embed(
        self, guild: discord.Guild, bundle: GuildBundle, *, title: str = "🙈 AutoMod Ignored Channels"
    ) -> discord.Embed:
        ids = bundle.settings.automod.ignored_channels
        embed = EmbedFactory.base(
            title,
            "Every AutoMod filter skips these channels completely — nothing is deleted, counted or sanctioned there. "
            "Threads inherit the ignore setting of their parent channel.",
            color=bundle.settings.theme_color,
        )
        lines: list[str] = []
        for channel_id in ids[:40]:
            channel = guild.get_channel(channel_id)
            if channel is not None and hasattr(channel, "mention"):
                lines.append(f"• {channel.mention} (`{channel_id}`)")
            else:
                lines.append(f"• `{channel_id}` (not found in this server)")
        if len(ids) > 40:
            lines.append(f"…and **{len(ids) - 40}** more")
        EmbedFactory.add_field(
            embed,
            f"Ignored Channels ({len(ids)})",
            "\n".join(lines) if lines else "No ignored channels — every channel is monitored.",
            inline=False,
        )
        return embed

    @ignore.command(name="add", description="Stop AutoMod from monitoring a channel.")
    @commands.guild_only()
    @app_commands.describe(channel="Text channel AutoMod should ignore completely.")
    async def ignore_add(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        ignored = list(bundle.settings.automod.ignored_channels)
        if channel.id in ignored:
            raise ValidationError(f"{channel.mention} is already ignored by AutoMod.")
        ignored.append(channel.id)
        bundle = await self.bot.config.update_automod_meta(guild.id, ignored_channels=ignored)
        embed = self._ignored_embed(guild, bundle, title="✅ Channel Ignored by AutoMod")
        EmbedFactory.add_field(
            embed,
            "Added",
            f"{channel.mention} will no longer be scanned. Threads inside it are ignored as well.",
            inline=False,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @ignore.command(name="remove", description="Resume AutoMod monitoring for an ignored channel.")
    @commands.guild_only()
    @app_commands.describe(channel="Channel ID or mention of the ignored channel to remove.")
    async def ignore_remove(self, ctx: commands.Context, channel: str) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        channel_id = parse_snowflake(channel, label="channel ID or mention")
        ignored = list(bundle.settings.automod.ignored_channels)
        if channel_id not in ignored:
            raise NotFoundError("That channel is not in the AutoMod ignored list.")
        ignored.remove(channel_id)
        bundle = await self.bot.config.update_automod_meta(guild.id, ignored_channels=ignored)
        embed = self._ignored_embed(guild, bundle, title="✅ Channel Removed from AutoMod Ignore List")
        resolved = guild.get_channel(channel_id)
        label = resolved.mention if resolved is not None and hasattr(resolved, "mention") else f"`{channel_id}`"
        EmbedFactory.add_field(
            embed, "Removed", f"{label} is monitored by AutoMod again.", inline=False
        )
        await self.respond(ctx, embed, ephemeral=True)

    @ignore.command(name="list", description="List every channel AutoMod ignores.")
    @commands.guild_only()
    async def ignore_list(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "automod")
        guild = ctx.guild
        assert guild is not None
        await self.respond(ctx, self._ignored_embed(guild, bundle), ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(AutoModCommands(bot))
