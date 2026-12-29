"""Executes configured punishments against a guild member or user."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from vigil.core.duration import format_duration
from vigil.core.errors import JailError, MuteError, SanctionError
from vigil.core.models import PUNISHMENT_LABELS, PunishmentType, TEMPORARY_PUNISHMENTS

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.sanctions")


def audit_reason(text: str | None) -> str:
    return (text or "No reason provided")[:480]


def describe_punishment(punishment: str, duration_seconds: int = 0) -> str:
    label = PUNISHMENT_LABELS.get(punishment, punishment.title())
    if punishment in TEMPORARY_PUNISHMENTS and duration_seconds:
        return f"{label} ({format_duration(duration_seconds)})"
    return label


class SanctionService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot

    async def execute(
        self, guild: discord.Guild, target: discord.Member | discord.User,
        punishment: str, duration_seconds: int, reason: str,
    ) -> str:
        """Apply a punishment. Raises SanctionError with a user-safe message."""
        try:
            kind = PunishmentType(punishment)
        except ValueError as exc:
            raise SanctionError(f"Unknown punishment `{punishment}`.") from exc

        member = target if isinstance(target, discord.Member) else guild.get_member(target.id)
        me = guild.me
        if member is not None and me is not None and member.top_role.position >= me.top_role.position:
            raise SanctionError("My highest role must be above this member’s highest role to moderate them.")
        if kind is PunishmentType.BAN and me is not None and not me.guild_permissions.ban_members:
            raise SanctionError("I need the Ban Members permission to apply this sanction.")
        if kind is PunishmentType.KICK and me is not None and not me.guild_permissions.kick_members:
            raise SanctionError("I need the Kick Members permission to apply this sanction.")

        if kind is PunishmentType.BAN:
            try:
                await guild.ban(target, reason=audit_reason(f"{self.bot.brand_name}: {reason}"), delete_message_seconds=0)
            except discord.Forbidden as exc:
                raise SanctionError("I lack permission to ban this user (check Ban Members and role hierarchy).") from exc
            except discord.HTTPException as exc:
                raise SanctionError("Discord rejected the ban. Try again shortly.") from exc
            return f"Banned {target} ({target.id})."

        if member is None:
            raise SanctionError("Target is no longer a member of this server.")

        if kind is PunishmentType.KICK:
            try:
                await member.kick(reason=audit_reason(f"{self.bot.brand_name}: {reason}"))
            except discord.Forbidden as exc:
                raise SanctionError("I lack permission to kick this member (check role hierarchy).") from exc
            except discord.HTTPException as exc:
                raise SanctionError("Discord rejected the kick. Try again shortly.") from exc
            return f"Kicked {member} ({member.id})."

        if kind is PunishmentType.MUTE:
            seconds = duration_seconds or 600
            try:
                await self.bot.mute.mute(
                    guild, member, duration_seconds=seconds,
                    moderator_id=self.bot.user.id, reason=reason,
                )
            except MuteError as exc:
                raise SanctionError(exc.message) from exc
            return f"Muted {member} ({member.id}) for {format_duration(seconds)}."

        if kind is PunishmentType.JAIL:
            try:
                await self.bot.jail.jail(
                    guild, member, duration_seconds=duration_seconds, moderator_id=self.bot.user.id, reason=reason
                )
            except JailError as exc:
                raise SanctionError(exc.message) from exc
            suffix = f" for {format_duration(duration_seconds)}" if duration_seconds else ""
            return f"Jailed {member} ({member.id}){suffix}."

        # JAIL_MUTE: jail first, then apply the mute role. A mute failure is
        # reported explicitly so callers know the jail part succeeded.
        try:
            await self.bot.jail.jail(
                guild, member, duration_seconds=duration_seconds, moderator_id=self.bot.user.id, reason=reason
            )
        except JailError as exc:
            raise SanctionError(exc.message) from exc
        seconds = duration_seconds or 600
        try:
            await self.bot.mute.mute(
                guild, member, duration_seconds=seconds,
                moderator_id=self.bot.user.id, reason=reason,
            )
        except MuteError as exc:
            raise SanctionError(
                f"Member was jailed, but the mute role could not be applied: {exc.message}"
            ) from exc
        return f"Jailed and muted {member} ({member.id}) for {format_duration(seconds)}."
