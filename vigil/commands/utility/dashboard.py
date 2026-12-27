"""Security dashboard: a live, consolidated overview of a server's protection."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.core.defaults import ALL_ACTIONS, ANTINUKE_KEYS, AUTOMOD_FILTER_NAMES, filter_key
from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory
from vigil.security.sanctions import describe_punishment
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot


def _on_off(flag: bool) -> str:
    return "✅ On" if flag else "🚫 Off"


def _channel(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Not set"
    channel = guild.get_channel(channel_id)
    if channel is not None and hasattr(channel, "mention"):
        return channel.mention
    return f"`{channel_id}` (not found)"


class DashboardCommands(VigilCog):
    """The ``security`` command: one embed covering every protection module."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    # ------------------------------------------------------------------ sections
    def _antinuke_field(self, embed: discord.Embed, bundle: GuildBundle) -> None:
        actions = [ALL_ACTIONS[key] for key in ANTINUKE_KEYS]
        enabled = [definition for definition in actions if bundle.actions[definition.key].enabled]
        lines: list[str] = []
        for definition in actions:
            cfg = bundle.actions[definition.key]
            if not cfg.enabled:
                lines.append(f"🚫 ~~{definition.label}~~ — disabled")
                continue
            lines.append(
                f"✅ **{definition.label}** — {cfg.threshold} per {format_duration(cfg.window_seconds)} → "
                f"{describe_punishment(cfg.punishment, cfg.duration_seconds)}"
            )
        EmbedFactory.add_field(
            embed,
            f"🛡️ Anti-Nuke — {len(enabled)}/{len(actions)} active",
            "\n".join(lines),
            inline=False,
        )

    def _automod_field(self, embed: discord.Embed, bundle: GuildBundle) -> None:
        keys = [filter_key(name) for name in AUTOMOD_FILTER_NAMES]
        enabled = [key for key in keys if bundle.actions[key].enabled]
        lines: list[str] = []
        for key in keys:
            cfg = bundle.actions[key]
            definition = ALL_ACTIONS[key]
            if not cfg.enabled:
                lines.append(f"🚫 ~~{definition.label}~~ — off")
                continue
            lines.append(
                f"✅ **{definition.label}** — {cfg.threshold} per {format_duration(cfg.window_seconds)} → "
                f"{describe_punishment(cfg.punishment, cfg.duration_seconds)}"
            )
        meta = bundle.settings.automod
        lines.append(
            f"Trusted domains: **{len(meta.allowed_domains)}** · Ignored channels: **{len(meta.ignored_channels)}**"
        )
        EmbedFactory.add_field(
            embed,
            f"🧹 AutoMod — {len(enabled)}/{len(keys)} active",
            "\n".join(lines),
            inline=False,
        )

    def _antiraid_field(self, embed: discord.Embed, guild: discord.Guild, bundle: GuildBundle) -> None:
        cfg = bundle.settings.antiraid
        raid_active = self.bot.antiraid.is_raid_active(guild.id)
        recent = self.bot.antiraid.recent_join_count(guild.id, cfg.join_window_seconds)
        age_gate = (
            "Off" if cfg.min_account_age_days <= 0
            else f"kick accounts younger than **{cfg.min_account_age_days}d**"
        )
        if cfg.kick_suspicious:
            raid_screening = f"kick accounts younger than **{cfg.raid_account_age_days}d** during raid mode"
        else:
            raid_screening = "disabled"
        lockdown = (
            f"On — **{format_duration(cfg.lockdown_duration_seconds)}**"
            if cfg.auto_lockdown
            else "Off (manual lockdown only)"
        )
        EmbedFactory.add_field(
            embed,
            "🚨 Anti-Raid",
            f"Protection: {_on_off(cfg.enabled)} · Raid mode: "
            f"{'🚨 **ACTIVE**' if raid_active else 'inactive'}\n"
            f"Join rate: **{cfg.join_threshold}** joins / **{format_duration(cfg.join_window_seconds)}** "
            f"(current window: **{recent}**)\n"
            f"Auto lockdown: {lockdown}\n"
            f"Always-on age gate: {age_gate}\n"
            f"Raid-mode screening: {raid_screening}",
            inline=False,
        )

    async def _containment_field(self, embed: discord.Embed, guild: discord.Guild, bundle: GuildBundle) -> None:
        jailed = await self.bot.jail_repo.list_guild(guild.id)
        muted = await self.bot.mute_repo.list_guild(guild.id)
        now = int(time.time())
        timed = sum(1 for record in jailed if record.expires_at is not None)
        permanent = len(jailed) - timed
        expiring_soon = sum(
            1 for record in jailed
            if record.expires_at is not None and 0 <= record.expires_at - now <= 3600
        )
        locked = await self.bot.lockdown_repo.list_guild(guild.id)
        timed_locks = sum(1 for state in locked if state.expires_at is not None)
        settings = bundle.settings
        jail_role = (
            _channel(guild, settings.jail_role_id) if settings.jail_role_id
            else "Auto-created/adopted on first use (`config jailrole`)"
        )
        jail_channel = (
            _channel(guild, settings.jail_channel_id) if settings.jail_channel_id
            else "Not selected — choose one with `config jailchannel #channel`"
        )
        mute_role = (
            _channel(guild, settings.mute_role_id) if settings.mute_role_id
            else "Auto-created/adopted on first use (`config muterole`)"
        )
        timed_mutes = sum(1 for record in muted if record.expires_at is not None)
        jail_line = (
            f"Jailed members: **{len(jailed)}** ({timed} timed · {permanent} indefinite"
            + (f" · {expiring_soon} expiring within 1h" if expiring_soon else "")
            + ")"
        )
        mute_line = (
            f"Muted members: **{len(muted)}** ({timed_mutes} timed · {len(muted) - timed_mutes} indefinite)"
        )
        lockdown_line = (
            f"Locked channels: **{len(locked)}** ({timed_locks} timed · {len(locked) - timed_locks} indefinite)"
        )
        EmbedFactory.add_field(
            embed,
            "🚔 Jail, Mute & Lockdown",
            f"{jail_line}\n{mute_line}\n{lockdown_line}\nJail role: {jail_role}\n"
            f"Jail channel: {jail_channel}\nMute role: {mute_role}",
            inline=False,
        )

    def _access_field(self, embed: discord.Embed, bundle: GuildBundle) -> None:
        settings = bundle.settings
        whitelist = bundle.whitelist
        bypass_groups: list[str] = []
        if settings.bypass_above_bot:
            bypass_groups.append("above-bot roles")
        if settings.bypass_administrators:
            bypass_groups.append("administrators")
        if settings.bypass_whitelist:
            bypass_groups.append("whitelist")
        bypass_text = ", ".join(bypass_groups) if bypass_groups else "none — **strict mode**"
        disabled = sum(1 for key in bundle.command_enabled if bundle.command_enabled[key] is False)
        non_bot_grants = len(bundle.grants)
        EmbedFactory.add_field(
            embed,
            "📋 Whitelist & Access",
            f"Whitelist: **{len(whitelist.get('user', set()))}** user(s) · "
            f"**{len(whitelist.get('role', set()))}** role(s) · "
            f"**{len(whitelist.get('bot', set()))}** trusted bot(s)\n"
            f"Explicit command grants: **{non_bot_grants}** · Disabled commands: **{disabled}**\n"
            f"Default bypass: {bypass_text}\n"
            "Owners (bot + server) always have unlimited access.",
            inline=False,
        )

    def _logging_field(self, embed: discord.Embed, guild: discord.Guild, bundle: GuildBundle) -> None:
        settings = bundle.settings
        security_log = _channel(guild, settings.log_channel_id)
        if settings.mod_log_channel_id:
            mod_log = _channel(guild, settings.mod_log_channel_id)
        elif settings.log_channel_id:
            mod_log = f"{security_log} (security log fallback)"
        else:
            mod_log = "Not set"
        EmbedFactory.add_field(
            embed,
            "📝 Logs & Alerts",
            f"Security log: {security_log}\n"
            f"Moderation log: {mod_log}\n"
            f"Owner DMs (`config dmowner`): {_on_off(settings.dm_owner_on_actions)} for other moderation/security alerts\n"
            "Owner DMs always sent: welcome DM on add/restore · raid-detection alerts.\n"
            "Member DMs: only `warn` sends a best-effort warning DM (closed DMs are skipped). "
            "Jailed, muted, kicked and banned members receive no DM; jail posts a notice in the selected jail channel.",
            inline=False,
        )

    def _role_hierarchy_field(self, embed: discord.Embed, guild: discord.Guild) -> None:
        me = guild.me
        if me is None:
            EmbedFactory.add_field(
                embed,
                "👑 Bot Role Position",
                "⚠️ I could not resolve my own member here. Move the bot's role to the top in "
                "**Server Settings → Roles** so it sits above `Jail`, `Muted` and the roles it moderates.",
                inline=False,
            )
            return
        top = me.top_role
        outranking = sorted(
            {
                role.name for role in guild.roles
                if role.id not in (guild.id, top.id) and role.position >= top.position
            }
        )
        if outranking:
            listed = ", ".join(f"**{name}**" for name in outranking[:10])
            more = f" (+{len(outranking) - 10} more)" if len(outranking) > 10 else ""
            text = (
                f"⚠️ **Move the bot's role to the top.** {listed}{more} sit at or above my highest role "
                f"(`{top.name}`). Open **Server Settings → Roles** and drag the bot's role above every other "
                "role — at minimum above `Jail`, `Muted` and every role it must moderate. Discord blocks "
                "role assignment and sanctions on roles at or above the bot's highest role."
            )
        else:
            text = (
                f"✅ `{top.name}` is the highest role. Keep the bot's role at the top of **Server Settings → Roles**, "
                "above the jail role (`Jail`), `Muted` and every role it moderates, so jail, mute and anti-nuke sanctions "
                "always work."
            )
        EmbedFactory.add_field(embed, "👑 Bot Role Position", text, inline=False)

    # -------------------------------------------------------------------- embed
    async def _build_embed(self, guild: discord.Guild, bundle: GuildBundle) -> discord.Embed:
        settings = bundle.settings
        prefix = settings.prefix
        antinuke_enabled = sum(1 for key in ANTINUKE_KEYS if bundle.actions[key].enabled)
        automod_enabled = sum(
            1 for name in AUTOMOD_FILTER_NAMES if bundle.actions[filter_key(name)].enabled
        )
        raid_active = self.bot.antiraid.is_raid_active(guild.id)
        cases_total = await self.bot.moderation_repo.count_cases(guild.id)

        embed = EmbedFactory.base(
            f"Security · {guild.name}",
            f"Anti-Nuke **{antinuke_enabled}/{len(ANTINUKE_KEYS)}** · "
            f"AutoMod **{automod_enabled}/{len(AUTOMOD_FILTER_NAMES)}** · "
            f"Anti-Raid **{'ON' if settings.antiraid.enabled else 'OFF'}**"
            + (" · 🚨 **RAID MODE ACTIVE**" if raid_active else ""),
            color=settings.theme_color,
        )
        if guild.icon is not None:
            embed.set_thumbnail(url=guild.icon.url)
        EmbedFactory.add_field(
            embed,
            "Status",
            f"Moderation cases: **{cases_total}**",
            inline=True,
        )
        EmbedFactory.add_field(
            embed,
            "Server owner",
            f"<@{guild.owner_id}>",
            inline=True,
        )
        self._antinuke_field(embed, bundle)
        self._automod_field(embed, bundle)
        self._antiraid_field(embed, guild, bundle)
        await self._containment_field(embed, guild, bundle)
        self._role_hierarchy_field(embed, guild)
        self._access_field(embed, bundle)
        self._logging_field(embed, guild, bundle)
        EmbedFactory.add_field(
            embed,
            "Configure",
            f"`{prefix}antinuke` · `{prefix}automod` · `{prefix}antiraid` · `{prefix}config` · "
            f"`{prefix}whitelist` · `{prefix}access` · `{prefix}help`",
            inline=False,
        )
        embed.timestamp = discord.utils.utcnow()
        return embed

    # ------------------------------------------------------------------ command
    @commands.hybrid_command(
        name="security",
        aliases=["dashboard"],
        description="Show the live security dashboard for this server.",
        with_app_command=True,
    )
    @commands.guild_only()
    async def security(self, ctx: commands.Context) -> None:
        """Displays a consolidated, real-time overview of every protection module."""
        bundle, _ = await self.check_access(ctx, "security")
        guild = ctx.guild
        assert guild is not None
        embed = await self._build_embed(guild, bundle)
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(DashboardCommands(bot))
