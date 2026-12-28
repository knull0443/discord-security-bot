"""Authorization, bypass and hierarchy policy for one guild."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from vigil.core.models import AccessDecision
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot


class PolicyService:
    """Single source of truth for who may do what.

    - Hard immunity (never punishable by the bot): guild owner and
      members whose top role is at or above the bot's top role.
    - Default bypass: settings flags for above-bot members, administrators and
      whitelisted users/roles. Disabling flags enables strict mode.
    - Commands: the guild owner always passes. Everyone else needs
      bypass (when configured) or an explicit per-command grant.
    """

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    def _bot_member(self, guild: discord.Guild) -> discord.Member | None:
        return guild.me

    def _above_bot(self, guild: discord.Guild, member: discord.Member) -> bool:
        me = self._bot_member(guild)
        if me is None:
            return False
        return member.top_role.position >= me.top_role.position

    def hard_immune(self, guild: discord.Guild, member: discord.Member | None, user_id: int | None = None) -> bool:
        uid = int(user_id if user_id is not None else getattr(member, "id", 0))
        if uid == guild.owner_id:
            return True
        if self.bot.user is not None and uid == self.bot.user.id:
            return True
        if member is None:
            return False
        return self._above_bot(guild, member)

    def is_whitelisted(self, bundle: GuildBundle, member: discord.Member) -> bool:
        if bundle.whitelisted("user", member.id):
            return True
        return any(bundle.whitelisted("role", role.id) for role in member.roles)

    def has_bypass(self, guild: discord.Guild, member: discord.Member, bundle: GuildBundle) -> bool:
        settings = bundle.settings
        if member.id == guild.owner_id:
            return True
        if settings.bypass_whitelist and self.is_whitelisted(bundle, member):
            return True
        if settings.bypass_above_bot and self._above_bot(guild, member):
            return True
        if settings.bypass_administrators and member.guild_permissions.administrator:
            return True
        return False

    def is_auto_exempt(self, guild: discord.Guild, member: discord.Member, bundle: GuildBundle) -> bool:
        """Exempt from automatic anti-nuke / anti-bot / AutoMod enforcement.

        Hard immunity (server owner and above-bot roles) always applies. Bypass
        groups (administrators, whitelisted users/roles) apply only while their
        bypass flag is enabled, so strict mode exposes them to enforcement.
        Whitelisted bots are always exempt from automated actions.
        """
        if self.hard_immune(guild, member):
            return True
        if member.bot and bundle.whitelisted("bot", member.id):
            return True
        return self.has_bypass(guild, member, bundle)

    def is_trusted_bot_adder(self, guild: discord.Guild, member: discord.Member, bundle: GuildBundle) -> bool:
        """Trusted adders may add bots without triggering anti-bot protection."""
        return self.is_auto_exempt(guild, member, bundle)

    def can_use_command(
        self, guild: discord.Guild, member: discord.Member, bundle: GuildBundle, command_key: str
    ) -> AccessDecision:
        if member.id == guild.owner_id:
            return AccessDecision(True, True, "guild_owner")
        if not bundle.is_command_enabled(command_key):
            return AccessDecision(False, False, "command_disabled")
        if command_key == "invite":
            return AccessDecision(True, False, "public")
        if self.has_bypass(guild, member, bundle):
            return AccessDecision(True, True, "bypass")
        matched = []
        for grant in bundle.grants:
            if grant.command_key != command_key:
                continue
            if grant.target_type == "user" and grant.target_id == member.id:
                matched.append(grant)
            elif grant.target_type == "role" and any(r.id == grant.target_id for r in member.roles):
                matched.append(grant)
        if matched:
            return AccessDecision(True, any(g.unlimited for g in matched), "grant")
        return AccessDecision(False, False, "no_access")

    def can_moderate_target(
        self,
        guild: discord.Guild,
        actor: discord.Member,
        target: discord.Member | discord.User,
        bundle: GuildBundle,
        *,
        allow_whitelisted: bool = False,
    ) -> tuple[bool, str]:
        """Check whether ``actor`` may manually moderate ``target`` via a command."""
        if actor.id == target.id:
            return False, "You cannot use this action on yourself."
        if self.bot.user is not None and target.id == self.bot.user.id:
            return False, "You cannot use this action on the bot."
        if target.id == guild.owner_id:
            return False, "The server owner cannot be moderated by the bot."

        target_member = target if isinstance(target, discord.Member) else guild.get_member(target.id)
        if target_member is None:
            if isinstance(target, discord.Member):
                return False, "Target is not a member of this server."
            return True, ""

        me = guild.me
        if me is None or target_member.top_role.position >= me.top_role.position:
            return False, "My highest role must be above this member’s highest role to moderate them."

        actor_is_owner = actor.id == guild.owner_id
        if not actor_is_owner and actor.top_role.position <= target_member.top_role.position:
            return False, "You can only moderate members with a lower role than yours."
        return True, ""
