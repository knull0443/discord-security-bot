"""Anti-nuke engine: manual audit-log enforcement and command quotas."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord

from vigil.core.defaults import ALL_ACTIONS, COMMAND_ACTION_MAP
from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import SanctionError
from vigil.core.models import ActionConfig, GuildSettings
from vigil.security.counters import Reservation
from vigil.security.sanctions import describe_punishment

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.antinuke")


@dataclass(slots=True)
class CommandBudget:
    allowed: bool
    limited: bool = False
    action_key: str | None = None
    command_key: str | None = None
    config: ActionConfig | None = None
    reservation: Reservation | None = None
    count: int = 0
    remaining: int = 0
    window_seconds: int = 0
    reason: str = ""


class AntiNukeService:
    """Enforces independent per-action policies.

    Manual Discord actions are attributed through the audit log and increment
    the executor's sliding-window counter for that action. Reaching the limit
    triggers the configured punishment. Moderation commands (ban, softban,
    kick) reserve a slot in the same counter: when the limit is reached the
    command is refused without punishment, while manual actions keep
    triggering the configured punishment.
    """

    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self.meter = bot.action_meter

    # ------------------------------------------------------------------ manual
    async def handle_gateway_action(
        self,
        guild: discord.Guild,
        action_key: str,
        target_id: int,
        audit_action: discord.AuditLogAction,
        *,
        target_label: str,
        detail: str | None = None,
        attempts: int = 4,
        delays: tuple[float, ...] = (0.25, 0.5, 0.8, 1.2),
    ) -> None:
        """Resolve the executor for a gateway event and enforce the action."""
        try:
            entry = await self.bot.audit.resolve_new(
                guild, audit_action, target_id, attempts=attempts, delays=delays
            )
            if entry is None:
                return
            await self.process_audit_entry(
                guild, action_key, entry, target_label=target_label, detail=detail, claim=False
            )
        except Exception:
            log.exception("Anti-nuke gateway handler failed for %s in guild %s", action_key, guild.id)

    async def process_audit_entry(
        self,
        guild: discord.Guild,
        action_key: str,
        entry: discord.AuditLogEntry,
        *,
        target_label: str,
        detail: str | None = None,
        claim: bool = True,
    ) -> None:
        executor_id = entry.user_id
        if executor_id is None:
            return
        if self.bot.user is not None and executor_id == self.bot.user.id:
            return
        if guild.me is not None and executor_id == guild.me.id:
            return
        member = guild.get_member(executor_id)
        if member is None:
            try:
                member = await guild.fetch_member(executor_id)
            except discord.NotFound:
                return
            except discord.HTTPException:
                log.warning("Could not resolve audit actor %s in guild %s", executor_id, guild.id)
                return
        if claim and not self.bot.audit.claim(entry.id):
            return
        await self.process_manual_action(
            guild, action_key, member, target_label=target_label, detail=detail
        )

    async def process_manual_action(
        self,
        guild: discord.Guild,
        action_key: str,
        executor: discord.Member,
        *,
        target_label: str,
        detail: str | None = None,
    ) -> None:
        definition = ALL_ACTIONS.get(action_key)
        if definition is None or definition.group != "antinuke":
            return
        bundle = await self.bot.config.get(guild.id)
        cfg = bundle.actions[action_key]
        if not cfg.enabled:
            return
        if self.bot.policy.is_auto_exempt(guild, executor, bundle):
            return

        now = time.monotonic()
        count = self.meter.record(guild.id, action_key, executor.id, cfg.window_seconds, now)
        if count < cfg.threshold:
            embed = self._event_embed(
                settings=bundle.settings,
                title="🛡️ Anti-Nuke • Action Logged",
                actor=executor,
                target=target_label,
                detail=detail,
                action_text=f"{definition.label} (`{action_key}`)",
                count=count,
                cfg=cfg,
                outcome=(
                    f"Recorded — below the limit, no sanction applied yet. "
                    f"Reaching **{cfg.threshold}** within {format_duration(cfg.window_seconds)} triggers "
                    f"{describe_punishment(cfg.punishment, cfg.duration_seconds)}."
                ),
                remaining=max(0, cfg.threshold - count),
            )
            await self.bot.notifications.send_security(guild, embed)
            return

        self.meter.reset(guild.id, action_key, executor.id)
        await self._sanction_violator(
            guild, bundle.settings, cfg, action_key, executor,
            count=count, target_label=target_label, detail=detail,
        )

    # ----------------------------------------------------------------- commands
    async def begin_command(
        self, guild: discord.Guild, command_key: str, moderator: discord.Member
    ) -> CommandBudget:
        """Reserve a command slot for anti-nuke-mapped commands.

        Bypass users and unlimited grants are never limited. A limited grant
        that reached its threshold is refused (``allowed=False``) without
        punishment. Manual Discord actions remain sanctioned by
        :meth:`process_manual_action`.
        """
        action_key = COMMAND_ACTION_MAP.get(command_key)
        if action_key is None:
            return CommandBudget(allowed=True, reason="not_mapped")
        bundle = await self.bot.config.get(guild.id)
        decision = self.bot.policy.can_use_command(guild, moderator, bundle, command_key)
        if decision.unlimited:
            return CommandBudget(allowed=True, reason="unlimited")
        cfg = bundle.actions[action_key]
        if not cfg.enabled:
            return CommandBudget(allowed=True, reason="disabled")
        reservation = self.meter.reserve(
            guild.id, action_key, moderator.id, cfg.threshold, cfg.window_seconds, time.monotonic()
        )
        if reservation is None:
            return CommandBudget(
                allowed=False,
                limited=True,
                action_key=action_key,
                command_key=command_key,
                config=cfg,
                count=cfg.threshold,
                remaining=0,
                window_seconds=cfg.window_seconds,
                reason="limit_reached",
            )
        return CommandBudget(
            allowed=True,
            limited=True,
            action_key=action_key,
            command_key=command_key,
            config=cfg,
            reservation=reservation,
            count=reservation.count,
            remaining=reservation.remaining,
            window_seconds=cfg.window_seconds,
            reason="limited",
        )

    def rollback_command(self, budget: CommandBudget) -> None:
        if budget.reservation is not None:
            self.meter.rollback(budget.reservation)
            budget.reservation = None

    async def commit_command(
        self, guild: discord.Guild, budget: CommandBudget, moderator: discord.Member, target_label: str,
        *, response_channel_id: int | None = None,
    ) -> None:
        """Log a successfully executed, limited command against its quota."""
        if not budget.limited or budget.config is None or budget.action_key is None or budget.command_key is None:
            return
        bundle = await self.bot.config.get(guild.id)
        security_channel_id = bundle.settings.log_channel_id or bundle.settings.mod_log_channel_id
        if response_channel_id is not None and response_channel_id == security_channel_id:
            return
        definition = ALL_ACTIONS[budget.action_key]
        if budget.remaining > 0:
            outcome = (
                f"Command executed and counted. **{budget.remaining}** more `{budget.command_key}` "
                f"use(s) allowed before commands are blocked; manual `{definition.label}` actions "
                "still trigger the configured sanction."
            )
        else:
            outcome = (
                "Command executed and counted. The limit is now reached: further "
                f"`{budget.command_key}` commands are blocked without punishment while manual "
                f"`{definition.label}` actions trigger {describe_punishment(budget.config.punishment, budget.config.duration_seconds)}."
            )
        embed = self._event_embed(
            settings=bundle.settings,
            title="🛡️ Anti-Nuke • Command Quota",
            actor=moderator,
            target=target_label,
            detail=None,
            action_text=f"`{budget.command_key}` command (counts as `{budget.action_key}`)",
            count=budget.count,
            cfg=budget.config,
            outcome=outcome,
            remaining=budget.remaining,
        )
        await self.bot.notifications.send_security(guild, embed)

    async def log_command_blocked(
        self, guild: discord.Guild, budget: CommandBudget, moderator: discord.Member, target_label: str,
        *, response_channel_id: int | None = None,
    ) -> None:
        if budget.config is None or budget.action_key is None or budget.command_key is None:
            return
        bundle = await self.bot.config.get(guild.id)
        security_channel_id = bundle.settings.log_channel_id or bundle.settings.mod_log_channel_id
        if response_channel_id is not None and response_channel_id == security_channel_id:
            return
        definition = ALL_ACTIONS[budget.action_key]
        embed = self._event_embed(
            settings=bundle.settings,
            title="🛡️ Anti-Nuke • Command Blocked",
            actor=moderator,
            target=target_label,
            detail=None,
            action_text=f"`{budget.command_key}` command (counts as `{budget.action_key}`)",
            count=budget.count,
            cfg=budget.config,
            outcome=(
                "Command blocked before execution — no sanction applied to command attempts. "
                f"Manual `{definition.label}` actions trigger "
                f"{describe_punishment(budget.config.punishment, budget.config.duration_seconds)}."
            ),
            remaining=0,
        )
        await self.bot.notifications.send_security(guild, embed)

    # ------------------------------------------------------------------ helpers
    def _event_embed(
        self,
        *,
        settings: GuildSettings,
        title: str,
        actor: discord.Member,
        target: str,
        detail: str | None,
        action_text: str,
        count: int,
        cfg: ActionConfig,
        outcome: str,
        remaining: int,
    ) -> discord.Embed:
        embed = EmbedFactory.log(title, theme=settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{actor.mention}\n`{actor.id}`")
        EmbedFactory.add_field(embed, "Target", target if not detail else f"{target}\n{detail}")
        EmbedFactory.add_field(embed, "Action", action_text)
        EmbedFactory.add_field(embed, "Count / Limit", f"**{count} / {cfg.threshold}**")
        EmbedFactory.add_field(embed, "Remaining", f"**{max(0, remaining)}**")
        EmbedFactory.add_field(
            embed, "Reset Window", f"{format_duration(cfg.window_seconds)} (rolling, {cfg.window_seconds}s)"
        )
        EmbedFactory.add_field(embed, "Outcome", outcome, inline=False)
        EmbedFactory.add_field(
            embed, "Configured Response", describe_punishment(cfg.punishment, cfg.duration_seconds)
        )
        return embed

    async def _sanction_violator(
        self,
        guild: discord.Guild,
        settings: GuildSettings,
        cfg: ActionConfig,
        action_key: str,
        executor: discord.Member,
        *,
        count: int,
        target_label: str,
        detail: str | None,
    ) -> None:
        definition = ALL_ACTIONS[action_key]
        reason = (
            f"Anti-nuke: {definition.label} limit reached "
            f"({count}/{cfg.threshold} in {format_duration(cfg.window_seconds)})"
        )
        success = False
        result_text = ""
        try:
            result_text = await self.bot.sanctions.execute(
                guild, executor, cfg.punishment, cfg.duration_seconds, reason
            )
            success = True
        except SanctionError as exc:
            result_text = exc.message
        except Exception:
            log.exception("Unexpected anti-nuke sanction failure in guild %s", guild.id)
            result_text = "Unexpected error while applying the sanction."

        outcome = f"{result_text}" if success else f"Sanction failed: {result_text}"
        embed = self._event_embed(
            settings=settings,
            title="🛡️ Anti-Nuke • Sanction Applied" if success else "🛡️ Anti-Nuke • Sanction Failed",
            actor=executor,
            target=target_label,
            detail=detail,
            action_text=f"{definition.label} (`{action_key}`)",
            count=count,
            cfg=cfg,
            outcome=outcome,
            remaining=0,
        )
        metadata = {
            "source": "antinuke", "action": action_key, "count": count,
            "limit": cfg.threshold, "window_seconds": cfg.window_seconds,
            "punishment": cfg.punishment, "duration_seconds": cfg.duration_seconds,
            "trigger": target_label, "detail": detail, "success": success,
        }
        case = await self.bot.moderation_repo.create_case(
            guild.id, f"antinuke_{cfg.punishment}", executor.id, self.bot.user.id,
            reason=reason, duration_seconds=cfg.duration_seconds or None, metadata=metadata,
        )
        EmbedFactory.add_field(
            embed, "Case", f"#{case.id} — counter reset after sanction. Manual actions restart the window."
        )
        await self.bot.notifications.send_alert(guild, embed)
