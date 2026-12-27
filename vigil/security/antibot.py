"""Anti-bot service: unauthorized bot adds."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from vigil.core.embeds import EmbedFactory

if TYPE_CHECKING:
    from vigil.bot import VigilBot
    from vigil.services.config_service import GuildBundle

log = logging.getLogger("vigil.antibot")


class AntiBotService:
    """Handles bot joins (``on_member_join`` with ``member.bot``).

    """

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._in_flight: set[tuple[int, int]] = set()

    async def handle_bot_join(self, member: discord.Member) -> None:
        if not member.bot or self.bot.user is None or member.id == self.bot.user.id:
            return
        key = (member.guild.id, member.id)
        if key in self._in_flight:
            return
        self._in_flight.add(key)
        try:
            await self._process(member)
        except Exception:
            log.exception("Anti-bot processing failed for bot %s in guild %s", member.id, member.guild.id)
        finally:
            self._in_flight.discard(key)

    async def _resolve_actor(
        self, guild: discord.Guild, bot_member: discord.Member
    ) -> tuple[discord.User | None, discord.Member | None]:
        audit_entry = await self.bot.audit.find_entry(
            guild, discord.AuditLogAction.bot_add, bot_member.id,
            attempts=5, delays=(0.3, 0.5, 0.7, 1.0, 1.2),
        )
        actor_user = audit_entry.user if audit_entry is not None else None
        actor_member = guild.get_member(actor_user.id) if actor_user is not None else None
        return actor_user, actor_member

    # ------------------------------------------------------------------ process
    async def _process(self, member: discord.Member) -> None:
        guild = member.guild
        bundle = await self.bot.config.get(guild.id)
        _, actor_member = await self._resolve_actor(guild, member)
        await self._handle_unknown_bot(member, bundle, actor_member)

    async def _handle_unknown_bot(
        self,
        member: discord.Member,
        bundle: "GuildBundle",
        actor_member: discord.Member | None,
    ) -> None:
        guild = member.guild
        if actor_member is None:
            log.debug("Unknown bot %s joined guild %s but the adder could not be attributed", member.id, guild.id)
            return
        if bundle.whitelisted("bot", member.id):
            return
        if self.bot.policy.is_trusted_bot_adder(guild, actor_member, bundle):
            return
        cfg = bundle.actions["bot_add"]
        if not cfg.enabled:
            return

        me = guild.me
        removed = False
        if me is None or member.top_role.position >= me.top_role.position:
            detail = "Unauthorized bot — I could not remove it (missing Kick Members or role hierarchy)."
        elif not me.guild_permissions.kick_members:
            detail = "Unauthorized bot — I could not remove it (missing the Kick Members permission)."
        else:
            try:
                await member.kick(reason=f"{self.bot.brand_name} Anti-Bot: unauthorized bot added to the server")
                removed = True
                detail = "Unauthorized bot removed from the server."
            except discord.Forbidden:
                detail = "Unauthorized bot — Discord denied the kick (role hierarchy)."
            except discord.HTTPException as exc:
                detail = f"Unauthorized bot — Discord rejected the kick: {exc}"

        if not removed:
            embed = EmbedFactory.log("🤖 Anti-Bot • Removal Failed", theme=bundle.settings.theme_color)
            EmbedFactory.add_field(embed, "Bot", f"{member}\n`{member.id}`")
            EmbedFactory.add_field(embed, "Added By", f"{actor_member.mention}\n`{actor_member.id}`")
            EmbedFactory.add_field(embed, "Reason", detail, inline=False)
            await self.bot.notifications.send_alert(guild, embed)

        await self.bot.antinuke.process_manual_action(
            guild,
            "bot_add",
            actor_member,
            target_label=f"Bot {member} ({member.id})",
            detail=detail,
        )
