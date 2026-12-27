"""Ban, unban, softban and kick with anti-nuke command quotas."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, clean_reason, require_bot_permissions
from vigil.commands.moderation.common import build_moderation_embed
from vigil.commands.targets import MemberTarget, UserTarget
from vigil.core.duration import format_duration
from vigil.core.errors import HierarchyError, SanctionError
from vigil.security.sanctions import audit_reason

if TYPE_CHECKING:
    from vigil.bot import VigilBot
    from vigil.security.antinuke import CommandBudget

log = logging.getLogger("vigil.commands.moderation.actions")


class ModerationActions(VigilCog):
    """Destructive member actions. Ban, softban and kick share the matching
    anti-nuke counters, so limited users cannot exceed the configured limit
    through commands (they are blocked without punishment)."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    async def _reserve(
        self,
        ctx: commands.Context,
        command_key: str,
        actor: discord.Member,
        target_label: str,
    ) -> "CommandBudget":
        guild = ctx.guild
        assert guild is not None
        budget = await self.bot.antinuke.begin_command(guild, command_key, actor)
        if budget.allowed:
            return budget
        await self.bot.antinuke.log_command_blocked(
            guild, budget, actor, target_label,
            response_channel_id=ctx.channel.id if ctx.interaction is None else None,
        )
        cfg = budget.config
        limit_text = (
            f"**{cfg.threshold}** per {format_duration(cfg.window_seconds)}"
            if cfg is not None
            else "the configured limit"
        )
        raise SanctionError(
            f"Anti-nuke limit reached: your `{budget.action_key}` quota is {limit_text}. "
            "The command was blocked **without punishment**. Wait for the rolling window to "
            "expire or ask an administrator for an `unlimited` grant."
        )

    async def _finish(
        self,
        ctx: commands.Context,
        *,
        title: str,
        target: discord.abc.User,
        action: str,
        reason: str,
        outcome: str,
        case,
        budget: "CommandBudget",
    ) -> None:
        bundle = await self.bot.config.get(ctx.guild.id)
        embed = build_moderation_embed(
            title=title,
            color=bundle.settings.theme_color,
            actor=ctx.author,
            target=target,
            action=action,
            reason=reason,
            outcome=outcome,
            case=case,
            budget=budget,
        )
        confirm = f"**{title}.** <@{target.id}> · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)

    # ---------------------------------------------------------------------- ban
    @commands.hybrid_command(
        name="ban",
        description="Ban a user. Counts against the ban anti-nuke limit.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        user="User to ban: mention, raw ID or username (works for users not in the server).",
        reason="Optional reason shown in the audit log, case and logs.",
    )
    async def ban(self, ctx: commands.Context, user: UserTarget, *, reason: str = "") -> None:
        """Bans a user and records a moderation case.

        The action reserves a slot in the same counter as manual bans. At the
        limit the command is refused without punishing the moderator.
        """
        bundle, actor = await self.check_access(ctx, "ban")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, user, bundle)
        if not allowed:
            raise HierarchyError(why)
        require_bot_permissions(guild, "ban_members")
        clean = clean_reason(reason)
        label = f"{user} ({user.id})"
        budget = await self._reserve(ctx, "ban", actor, label)
        await ctx.defer()
        try:
            await guild.ban(
                user,
                reason=audit_reason(f"{actor} ({actor.id}): {clean}"),
                delete_message_seconds=0,
            )
        except discord.Forbidden as exc:
            self.bot.antinuke.rollback_command(budget)
            raise SanctionError(
                "I lack permission to ban this user (check Ban Members and role hierarchy)."
            ) from exc
        except discord.HTTPException as exc:
            self.bot.antinuke.rollback_command(budget)
            raise SanctionError("Discord rejected the ban. Try again shortly.") from exc
        except Exception:
            self.bot.antinuke.rollback_command(budget)
            raise

        case = await self.bot.moderation_repo.create_case(
            guild.id, "ban", user.id, actor.id, reason=clean,
            metadata={"source": "command", "channel_id": getattr(ctx.channel, "id", None)},
        )
        await self.bot.antinuke.commit_command(
            guild, budget, actor, label,
            response_channel_id=ctx.channel.id if ctx.interaction is None else None,
        )
        await self._finish(
            ctx, title="User Banned", target=user, action="Ban",
            reason=clean, outcome=f"**{user}** was banned from the server.", case=case,
            budget=budget,
        )

    # ------------------------------------------------------------------- unban
    @commands.hybrid_command(
        name="unban",
        description="Lift a ban for a user ID or mention.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        user="User to unban: mention, raw ID or username.",
        reason="Optional reason for lifting the ban.",
    )
    async def unban(self, ctx: commands.Context, user: UserTarget, *, reason: str = "") -> None:
        """Unbans a previously banned user and records a moderation case."""
        bundle, actor = await self.check_access(ctx, "unban")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, user, bundle)
        if not allowed:
            raise HierarchyError(why)
        require_bot_permissions(guild, "ban_members")
        clean = clean_reason(reason)
        await ctx.defer()
        try:
            await guild.unban(user, reason=audit_reason(f"{actor} ({actor.id}): {clean}"))
        except discord.NotFound as exc:
            raise SanctionError(f"**{user}** is not banned in this server.") from exc
        except discord.Forbidden as exc:
            raise SanctionError("I lack the **Ban Members** permission to lift bans.") from exc
        except discord.HTTPException as exc:
            raise SanctionError("Discord rejected the unban. Try again shortly.") from exc

        case = await self.bot.moderation_repo.create_case(
            guild.id, "unban", user.id, actor.id, reason=clean,
            metadata={"source": "command", "channel_id": getattr(ctx.channel, "id", None)},
        )
        embed = build_moderation_embed(
            title="User Unbanned",
            color=bundle.settings.theme_color, actor=actor, target=user, action="Unban",
            reason=clean, outcome=f"**{user}** is no longer banned from the server.",
            case=case,
        )
        confirm = f"**User unbanned.** <@{user.id}> · Case #{case.id}"
        await self.respond_to_moderation(ctx, confirm, embed)

    # ----------------------------------------------------------------- softban
    @commands.hybrid_command(
        name="softban",
        description="Ban and immediately unban a user to delete recent messages. Counts toward the ban limit.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        user="User to softban: mention, raw ID or username.",
        reason="Optional reason shown in the audit log, case and logs.",
    )
    async def softban(self, ctx: commands.Context, user: UserTarget, *, reason: str = "") -> None:
        """Bans a user with a 1-day message purge, then immediately unbans them."""
        bundle, actor = await self.check_access(ctx, "softban")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, user, bundle)
        if not allowed:
            raise HierarchyError(why)
        require_bot_permissions(guild, "ban_members")
        clean = clean_reason(reason)
        label = f"{user} ({user.id})"
        budget = await self._reserve(ctx, "softban", actor, label)
        await ctx.defer()
        audit_text = audit_reason(f"{actor} ({actor.id}) [softban]: {clean}")
        try:
            await guild.ban(user, reason=audit_text, delete_message_seconds=86400)
        except discord.Forbidden as exc:
            self.bot.antinuke.rollback_command(budget)
            raise SanctionError(
                "I lack permission to ban this user (check Ban Members and role hierarchy)."
            ) from exc
        except discord.HTTPException as exc:
            self.bot.antinuke.rollback_command(budget)
            raise SanctionError("Discord rejected the softban. Try again shortly.") from exc
        except Exception:
            self.bot.antinuke.rollback_command(budget)
            raise

        try:
            await guild.unban(user, reason=audit_reason(f"{actor} ({actor.id}) [softban unban]: {clean}"))
        except discord.HTTPException as exc:
            # The ban half of the action did happen and must count.
            await self.bot.antinuke.commit_command(
                guild, budget, actor, label,
                response_channel_id=ctx.channel.id if ctx.interaction is None else None,
            )
            raise SanctionError(
                f"**{user}** was banned to remove messages, but the automatic unban failed. "
                f"Lift the ban manually with `{bundle.settings.prefix}unban {user.id}`. Details: {exc}"
            ) from exc

        case = await self.bot.moderation_repo.create_case(
            guild.id, "softban", user.id, actor.id, reason=clean,
            metadata={"source": "command", "delete_message_seconds": 86400},
        )
        await self.bot.antinuke.commit_command(
            guild, budget, actor, label,
            response_channel_id=ctx.channel.id if ctx.interaction is None else None,
        )
        await self._finish(
            ctx, title="User Softbanned", target=user,
            action="Softban (ban + unban, 1 day of messages removed)",
            reason=clean,
            outcome=f"**{user}** was banned and immediately unbanned; messages from the last day were removed.",
            case=case, budget=budget,
        )

    # --------------------------------------------------------------------- kick
    @commands.hybrid_command(
        name="kick",
        description="Kick a member. Counts against the kick anti-nuke limit.",
        with_app_command=True,
    )
    @commands.guild_only()
    @app_commands.describe(
        member="Member to kick: mention, raw ID or username.",
        reason="Optional reason shown in the audit log, case and logs.",
    )
    async def kick(self, ctx: commands.Context, member: MemberTarget, *, reason: str = "") -> None:
        """Kicks a member and records a moderation case with quota information."""
        bundle, actor = await self.check_access(ctx, "kick")
        guild = ctx.guild
        assert guild is not None
        allowed, why = self.bot.policy.can_moderate_target(guild, actor, member, bundle)
        if not allowed:
            raise HierarchyError(why)
        require_bot_permissions(guild, "kick_members")
        clean = clean_reason(reason)
        label = f"{member} ({member.id})"
        budget = await self._reserve(ctx, "kick", actor, label)
        await ctx.defer()
        try:
            await member.kick(reason=audit_reason(f"{actor} ({actor.id}): {clean}"))
        except discord.Forbidden as exc:
            self.bot.antinuke.rollback_command(budget)
            raise SanctionError(
                "I lack permission to kick this member (check Kick Members and role hierarchy)."
            ) from exc
        except discord.HTTPException as exc:
            self.bot.antinuke.rollback_command(budget)
            raise SanctionError("Discord rejected the kick. Try again shortly.") from exc
        except Exception:
            self.bot.antinuke.rollback_command(budget)
            raise

        case = await self.bot.moderation_repo.create_case(
            guild.id, "kick", member.id, actor.id, reason=clean,
            metadata={"source": "command", "channel_id": getattr(ctx.channel, "id", None)},
        )
        await self.bot.antinuke.commit_command(
            guild, budget, actor, label,
            response_channel_id=ctx.channel.id if ctx.interaction is None else None,
        )
        await self._finish(
            ctx, title="Member Kicked", target=member, action="Kick",
            reason=clean, outcome=f"**{member}** was kicked from the server.", case=case,
            budget=budget,
        )


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(ModerationActions(bot))
