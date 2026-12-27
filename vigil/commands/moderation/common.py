"""Shared builders for moderation confirmations, log entries and owner DMs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory

if TYPE_CHECKING:
    from vigil.core.models import ModerationCase
    from vigil.security.antinuke import CommandBudget


def target_ref(target: Any) -> str:
    """Consistent two-line target reference for embeds."""
    if isinstance(target, discord.Member):
        return f"{target.mention}\n`{target.id}`"
    if isinstance(target, (discord.User, discord.ClientUser)):
        return f"{target} · <@{target.id}>\n`{target.id}`"
    target_id = getattr(target, "id", None)
    if isinstance(target_id, int):
        mention = getattr(target, "mention", None) or f"<@{target_id}>"
        return f"{mention}\n`{target_id}`"
    return str(target)


def actor_ref(actor: discord.abc.User) -> str:
    mention = getattr(actor, "mention", None) or f"<@{actor.id}>"
    return f"{mention}\n`{actor.id}`"


def build_moderation_embed(
    *,
    title: str,
    color: int,
    actor: discord.abc.User | None,
    target: Any,
    action: str,
    reason: str,
    outcome: str,
    duration_seconds: int | None = None,
    case: "ModerationCase | None" = None,
    budget: "CommandBudget | None" = None,
) -> discord.Embed:
    """Detailed moderation log embed.

    Anti-nuke-mapped commands (ban, softban, kick) include the quota count,
    limit, remaining uses and rolling reset window. Commands without a quota
    do not show those fields. ``outcome`` is always present so the same embed
    works for log channels and owner DMs.
    """
    embed = EmbedFactory.log(title, theme=color)
    if actor is not None:
        EmbedFactory.add_field(embed, "Actor", actor_ref(actor))
    EmbedFactory.add_field(embed, "Target", target_ref(target))
    EmbedFactory.add_field(embed, "Action", action)
    if duration_seconds:
        EmbedFactory.add_field(embed, "Duration", format_duration(duration_seconds))
    if budget is not None:
        if budget.limited and budget.config is not None:
            EmbedFactory.add_field(
                embed,
                "Quota",
                f"{budget.count}/{budget.config.threshold} used · {budget.remaining} remaining "
                f"· {format_duration(budget.window_seconds)} rolling window",
                inline=False,
            )
        else:
            EmbedFactory.add_field(
                embed, "Quota", "Unlimited — not counted against anti-nuke limits"
            )
    EmbedFactory.add_field(embed, "Reason", reason, inline=False)
    EmbedFactory.add_field(embed, "Outcome", outcome, inline=False)
    if case is not None:
        embed.set_footer(text=f"Case #{case.id}")
    return embed
