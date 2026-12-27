"""AutoMod: anti-link, anti-invite, anti-mass-mention, anti-spam and anti-caps."""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import TYPE_CHECKING

import discord

from vigil.constants import SPAM_TRIGGER_WINDOW_SECONDS
from vigil.core.defaults import ALL_ACTIONS
from vigil.core.duration import format_duration
from vigil.core.embeds import EmbedFactory
from vigil.core.errors import SanctionError
from vigil.core.models import ActionConfig
from vigil.security import patterns
from vigil.security.sanctions import describe_punishment

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.automod")

# Evaluation priority when a single message matches more than one filter.
FILTER_PRIORITY: tuple[str, ...] = (
    "filter_everyone", "filter_mentions", "filter_invites",
    "filter_links", "filter_spam", "filter_caps",
)


class AutoModService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._recent: dict[tuple[int, int, int], deque[float]] = {}

    async def handle_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        bundle = await self.bot.config.get(message.guild.id)
        if self.bot.policy.is_auto_exempt(message.guild, message.author, bundle):
            return
        ignored_channels = bundle.settings.automod.ignored_channels
        if message.channel.id in ignored_channels:
            return
        # Threads inherit the ignore setting of their parent channel.
        if getattr(message.channel, "parent_id", None) in ignored_channels:
            return

        now = time.monotonic()
        spam = self._track_spam(message, now)
        triggered: list[tuple[str, str]] = []
        configs = {key: bundle.actions[key] for key in FILTER_PRIORITY if bundle.actions[key].enabled}
        if not configs:
            return

        if "filter_everyone" in configs and patterns.has_everyone(message.content):
            triggered.append(("filter_everyone", "Posted @everyone or @here."))
        if "filter_mentions" in configs:
            unique = {("u", m.id) for m in message.mentions} | {("r", r.id) for r in message.role_mentions}
            if patterns.has_mass_mentions(len(unique)):
                triggered.append(("filter_mentions", f"Pinged {len(unique)} members/roles in one message."))
        invite = "filter_invites" in configs and patterns.is_invite(message.content)
        if invite:
            triggered.append(("filter_invites", "Posted a Discord invite link."))
        if "filter_links" in configs and not invite:
            domains = patterns.extract_domains(message.content)
            blocked = [d for d in domains if not patterns.domain_allowed(d, bundle.settings.automod.allowed_domains)]
            if blocked:
                triggered.append(("filter_links", f"Posted untrusted link domain(s): {', '.join(blocked[:3])}."))
        if "filter_spam" in configs and spam:
            triggered.append(("filter_spam", "Sent 5 or more messages within 5 seconds."))
        if "filter_caps" in configs and patterns.is_excessive_caps(message.content):
            triggered.append(("filter_caps", "Posted a message with excessive capital letters."))
        if not triggered:
            return
        triggered.sort(key=lambda item: FILTER_PRIORITY.index(item[0]))
        filter_key, reason_reason = triggered[0]
        await self._enforce(message, bundle, filter_key, configs[filter_key], reason_reason)

    def _track_spam(self, message: discord.Message, now: float) -> bool:
        key = (message.guild.id, message.channel.id, message.author.id)
        bucket = self._recent.setdefault(key, deque())
        cutoff = now - SPAM_TRIGGER_WINDOW_SECONDS
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        bucket.append(now)
        count = len(bucket)
        if count <= 1 and len(self._recent) > 50000:
            # Bound memory under extreme traffic: drop buckets already outside the window.
            for stale_key in [k for k, b in self._recent.items() if not b or b[-1] <= cutoff][:5000]:
                self._recent.pop(stale_key, None)
        return patterns.is_spam_burst(count)

    async def _enforce(
        self, message: discord.Message, bundle, filter_key: str, cfg: ActionConfig, why: str
    ) -> None:
        guild = message.guild
        settings = bundle.settings
        definition = ALL_ACTIONS[filter_key]
        deleted = False
        delete_note = ""
        try:
            await message.delete()
            deleted = True
        except discord.NotFound:
            delete_note = "Message was already deleted."
        except discord.Forbidden:
            delete_note = "I lack Manage Messages permission to delete it."
        except discord.HTTPException as exc:
            delete_note = f"Discord rejected deletion: {exc}"

        meter = self.bot.filter_meter
        count = meter.record(guild.id, filter_key, message.author.id, cfg.window_seconds, time.monotonic())
        window_text = f"{format_duration(cfg.window_seconds)} (rolling, {cfg.window_seconds}s)"
        action_text = f"{definition.label} (`{filter_key}`)"
        if count < cfg.threshold:
            embed = EmbedFactory.log("🛡️ AutoMod • Message Removed", theme=settings.theme_color)
            EmbedFactory.add_field(embed, "Actor / Target", f"{message.author.mention}\n`{message.author.id}`")
            EmbedFactory.add_field(embed, "Channel", message.channel.mention)
            EmbedFactory.add_field(embed, "Action", action_text)
            EmbedFactory.add_field(embed, "Count / Limit", f"**{count} / {cfg.threshold}**")
            EmbedFactory.add_field(embed, "Remaining", f"**{cfg.threshold - count}**")
            EmbedFactory.add_field(embed, "Reset Window", window_text)
            EmbedFactory.add_field(embed, "Reason", why, inline=False)
            EmbedFactory.add_field(
                embed,
                "Outcome",
                (
                    ("Message deleted. " if deleted else f"Message not deleted ({delete_note}). ")
                    + f"Below the limit — no sanction yet. **{cfg.threshold - count}** more hit(s) within "
                    f"{format_duration(cfg.window_seconds)} trigger "
                    f"{describe_punishment(cfg.punishment, cfg.duration_seconds)}."
                ),
                inline=False,
            )
            EmbedFactory.add_field(
                embed, "Configured Response", describe_punishment(cfg.punishment, cfg.duration_seconds)
            )
            await self.bot.notifications.send_security(guild, embed)
            return

        meter.reset(guild.id, filter_key, message.author.id)
        sanction_reason = f"AutoMod [{definition.label}]: {why}"
        success = False
        result_text = ""
        try:
            result_text = await self.bot.sanctions.execute(
                guild, message.author, cfg.punishment, cfg.duration_seconds, sanction_reason
            )
            success = True
        except SanctionError as exc:
            result_text = exc.message
        except Exception:
            log.exception("Unexpected AutoMod sanction failure in guild %s", guild.id)
            result_text = "Unexpected error while applying the sanction."

        metadata = {
            "source": "automod", "filter": filter_key, "reason": why,
            "channel_id": message.channel.id, "message_id": message.id,
            "count": count, "limit": cfg.threshold, "window_seconds": cfg.window_seconds,
            "punishment": cfg.punishment, "duration_seconds": cfg.duration_seconds,
            "deleted": deleted, "success": success,
        }
        case = await self.bot.moderation_repo.create_case(
            guild.id, f"automod_{cfg.punishment}", message.author.id, self.bot.user.id,
            reason=sanction_reason, duration_seconds=cfg.duration_seconds or None, metadata=metadata,
        )
        title = "🛡️ AutoMod • Sanction Applied" if success else "🛡️ AutoMod • Sanction Failed"
        embed = EmbedFactory.log(title, theme=settings.theme_color)
        EmbedFactory.add_field(embed, "Actor / Target", f"{message.author.mention}\n`{message.author.id}`")
        EmbedFactory.add_field(embed, "Channel", message.channel.mention)
        EmbedFactory.add_field(embed, "Action", action_text)
        EmbedFactory.add_field(embed, "Count / Limit", f"**{count} / {cfg.threshold}**")
        EmbedFactory.add_field(embed, "Remaining", "**0** — counter reset after this sanction")
        EmbedFactory.add_field(embed, "Reset Window", window_text)
        EmbedFactory.add_field(embed, "Reason", why, inline=False)
        EmbedFactory.add_field(
            embed, "Configured Response", describe_punishment(cfg.punishment, cfg.duration_seconds)
        )
        EmbedFactory.add_field(
            embed,
            "Outcome",
            (
                ("Message deleted. " if deleted else f"Message not deleted ({delete_note}). ")
                + (f"Sanction applied: {result_text}" if success else f"Sanction failed: {result_text}")
            ),
            inline=False,
        )
        EmbedFactory.add_field(embed, "Case", f"#{case.id}")
        await self.bot.notifications.send_alert(guild, embed)

    def purge_expired(self) -> None:
        cutoff = time.monotonic() - max(SPAM_TRIGGER_WINDOW_SECONDS, 30)
        for key, bucket in list(self._recent.items()):
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                self._recent.pop(key, None)
