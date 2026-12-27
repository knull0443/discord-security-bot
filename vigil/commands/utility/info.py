"""Utility commands: ping, invite, botinfo, userinfo and serverinfo."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.commands.targets import UserTarget
from vigil.constants import BRAND_TAGLINE, VERSION
from vigil.core.defaults import ANTINUKE_KEYS, AUTOMOD_FILTER_NAMES, filter_key
from vigil.core.embeds import EmbedFactory, truncate
from vigil.core.errors import ValidationError

if TYPE_CHECKING:
    from vigil.bot import VigilBot

INVITE_PERMISSIONS = discord.Permissions(administrator=True)


def invite_link(application_id: int) -> str:
    """OAuth2 invite URL requesting Administrator for the bot."""
    return discord.utils.oauth_url(
        int(application_id), permissions=INVITE_PERMISSIONS, scopes=("bot", "applications.commands")
    )


def invite_button(bot: "VigilBot") -> discord.ui.Button | None:
    app_id = bot.application_id or getattr(bot.user, "id", None)
    if app_id is None:
        return None
    return discord.ui.Button(label="Click here", url=invite_link(app_id), emoji="➕")


def botinfo_view(bot: "VigilBot") -> discord.ui.View:
    """Show the bot's installation button."""
    view: discord.ui.View = discord.ui.View(timeout=None)
    install = invite_button(bot)
    if install is not None:
        view.add_item(install)
    return view


def format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)


def _when(dt: datetime | None) -> str:
    if dt is None:
        return "Unknown"
    return f"{discord.utils.format_dt(dt, 'D')} ({discord.utils.format_dt(dt, 'R')})"


def _when_timestamp(timestamp: int | None) -> str:
    if timestamp is None:
        return "Unknown"
    return _when(datetime.fromtimestamp(int(timestamp), tz=timezone.utc))


class InfoCog(VigilCog):
    """Ping, bot information and member/server lookups."""

    @commands.hybrid_command(name="ping", description="Show bot latency and database response time.", with_app_command=True)
    @commands.guild_only()
    async def ping(self, ctx: commands.Context) -> None:
        """Measures WebSocket heartbeat latency and the SQLite round-trip time."""
        bundle, _ = await self.check_access(ctx, "ping")
        started = time.perf_counter()
        try:
            await self.bot.db.scalar("SELECT 1")
            db_status = "Connected"
        except Exception:
            db_status = "Unavailable"
        db_ms = (time.perf_counter() - started) * 1000
        ws_ms = self.bot.latency * 1000
        embed = EmbedFactory.base("🏓 Pong", color=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "WebSocket", f"**{ws_ms:.1f} ms**")
        EmbedFactory.add_field(embed, "Database", f"**{db_ms:.2f} ms** · {db_status}")
        EmbedFactory.add_field(embed, "Uptime", format_uptime(time.time() - self.bot.start_time))
        await self.respond(ctx, embed, ephemeral=True)

    @commands.hybrid_command(name="invite", description="Add this bot to a Discord server.", with_app_command=True)
    @commands.guild_only()
    async def invite(self, ctx: commands.Context) -> None:
        await self.check_access(ctx, "invite")
        button = invite_button(self.bot)
        if button is None:
            raise ValidationError("The invite is currently unavailable.")
        view = discord.ui.View(timeout=None)
        view.add_item(button)
        await ctx.send("🔗 **Bot Invite Link:**", ephemeral=True, view=view)

    @commands.hybrid_command(name="botinfo", description="Show bot information and the installation link.", with_app_command=True)
    @commands.guild_only()
    async def botinfo(self, ctx: commands.Context) -> None:
        """Shows protection features, server count and links."""
        bundle, _ = await self.check_access(ctx, "botinfo")
        prefix = bundle.settings.prefix
        embed = EmbedFactory.base(
            f"🛡️ {self.bot.brand_name}",
            f"{BRAND_TAGLINE}\n\n"
            f"Use `/help` or `{prefix}help` to browse commands. "
            f"Use `/security` for this server's protection status.",
            color=bundle.settings.theme_color,
        )
        if self.bot.user is not None:
            embed.set_thumbnail(url=self.bot.user.display_avatar.url)
        EmbedFactory.add_field(embed, "Servers", f"**{len(self.bot.active_guilds)}**")
        EmbedFactory.add_field(embed, "Version", f"`v{VERSION}`")
        EmbedFactory.add_field(
            embed,
            "Protection Modules",
            "**Prevention** · Anti-Nuke, Anti-Bot, Anti-Raid and AutoMod\n"
            "**Moderation** · Jail, mute, warnings, lockdown and cases",
            inline=False,
        )
        await self.respond(ctx, embed, ephemeral=True, view=botinfo_view(self.bot))

    @commands.hybrid_command(
        name="userinfo", aliases=["whois"], description="Show account, membership and moderation details for a user.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(user="User to inspect: mention, raw ID or username (defaults to you).")
    async def userinfo(self, ctx: commands.Context, user: UserTarget | None = None) -> None:
        """Shows account creation, server join date, roles, timeout, warnings, jail and mute status."""
        bundle, _ = await self.check_access(ctx, "userinfo")
        guild = ctx.guild
        assert guild is not None
        target = user or ctx.author
        member = target if isinstance(target, discord.Member) else guild.get_member(target.id)
        embed = EmbedFactory.base(
            f"👤 {target}", description=f"`{target.id}`", color=bundle.settings.theme_color
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        EmbedFactory.add_field(embed, "Account Created", _when(target.created_at))
        if member is not None:
            EmbedFactory.add_field(embed, "Joined Server", _when(member.joined_at))
            EmbedFactory.add_field(embed, "Nickname", member.nick or "—")
            EmbedFactory.add_field(embed, "Top Role", member.top_role.mention)
            EmbedFactory.add_field(embed, "Account Type", "Bot" if member.bot else "Human")
            if member.timed_out_until is not None and member.timed_out_until > discord.utils.utcnow():
                timeout_text = f"Until {discord.utils.format_dt(member.timed_out_until, 'f')} ({discord.utils.format_dt(member.timed_out_until, 'R')})"
            else:
                timeout_text = "Not timed out"
            EmbedFactory.add_field(embed, "Timeout", timeout_text)
            roles = [role.mention for role in reversed(member.roles) if role.id != guild.id]
            EmbedFactory.add_field(
                embed, f"Roles ({len(roles)})", truncate(", ".join(roles), 1000) or "None"
            )
        else:
            EmbedFactory.add_field(embed, "Membership", "Not a member of this server")

        warnings = await self.bot.moderation_repo.count_warnings(guild.id, target.id)
        jail_record = await self.bot.jail_repo.get(guild.id, target.id)
        if jail_record is not None:
            expiry = (
                f"until {_when_timestamp(jail_record.expires_at)}"
                if jail_record.expires_at
                else "indefinitely"
            )
            jail_text = f"Jailed {expiry} · {len(jail_record.role_ids)} saved role(s)"
        else:
            jail_text = "Not jailed"
        mute_record = await self.bot.mute_repo.get(guild.id, target.id)
        if mute_record is not None:
            mute_expiry = (
                f"until {_when_timestamp(mute_record.expires_at)}"
                if mute_record.expires_at
                else "indefinitely"
            )
            mute_text = f"Muted {mute_expiry}"
        else:
            mute_text = "Not muted"
        EmbedFactory.add_field(embed, "Warnings", f"**{warnings}**")
        EmbedFactory.add_field(embed, "Jail Status", jail_text)
        EmbedFactory.add_field(embed, "Mute Status", mute_text)
        await self.respond(ctx, embed)

    @commands.hybrid_command(
        name="serverinfo", description="Show server statistics and the current security configuration summary.",
        with_app_command=True,
    )
    @commands.guild_only()
    async def serverinfo(self, ctx: commands.Context) -> None:
        """Summarizes the server and its Vigil configuration (policies, logs, jail and access)."""
        bundle, _ = await self.check_access(ctx, "serverinfo")
        guild = ctx.guild
        assert guild is not None
        settings = bundle.settings
        humans = sum(1 for member in guild.members if not member.bot)
        bots = sum(1 for member in guild.members if member.bot)
        text_channels = len(guild.text_channels)
        voice_channels = len(guild.voice_channels)
        categories = len(guild.categories)

        antinuke_on = sum(1 for key in ANTINUKE_KEYS if bundle.actions[key].enabled)
        automod_on = sum(
            1 for name in AUTOMOD_FILTER_NAMES if bundle.actions[filter_key(name)].enabled
        )
        jail_count = len(await self.bot.jail_repo.list_guild(guild.id))
        muted_count = len(await self.bot.mute_repo.list_guild(guild.id))
        lockdown_count = len(await self.bot.lockdown_repo.list_guild(guild.id))

        embed = EmbedFactory.base(f"🏰 {guild.name}", color=settings.theme_color)
        if guild.icon is not None:
            embed.set_thumbnail(url=guild.icon.url)
        EmbedFactory.add_field(embed, "Owner", f"<@{guild.owner_id}>\n`{guild.owner_id}`")
        EmbedFactory.add_field(embed, "Server ID", f"`{guild.id}`")
        EmbedFactory.add_field(embed, "Created", _when(guild.created_at))
        EmbedFactory.add_field(embed, "Members", f"**{guild.member_count or len(guild.members):,}**\n{humans:,} humans · {bots:,} bots")
        EmbedFactory.add_field(embed, "Channels", f"{text_channels} text · {voice_channels} voice\n{categories} categories")
        EmbedFactory.add_field(embed, "Roles", f"**{len(guild.roles)}**")
        EmbedFactory.add_field(embed, "Boosts", f"Level **{guild.premium_tier}** · {guild.premium_subscription_count or 0} boost(s)")
        EmbedFactory.add_field(embed, "Verification", str(guild.verification_level).replace("_", " ").title())
        EmbedFactory.add_field(embed, "Prefix", f"`{settings.prefix}`")
        EmbedFactory.add_field(
            embed,
            "Protection",
            f"Anti-Nuke: **{antinuke_on}/{len(ANTINUKE_KEYS)}** active\n"
            f"AutoMod: **{automod_on}/{len(AUTOMOD_FILTER_NAMES)}** active\n"
            f"Anti-Raid: **{'On' if settings.antiraid.enabled else 'Off'}**"
            + (f" · Raid mode **ACTIVE**" if self.bot.antiraid.is_raid_active(guild.id) else "")
            + f"\nJailed: **{jail_count}** · Muted: **{muted_count}** · Locked channels: **{lockdown_count}**",
            inline=False,
        )
        EmbedFactory.add_field(
            embed,
            "Logging",
            f"Security log: {f'<#{settings.log_channel_id}>' if settings.log_channel_id else 'Not set'}\n"
            f"Moderation log: {f'<#{settings.effective_mod_log_id()}>' if settings.effective_mod_log_id() else 'Not set'}"
            + (" (fallback to security log)" if settings.log_channel_id and not settings.mod_log_channel_id else ""),
            inline=False,
        )
        await self.respond(ctx, embed)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(InfoCog(bot))
