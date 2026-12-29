"""Member and audit-tracked guild events feeding the security services."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import discord

from vigil.core.defaults import ANTINUKE_KEYS
from discord.ext import commands

from vigil.core.embeds import EmbedFactory
from vigil.security.jail import JAIL_ROLE_NAME

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.events.guild")


def _timestamp(value: int | None) -> str:
    if value is None:
        return "Unknown"
    moment = datetime.fromtimestamp(int(value), tz=timezone.utc)
    return f"{discord.utils.format_dt(moment, 'f')} ({discord.utils.format_dt(moment, 'R')})"


class GuildEvents(commands.Cog):
    """Handles joins, leaves (kick detection) and destructive guild actions."""

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    # ------------------------------------------------------------------ joins
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        if not self.bot.is_active_guild(guild.id):
            return
        if self.bot.user is None:
            return
        try:
            if member.bot:
                await self.bot.antibot.handle_bot_join(member)
                return

            remains = await self.bot.antiraid.handle_member_join(member)
            if not remains:
                return

            record = await self.bot.jail_repo.get(guild.id, member.id)
            if record is not None:
                reapplied = await self.bot.jail.reapply_on_rejoin(guild, member)
                if reapplied:
                    bundle = await self.bot.config.get(guild.id)
                    embed = EmbedFactory.log(
                        "⛓️ Jail • Sentence Reapplied on Rejoin", theme=bundle.settings.theme_color
                    )
                    EmbedFactory.add_field(embed, "Member", f"{member.mention}\n`{member.id}`")
                    EmbedFactory.add_field(
                        embed, "Reason", record.reason or "No reason recorded", inline=False
                    )
                    EmbedFactory.add_field(
                        embed,
                        "Expires",
                        _timestamp(record.expires_at) if record.expires_at else "Indefinite",
                    )
                    EmbedFactory.add_field(
                        embed,
                        "Outcome",
                        f"{JAIL_ROLE_NAME} role re-applied and previous roles kept on record for unjail.",
                        inline=False,
                    )
                    await self.bot.notifications.send_security(guild, embed)

            mute_record = await self.bot.mute_repo.get(guild.id, member.id)
            if mute_record is not None and await self.bot.mute.reapply_on_rejoin(guild, member):
                bundle = await self.bot.config.get(guild.id)
                embed = EmbedFactory.log(
                    "🔇 Mute • Mute Reapplied on Rejoin", theme=bundle.settings.theme_color
                )
                EmbedFactory.add_field(embed, "Member", f"{member.mention}\n`{member.id}`")
                EmbedFactory.add_field(
                    embed, "Reason", mute_record.reason or "No reason recorded", inline=False
                )
                EmbedFactory.add_field(
                    embed,
                    "Expires",
                    _timestamp(mute_record.expires_at) if mute_record.expires_at else "Indefinite",
                )
                EmbedFactory.add_field(
                    embed,
                    "Outcome",
                    "Muted role re-applied on rejoin and stays active until unmute or expiry.",
                    inline=False,
                )
                await self.bot.notifications.send_security(guild, embed)
        except Exception:
            log.exception(
                "on_member_join failed for %s (%s) in guild %s", member, member.id, guild.id
            )

    # ------------------------------------------------------------- moderation
    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        """Detect manual kicks through the audit log (Vigil's own kicks skip)."""
        if self.bot.user is None or member.id == self.bot.user.id:
            return
        guild = member.guild
        if not self.bot.is_active_guild(guild.id):
            return
        if self.bot.get_guild(guild.id) is None:
            return
        label = f"{'Bot ' if member.bot else ''}{member} ({member.id})"
        try:
            await self.bot.antinuke.handle_gateway_action(
                guild,
                "kick",
                member.id,
                discord.AuditLogAction.kick,
                target_label=label,
                attempts=2,
                delays=(0.4, 0.9),
            )
        except Exception:
            log.exception("Kick detection failed for %s in guild %s", member.id, guild.id)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        """Detect manual bans through the audit log."""
        if not self.bot.is_active_guild(guild.id):
            return
        if self.bot.user is None:
            return
        try:
            await self.bot.antinuke.handle_gateway_action(
                guild,
                "ban",
                user.id,
                discord.AuditLogAction.ban,
                target_label=f"{user} ({user.id})",
            )
        except Exception:
            log.exception("Ban detection failed for %s in guild %s", user.id, guild.id)

    # ---------------------------------------------------------- channel events
    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        guild = channel.guild
        if not self.bot.is_active_guild(guild.id):
            return
        label = f"#{channel.name} ({channel.id})"
        results = await asyncio.gather(
            self.bot.jail.handle_new_channel(guild, channel),
            self.bot.mute.handle_new_channel(guild, channel),
            self.bot.antinuke.handle_gateway_action(
                guild,
                "channel_create",
                channel.id,
                discord.AuditLogAction.channel_create,
                target_label=label,
            ),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                log.error("Channel-create handling failed in guild %s: %s", guild.id, result)

    @commands.Cog.listener()
    async def on_guild_channel_update(
        self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel
    ) -> None:
        """Detect channel edits (name, topic, overwrites, slowmode, NSFW...) via audit log."""
        guild = after.guild
        if not self.bot.is_active_guild(guild.id):
            return
        try:
            await self.bot.antinuke.handle_gateway_action(
                guild,
                "channel_update",
                after.id,
                discord.AuditLogAction.channel_update,
                target_label=f"#{after.name} ({after.id})",
            )
        except Exception:
            log.exception("Channel-update detection failed in guild %s", guild.id)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        guild = channel.guild
        if not self.bot.is_active_guild(guild.id):
            return
        try:
            await self.bot.lockdown_repo.delete(guild.id, channel.id)
        except Exception:
            log.exception("Could not clean lockdown state for deleted channel %s", channel.id)
        try:
            await self.bot.antinuke.handle_gateway_action(
                guild,
                "channel_delete",
                channel.id,
                discord.AuditLogAction.channel_delete,
                target_label=f"#{channel.name} ({channel.id})",
            )
        except Exception:
            log.exception("Channel-delete detection failed in guild %s", guild.id)

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        action = entry.action
        key = {discord.AuditLogAction.ban: "ban", discord.AuditLogAction.kick: "kick"}.get(
            action, action.name
        )
        if key not in ANTINUKE_KEYS or key == "bot_add":
            return
        target_id = getattr(entry.target, "id", None)
        target = str(entry.target) if target_id is not None else "Unknown target"
        await self.bot.antinuke.process_audit_entry(
            entry.guild, key, entry, target_label=target,
        )

    # ------------------------------------------------------------- role events
    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        if not self.bot.is_active_guild(role.guild.id):
            return
        try:
            await self.bot.antinuke.handle_gateway_action(
                role.guild,
                "role_create",
                role.id,
                discord.AuditLogAction.role_create,
                target_label=f"@{role.name} ({role.id})",
            )
        except Exception:
            log.exception("Role-create detection failed in guild %s", role.guild.id)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        if not self.bot.is_active_guild(role.guild.id):
            return
        try:
            await self.bot.antinuke.handle_gateway_action(
                role.guild,
                "role_delete",
                role.id,
                discord.AuditLogAction.role_delete,
                target_label=f"@{role.name} ({role.id})",
            )
        except Exception:
            log.exception("Role-delete detection failed in guild %s", role.guild.id)

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        if entry.action != discord.AuditLogAction.webhook_create or not self.bot.is_active_guild(entry.guild.id):
            return
        target = getattr(entry.target, "name", None) or getattr(entry.target, "id", None) or "Unknown webhook"
        await self.bot.antinuke.process_audit_entry(entry.guild, "webhook_create", entry, target_label=str(target))


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(GuildEvents(bot))
