"""Server configuration: view, prefix, colour, logs, owner DMs, bypass, reset."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.constants import BRAND_COLOR, DEFAULT_PREFIX
from vigil.core.defaults import ANTINUKE_KEYS, AUTOMOD_FILTER_NAMES
from vigil.core.duration import color_to_hex, format_duration, parse_color
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import ValidationError
from vigil.security.jail import JAIL_ROLE_NAME
from vigil.security.mute import MUTE_ROLE_NAME
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot

BYPASS_FEATURES: dict[str, str | None] = {
    "above_bot": "bypass_above_bot",
    "abovebot": "bypass_above_bot",
    "above": "bypass_above_bot",
    "administrators": "bypass_administrators",
    "administrator": "bypass_administrators",
    "admins": "bypass_administrators",
    "admin": "bypass_administrators",
    "whitelist": "bypass_whitelist",
    "wl": "bypass_whitelist",
    "all": None,
}
BYPASS_LABELS: dict[str, str] = {
    "bypass_above_bot": "Above-bot roles",
    "bypass_administrators": "Administrators",
    "bypass_whitelist": "Whitelist",
}

def _on_off(flag: bool) -> str:
    return "✅ Enabled" if flag else "🚫 Disabled"


def _channel_text(guild: discord.Guild, channel_id: int | None) -> str:
    if not channel_id:
        return "Not set"
    channel = guild.get_channel(channel_id)
    if channel is None or not hasattr(channel, "name"):
        return f"`{channel_id}` (channel not found)"
    return f"<#{channel_id}> (#{channel.name})"


def _resolve_feature(raw: str, table: dict[str, str | None], label: str) -> tuple[str | None, str]:
    clean = " ".join((raw or "").strip().lower().replace("-", "_").split())
    clean = clean.replace(" ", "_")
    if clean not in table:
        options = sorted({key.replace("_", "-") for key in table if key != "all"})
        raise ValidationError(f"Unknown {label} option `{raw}`. Valid options: {', '.join(options)}, all.")
    column = table[clean]
    return column, ("all" if column is None else clean.replace("_", "-"))


class ConfigCommands(VigilCog):
    """Everything configurable per server lives behind the ``config`` group."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    # ------------------------------------------------------------------ builders
    def _overview_embed(self, guild: discord.Guild, bundle: GuildBundle) -> discord.Embed:
        settings = bundle.settings
        prefix = settings.prefix
        antinuke_on = sum(bundle.actions[key].enabled for key in ANTINUKE_KEYS)
        automod_on = sum(bundle.actions[f"filter_{name}"].enabled for name in AUTOMOD_FILTER_NAMES)
        raid = settings.antiraid

        embed = EmbedFactory.base(
            f"Server Configuration · {guild.name}",
            f"Prefix `{prefix}` · Theme `{color_to_hex(settings.theme_color)}`",
            color=settings.theme_color,
        )
        if guild.icon is not None:
            embed.set_thumbnail(url=guild.icon.url)

        def status(enabled: bool) -> str:
            return "On" if enabled else "Off"

        raid_status = "Raid mode active" if self.bot.antiraid.is_raid_active(guild.id) else status(raid.enabled)
        if raid.enabled:
            raid_status += f" · {raid.join_threshold} joins in {format_duration(raid.join_window_seconds)}"
        EmbedFactory.add_field(
            embed, "Protection",
            f"**Anti-Nuke** · {antinuke_on}/{len(ANTINUKE_KEYS)} policies enabled\n"
            f"**AutoMod** · {automod_on}/{len(AUTOMOD_FILTER_NAMES)} filters enabled\n"
            f"**Anti-Raid** · {raid_status}",
            inline=False,
        )

        moderation_log = _channel_text(guild, settings.effective_mod_log_id())
        if settings.log_channel_id and not settings.mod_log_channel_id:
            moderation_log += " (same as security)"
        EmbedFactory.add_field(
            embed, "Logs and alerts",
            f"**Security log** · {_channel_text(guild, settings.log_channel_id)}\n"
            f"**Moderation log** · {moderation_log}\n"
            f"**Owner action DMs** · {status(settings.dm_owner_on_actions)}",
            inline=False,
        )

        jail_role = f"<@&{settings.jail_role_id}>" if settings.jail_role_id else f"Automatic (`{JAIL_ROLE_NAME}`)"
        mute_role = f"<@&{settings.mute_role_id}>" if settings.mute_role_id else f"Automatic (`{MUTE_ROLE_NAME}`)"
        jail_channel = _channel_text(guild, settings.jail_channel_id)
        EmbedFactory.add_field(
            embed, "Moderation roles",
            f"**Jail role** · {jail_role}\n"
            f"**Jail channel (optional)** · {jail_channel}\n"
            f"**Mute role** · {mute_role}",
            inline=False,
        )

        disabled = sorted(key for key, enabled in bundle.command_enabled.items() if not enabled)
        disabled_text = ", ".join(f"`{key}`" for key in disabled[:8])
        if len(disabled) > 8:
            disabled_text += f" and {len(disabled) - 8} more"
        bypass = ", ".join(label for key, label in BYPASS_LABELS.items() if getattr(settings, key))
        unlimited = sum(grant.unlimited for grant in bundle.grants)
        EmbedFactory.add_field(
            embed, "Command access",
            f"**Whitelist** · {len(bundle.whitelist.get('user', ()))} users, "
            f"{len(bundle.whitelist.get('role', ()))} roles, {len(bundle.whitelist.get('bot', ()))} bots\n"
            f"**Grants** · {len(bundle.grants) - unlimited} limited, {unlimited} unlimited\n"
            f"**Disabled commands** · {disabled_text or 'None'}\n"
            f"**Default bypass** · {bypass or 'None'}",
            inline=False,
        )
        return embed

    @staticmethod
    def _logs_embed(guild: discord.Guild, bundle: GuildBundle) -> discord.Embed:
        settings = bundle.settings
        embed = EmbedFactory.base(
            "📝 Log Channels",
            "Security modules (anti-nuke, AutoMod, anti-raid, jail, lockdown) log to the "
            "security channel. Moderation commands log to the moderation channel.\n"
            "If no moderation channel is set, moderation logs fall back to the security channel.",
            color=settings.theme_color,
        )
        EmbedFactory.add_field(embed, "Security Log", _channel_text(guild, settings.log_channel_id))
        EmbedFactory.add_field(
            embed,
            "Moderation Log",
            _channel_text(guild, settings.mod_log_channel_id)
            + ("\n⚠️ Not set — currently using the security log." if not settings.mod_log_channel_id else ""),
        )
        EmbedFactory.add_field(
            embed,
            "Effective Moderation Log",
            _channel_text(guild, settings.effective_mod_log_id()),
        )
        return embed

    def _require_sendable(self, channel: discord.TextChannel, guild: discord.Guild, label: str) -> None:
        me = guild.me
        if me is None:
            raise ValidationError("I could not resolve my own member in this server.")
        perms = channel.permissions_for(me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            raise ValidationError(
                f"I cannot post embeds in {channel.mention} ({label} log). I need **View Channel**, "
                "**Send Messages** and **Embed Links** there. Choose another channel or update my permissions."
            )

    # -------------------------------------------------------------------- group
    @commands.hybrid_group(
        name="config",
        description="View or change this server's security configuration.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def config(self, ctx: commands.Context) -> None:
        """Root of the configuration group. Bare invocation shows the overview."""
        bundle, _ = await self.check_access(ctx, "config")
        if ctx.invoked_subcommand is not None:
            return
        embed = self._overview_embed(ctx.guild, bundle)
        await self.respond(ctx, embed, ephemeral=True)

    @config.command(name="view", description="Show the full server configuration overview.")
    @commands.guild_only()
    async def config_view(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        embed = self._overview_embed(ctx.guild, bundle)
        await self.respond(ctx, embed, ephemeral=True)

    # ------------------------------------------------------------------- prefix
    @config.command(name="prefix", description="Show or change the server's command prefix.")
    @commands.guild_only()
    @app_commands.describe(new_prefix="New prefix (1–5 characters, no spaces). Omit to see the current prefix.")
    async def config_prefix(self, ctx: commands.Context, new_prefix: str | None = None) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        if new_prefix is None:
            embed = EmbedFactory.base(
                "🔤 Command Prefix",
                f"The current prefix is `{bundle.settings.prefix}`.\n\n"
                f"Examples: `{bundle.settings.prefix}help`, `{bundle.settings.prefix}ban @user spamming`.\n"
                f"Change it with `{bundle.settings.prefix}config prefix !` (1–5 characters, no spaces). "
                "Mentioning the bot always works as a prefix.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        value = new_prefix.strip()
        if not value or len(value) > 5 or any(ch.isspace() for ch in value):
            raise ValidationError(
                "The prefix must be 1 to 5 characters long and contain no spaces. "
                "Examples: `!`, `?`, `vigil ` is invalid, `vigil` is valid."
            )
        bundle = await self.bot.config.update_settings(guild.id, prefix=value)
        embed = EmbedFactory.base(
            "✅ Prefix Updated",
            f"New server prefix: `{value}`\n\n"
            f"Try `{value}help` or `{value}config view`. Slash commands are unchanged.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # -------------------------------------------------------------------- color
    @config.command(name="color", description="Show or change the embed theme colour (hex).")
    @commands.guild_only()
    @app_commands.describe(value="Hex colour such as #FFD700. Omit to see the current colour.")
    async def config_color(self, ctx: commands.Context, value: str | None = None) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        if value is None:
            embed = EmbedFactory.base(
                "🎨 Theme Colour",
                f"The current theme colour is `{color_to_hex(bundle.settings.theme_color)}`.\n"
                f"Change it with `{bundle.settings.prefix}config color #FFD700`.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        colour = parse_color(value)
        bundle = await self.bot.config.update_settings(guild.id, theme_color=colour)
        embed = EmbedFactory.base(
            "✅ Theme Colour Updated",
            f"All bot embeds in this server now use `{color_to_hex(colour)}`.\n"
            f"Default theme colour is `{color_to_hex(BRAND_COLOR)}`.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # --------------------------------------------------- jail / mute selection
    @staticmethod
    def _role_text(guild: discord.Guild, role_id: int | None) -> str:
        if not role_id:
            return "Not selected"
        role = guild.get_role(role_id)
        return role.mention if role is not None else f"`{role_id}` (role not found)"

    @staticmethod
    def _check_selectable_role(
        guild: discord.Guild, role: discord.Role, label: str, *,
        other_role_id: int | None = None, other_label: str = "",
    ) -> None:
        if role.id == guild.id:
            raise ValidationError(f"The @everyone role cannot be used as the {label}.")
        if getattr(role, "managed", False):
            raise ValidationError(f"Managed/integration roles cannot be used as the {label}.")
        if other_role_id is not None and role.id == other_role_id:
            raise ValidationError(
                f"That role is already selected as the {other_label}. Choose a different role for the {label}."
            )
        me = guild.me
        if me is not None and role.position >= me.top_role.position:
            raise ValidationError(
                f"{role.mention} is at or above the bot's highest role. Move the bot's role to the top in "
                f"**Server Settings → Roles** so it sits above the {label}, then select it again."
            )

    @config.command(
        name="jailrole",
        description="Select an existing jail role (or clear it so one is auto-created/adopted on first use).",
    )
    @commands.guild_only()
    @app_commands.describe(
        role="Existing role to use as the jail role. Omit to view the current selection.",
        reset="Clear the selection and fall back to auto-create/adopt on first use.",
    )
    async def config_jailrole(
        self, ctx: commands.Context, role: discord.Role | None = None, reset: bool = False
    ) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        settings = bundle.settings
        if role is None and not reset:
            channel_text = (
                _channel_text(guild, settings.jail_channel_id) if settings.jail_channel_id
                else "Not set (optional)"
            )
            embed = EmbedFactory.base(
                "⛓️ Jail Role",
                f"Current jail role: {self._role_text(guild, settings.jail_role_id)}\n"
                f"Jail channel: {channel_text}\n\n"
                f"Select an existing role with `{settings.prefix}config jailrole @Role`. "
                f"When unset or missing, the next jail adopts a role named `{JAIL_ROLE_NAME}` or creates it below the bot's role.\n"
                "Discord requires the jail role to sit below the bot's role — move the bot's role to the top in "
                "**Server Settings → Roles** so jail works on every role.",
                color=settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        if reset:
            bundle = await self.bot.config.update_settings(guild.id, jail_role_id=None)
            embed = EmbedFactory.base(
                "🧹 Jail Role Selection Cleared",
                "The jail role selection was cleared. On the next jail I adopt an existing role named "
                f"`{JAIL_ROLE_NAME}` or create one below my role.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        assert role is not None
        self._check_selectable_role(
            guild, role, "jail role", other_role_id=settings.mute_role_id, other_label="mute role"
        )
        bundle = await self.bot.config.update_settings(guild.id, jail_role_id=role.id)
        await self.bot.jail.apply_selected_role(guild, role)
        channel_note = (
            "The jail role can view, send and read in the selected jail channel, and is denied "
            "**View Channel** in every other channel."
            if bundle.settings.jail_channel_id
            else "Jailed members are isolated from all channels. A jail channel is optional."
        )
        embed = EmbedFactory.base(
            "✅ Jail Role Selected",
            f"Jail role: {role.mention}\n{channel_note}\n"
            "Keep this role below the bot's role; if it ends up above, move the bot's role to the top in "
            "**Server Settings → Roles**.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @config.command(
        name="muterole",
        description="Select an existing mute role (or clear it so one is auto-created/adopted on first use).",
    )
    @commands.guild_only()
    @app_commands.describe(
        role="Existing role to use as the mute role. Omit to view the current selection.",
        reset="Clear the selection and fall back to auto-create/adopt on first use.",
    )
    async def config_muterole(
        self, ctx: commands.Context, role: discord.Role | None = None, reset: bool = False
    ) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        settings = bundle.settings
        if role is None and not reset:
            embed = EmbedFactory.base(
                "🔇 Mute Role",
                f"Current mute role: {self._role_text(guild, settings.mute_role_id)}\n\n"
                f"Select an existing role with `{settings.prefix}config muterole @Role`. "
                f"When unset or missing, the next mute adopts a role named `{MUTE_ROLE_NAME}` or creates it below the bot's role.\n"
                "Discord requires the mute role to sit below the bot's role — move the bot's role to the top in "
                "**Server Settings → Roles**.",
                color=settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        if reset:
            bundle = await self.bot.config.update_settings(guild.id, mute_role_id=None)
            embed = EmbedFactory.base(
                "🧹 Mute Role Selection Cleared",
                "The mute role selection was cleared. On the next mute I adopt an existing role named "
                f"`{MUTE_ROLE_NAME}` or create one below my role.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        assert role is not None
        self._check_selectable_role(
            guild, role, "mute role", other_role_id=settings.jail_role_id, other_label="jail role"
        )
        bundle = await self.bot.config.update_settings(guild.id, mute_role_id=role.id)
        await self.bot.mute.apply_selected_role(guild, role)
        embed = EmbedFactory.base(
            "✅ Mute Role Selected",
            f"Mute role: {role.mention}\n"
            "Sending messages, threads, reactions, speaking and streaming are now denied for this role in "
            "every channel; channels created later are covered automatically.\n"
            "Keep this role below the bot's role; if it ends up above, move the bot's role to the top in "
            "**Server Settings → Roles**.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @config.command(
        name="jailchannel",
        description="Optionally select an existing text channel for jailed members (never auto-created).",
    )
    @commands.guild_only()
    @app_commands.describe(
        channel="Existing text channel where jailed members are isolated. Omit to view the current selection.",
        reset="Clear the selection; jail keeps working without a jail channel.",
    )
    async def config_jailchannel(
        self, ctx: commands.Context, channel: discord.TextChannel | None = None, reset: bool = False
    ) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        settings = bundle.settings
        if channel is None and not reset:
            current = (
                _channel_text(guild, settings.jail_channel_id) if settings.jail_channel_id
                else "Not set (optional)"
            )
            embed = EmbedFactory.base(
                "⛓️ Jail Channel",
                f"Current jail channel: {current}\n\n"
                "Jail works with no channel selected. Jailed members are isolated from all channels by default.\n\n"
                f"To give jailed members a place to chat, run `{settings.prefix}config jailchannel #channel`. "
                f"Clear it with `{settings.prefix}config jailchannel true` or the slash command's `reset` option.",
                color=settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        if reset:
            await ctx.defer(ephemeral=True)
            await self.bot.jail.apply_selected_channel(guild, None)
            embed = EmbedFactory.base(
                "🧹 Jail Channel Selection Cleared",
                "Jail remains available. Jailed members now have no dedicated channel.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        assert channel is not None
        if getattr(channel.guild, "id", guild.id) != guild.id:
            raise ValidationError("Choose a text channel from this server.")
        await ctx.defer(ephemeral=True)
        applied = await self.bot.jail.apply_selected_channel(guild, channel)
        role_note = (
            "Jailed members can see and chat here. This channel is hidden from @everyone."
            if applied
            else "No jail role exists yet; access rules are applied when the first jail creates or adopts "
                 f"`{JAIL_ROLE_NAME}`."
        )
        embed = EmbedFactory.base(
            "✅ Jail Channel Selected",
            f"Jail channel: {channel.mention}\n"
            f"{role_note}\n"
            "If the channel is deleted, jail continues without a dedicated channel.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # --------------------------------------------------------------------- logs
    @config.group(
        name="logs",
        description="View or configure the security and moderation log channels.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def logs_group(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        if ctx.invoked_subcommand is not None:
            return
        await self.respond(ctx, self._logs_embed(ctx.guild, bundle), ephemeral=True)

    @logs_group.command(name="view", description="Show the configured log channels.")
    @commands.guild_only()
    async def logs_view(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        await self.respond(ctx, self._logs_embed(ctx.guild, bundle), ephemeral=True)

    @logs_group.command(name="security", description="Set the security log channel (anti-nuke, AutoMod, raids, jail).")
    @commands.guild_only()
    @app_commands.describe(channel="Text channel that receives security logs.")
    async def logs_security(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        self._require_sendable(channel, guild, "security")
        bundle = await self.bot.config.update_settings(guild.id, log_channel_id=channel.id)
        embed = EmbedFactory.base(
            "✅ Security Log Updated",
            f"Security logs will be sent to {channel.mention}.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @logs_group.command(name="moderation", description="Set the moderation log channel (falls back to the security log if unset).")
    @commands.guild_only()
    @app_commands.describe(channel="Text channel that receives moderation logs.")
    async def logs_moderation(self, ctx: commands.Context, channel: discord.TextChannel) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        self._require_sendable(channel, guild, "moderation")
        bundle = await self.bot.config.update_settings(guild.id, mod_log_channel_id=channel.id)
        embed = EmbedFactory.base(
            "✅ Moderation Log Updated",
            f"Moderation logs will be sent to {channel.mention}.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @logs_group.command(name="clear", description="Clear one or both log channels.")
    @commands.guild_only()
    @app_commands.choices(target=[app_commands.Choice(name=value.title(), value=value) for value in ("security", "moderation", "all")])
    @app_commands.describe(target="Which log channel to clear: security, moderation or all.")
    async def logs_clear(self, ctx: commands.Context, target: str) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        choice = target.strip().lower()
        if choice in {"security", "sec"}:
            bundle = await self.bot.config.update_settings(guild.id, log_channel_id=None)
            cleared = "security log"
        elif choice in {"moderation", "mod"}:
            bundle = await self.bot.config.update_settings(guild.id, mod_log_channel_id=None)
            cleared = "moderation log"
        elif choice in {"all", "both"}:
            bundle = await self.bot.config.update_settings(
                guild.id, log_channel_id=None, mod_log_channel_id=None
            )
            cleared = "security and moderation logs"
        else:
            raise ValidationError("Choose `security`, `moderation` or `all`.")
        embed = EmbedFactory.base(
            "🧹 Log Channels Cleared",
            f"Cleared the **{cleared}**.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # ------------------------------------------------------------------ dmowner
    @config.command(name="dmowner", description="Toggle whether the server owner receives a DM for moderation and security actions.")
    @commands.guild_only()
    @app_commands.describe(enabled="Turn owner DMs for actions on or off. Omit to view.")
    async def config_dmowner(self, ctx: commands.Context, enabled: bool | None = None) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        if enabled is None:
            embed = EmbedFactory.base(
                "📬 Owner Action DMs",
                f"Owner action DMs (`config dmowner`) are currently **{_on_off(bundle.settings.dm_owner_on_actions)}**.\n\n"
                "**Always sent to the server owner (cannot be turned off):**\n"
                "• Welcome DM when the bot is added or restored\n"
                "• Raid-detection alerts (`antiraid`)\n\n"
                "**Sent only while owner action DMs are On:** every other moderation and security alert, including anti-nuke, anti-bot, AutoMod punishments, raid-mode suspicious-account screening, ban/kick/jail/mute/unmute/timeout/warn and lockdown actions.\n\n"
                "**Member DMs:** only `warn` sends a best-effort warning DM to the warned member (skipped when their DMs are closed). Jailed, muted, kicked and banned members receive no DM; jail posts a notice in the selected jail channel instead.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        bundle = await self.bot.config.update_settings(guild.id, dm_owner_on_actions=enabled)
        embed = EmbedFactory.base(
            "✅ Owner Action DMs Updated",
            f"Owner DMs for moderation and security actions are now **{_on_off(enabled)}**.\n"
            "Welcome, raid-detection alerts are always DMed to the server owner.\n"
            "Member DMs are unchanged: only `warn` sends a best-effort warning DM.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # ------------------------------------------------------------------- bypass
    def _bypass_embed(self, bundle: GuildBundle) -> discord.Embed:
        settings = bundle.settings
        strict = not (settings.bypass_above_bot or settings.bypass_administrators or settings.bypass_whitelist)
        lines = []
        for key, label in BYPASS_LABELS.items():
            lines.append(f"**{label}** (`{key.removeprefix('bypass_')}`): {_on_off(getattr(settings, key))}")
        embed = EmbedFactory.base(
            "🔓 Default Bypass Settings",
            "\n".join(lines)
            + "\n\n**What bypass does:** bypassed members are exempt from anti-nuke, anti-bot and AutoMod, and can "
            "use every command (unless a command is disabled).\n"
            "**Strict mode** turns all three off: only the server owner and explicit per-command "
            "grants can use commands, and only hard-immune members are exempt from automation.\n"
            "Use `config bypass <above-bot|administrators|whitelist|all> <on|off>` to change this.",
            color=settings.theme_color,
        )
        if strict:
            EmbedFactory.add_field(embed, "Mode", "🚨 **Strict mode is active**")
        return embed

    @config.command(name="bypass", description="View or change default bypass groups (above-bot roles, administrators, whitelist).")
    @commands.guild_only()
    @app_commands.choices(feature=[
        app_commands.Choice(name=value.replace("-", " ").title(), value=value)
        for value in ("above-bot", "administrators", "whitelist", "all")
    ])
    @app_commands.describe(
        feature="above-bot, administrators, whitelist, or all.",
        enabled="Turn the group bypass on or off. Omit to view the current value.",
    )
    async def config_bypass(
        self, ctx: commands.Context, feature: str | None = None, enabled: bool | None = None
    ) -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        if feature is None:
            await self.respond(ctx, self._bypass_embed(bundle), ephemeral=True)
            return
        column, label = _resolve_feature(feature, BYPASS_FEATURES, "bypass")
        if enabled is None:
            if column is None:
                await self.respond(ctx, self._bypass_embed(bundle), ephemeral=True)
                return
            embed = EmbedFactory.base(
                "🔓 Default Bypass",
                f"**{BYPASS_LABELS[column]}** bypass is currently **{_on_off(getattr(bundle.settings, column))}**.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        if column is None:
            bundle = await self.bot.config.update_settings(
                guild.id,
                bypass_above_bot=enabled,
                bypass_administrators=enabled,
                bypass_whitelist=enabled,
            )
            changed = "All default bypass groups"
        else:
            bundle = await self.bot.config.update_settings(guild.id, **{column: enabled})
            changed = f"**{BYPASS_LABELS[column]}** bypass"
        note = ""
        if not any(
            (bundle.settings.bypass_above_bot, bundle.settings.bypass_administrators, bundle.settings.bypass_whitelist)
        ):
            note = "\n🚨 All default bypass groups are now off — **strict mode** is active."
        embed = EmbedFactory.base(
            "✅ Default Bypass Updated",
            f"{changed} is now **{_on_off(enabled)}**.{note}",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # -------------------------------------------------------------------- reset
    @config.command(name="reset", description="Reset every setting, policy, whitelist entry and access grant for this server.")
    @commands.guild_only()
    @app_commands.describe(confirmation="Type `confirm` to reset the entire server configuration to defaults.")
    async def config_reset(self, ctx: commands.Context, confirmation: str = "") -> None:
        bundle, _ = await self.check_access(ctx, "config")
        guild = ctx.guild
        assert guild is not None
        if confirmation.strip().lower() != "confirm":
            embed = EmbedFactory.warning(
                "⚠️ Reset Server Configuration?",
                f"This resets the prefix (back to `{DEFAULT_PREFIX}` or the bot default), theme colour, log channels, "
                "jail and mute settings, owner DM setting, bypass flags, all anti-nuke and "
                "AutoMod policies, anti-raid settings, the whitelist and every access grant.\n"
                "Moderation cases, warnings, jail records, mute records, lockdown snapshots are **not** deleted.\n\n"
                f"Run `{bundle.settings.prefix}config reset confirm` to proceed.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        bundle = await self.bot.config.reset_guild_settings(guild.id)
        embed = EmbedFactory.base(
            "✅ Server Configuration Reset",
            f"All settings for **{guild.name}** were restored to defaults.\n"
            f"Prefix: `{bundle.settings.prefix}` · Theme: `{color_to_hex(bundle.settings.theme_color)}`\n"
            "Cases, warnings, jail records, mute records and lockdown snapshots were kept.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(ConfigCommands(bot))
