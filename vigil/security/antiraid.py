"""Anti-raid: join-rate detection, temporary lockdown and account-age gate."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import TYPE_CHECKING

import discord

from vigil.core.embeds import EmbedFactory

if TYPE_CHECKING:
    from vigil.bot import VigilBot

log = logging.getLogger("vigil.antiraid")


class AntiRaidService:
    def __init__(self, bot: "VigilBot") -> None:
        self.bot = bot
        self._joins: dict[int, deque[tuple[float, int]]] = {}
        self._raid_until: dict[int, float] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[guild_id] = lock
        return lock

    def is_raid_active(self, guild_id: int) -> bool:
        until = self._raid_until.get(guild_id)
        if until is None:
            return False
        if until <= time.monotonic():
            self._raid_until.pop(guild_id, None)
            return False
        return True

    async def handle_member_join(self, member: discord.Member) -> bool:
        """Process a human join. Returns True when the member remains in the guild."""
        guild = member.guild
        bundle = await self.bot.config.get(guild.id)
        cfg = bundle.settings.antiraid
        if not cfg.enabled:
            return True

        now = time.monotonic()
        async with self._lock(guild.id):
            bucket = self._joins.setdefault(guild.id, deque())
            cutoff = now - cfg.join_window_seconds
            while bucket and bucket[0][0] <= cutoff:
                bucket.popleft()
            bucket.append((now, member.id))

            raid_active = self.is_raid_active(guild.id)
            if not raid_active and len(bucket) >= cfg.join_threshold:
                await self._trigger_raid(guild, bundle, cfg, bucket)
                self._joins.pop(guild.id, None)
                raid_active = True

            if not self._is_exempt(guild, member, bundle):
                age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400.0
                rule: str | None = None
                required_days = 0
                if cfg.min_account_age_days > 0 and age_days < cfg.min_account_age_days:
                    required_days = cfg.min_account_age_days
                    rule = (
                        f"Account is younger than the server's minimum age of "
                        f"{cfg.min_account_age_days} day(s)."
                    )
                elif (
                    raid_active and cfg.kick_suspicious and cfg.raid_account_age_days > 0
                    and age_days < cfg.raid_account_age_days
                ):
                    required_days = cfg.raid_account_age_days
                    rule = (
                        f"Raid mode active: account is younger than "
                        f"{cfg.raid_account_age_days} day(s)."
                    )
                if rule is not None:
                    return await self._kick_suspicious(
                        guild, member, bundle, rule, age_days, required_days=required_days
                    )
        return True

    def _is_exempt(self, guild: discord.Guild, member: discord.Member, bundle) -> bool:
        # Hard immunity always applies; whitelist/admin bypass follows the guild's
        # bypass flags (strict mode exposes them to automated raid screening).
        return self.bot.policy.is_auto_exempt(guild, member, bundle)

    async def _trigger_raid(
        self, guild: discord.Guild, bundle, cfg, bucket: deque[tuple[float, int]]
    ) -> None:
        self._raid_until[guild.id] = time.monotonic() + cfg.lockdown_duration_seconds
        lockdown_text = "Disabled in anti-raid settings."
        if cfg.auto_lockdown:
            try:
                locked, already = await self.bot.lockdown.lock_guild(
                    guild, locked_by=self.bot.user.id,
                    reason=f"Automatic anti-raid lockdown ({cfg.join_threshold} joins in {cfg.join_window_seconds}s)",
                    duration_seconds=cfg.lockdown_duration_seconds,
                    skip_channel_id=bundle.settings.jail_channel_id,
                )
                lockdown_text = (
                    f"{locked} channel(s) locked for {cfg.lockdown_duration_seconds}s"
                    + (f" ({already} already locked)." if already else ".")
                )
            except Exception as exc:
                log.exception("Anti-raid lockdown failed in guild %s", guild.id)
                lockdown_text = f"Lockdown failed: {exc}"

        recent = []
        for _, uid in list(bucket)[-5:]:
            member = guild.get_member(uid)
            if member is not None and not member.bot:
                recent.append(f"{member} (`{member.id}`)")
            else:
                recent.append(f"User ID `{uid}`")
        raid_mode_text = (
            f"Active for {cfg.lockdown_duration_seconds}s. Accounts younger than "
            f"{cfg.raid_account_age_days} day(s) will be removed."
            if cfg.kick_suspicious else
            f"Active for {cfg.lockdown_duration_seconds}s. Suspicious-account kicks are disabled."
        )
        embed = EmbedFactory.log("🚨 Anti-Raid • Raid Detected", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Target", f"{guild.name}\n`{guild.id}`")
        EmbedFactory.add_field(embed, "Action", "Join-rate raid detection (`antiraid`)")
        EmbedFactory.add_field(
            embed, "Count / Limit",
            f"**{len(bucket)} joins** / **{cfg.join_threshold}** joins",
        )
        EmbedFactory.add_field(embed, "Remaining", "**0** — threshold reached; join counter reset")
        EmbedFactory.add_field(
            embed, "Reset Window",
            f"{cfg.join_window_seconds}s rolling join window",
        )
        EmbedFactory.add_field(embed, "Raid Mode", raid_mode_text)
        EmbedFactory.add_field(
            embed, "Outcome",
            f"Raid detected. Lockdown: {lockdown_text} Raid mode: {raid_mode_text}",
            inline=False,
        )
        if recent:
            EmbedFactory.add_field(embed, "Recent Joins", "\n".join(recent), inline=False)
        await self.bot.notifications.send_alert(guild, embed, mandatory_dm=True)

    def recent_join_count(self, guild_id: int, window_seconds: int) -> int:
        """Number of joins currently inside the rolling window (for dashboards)."""
        bucket = self._joins.get(guild_id)
        if not bucket:
            return 0
        cutoff = time.monotonic() - window_seconds
        return sum(1 for ts, _ in bucket if ts > cutoff)

    async def _kick_suspicious(
        self, guild: discord.Guild, member: discord.Member, bundle, rule: str,
        age_days: float, *, required_days: int,
    ) -> bool:
        """Kick an account that fails the age gate. Returns False when kicked."""
        me = guild.me
        kicked = False
        result = rule
        if me is None or member.top_role.position >= me.top_role.position or not me.guild_permissions.kick_members:
            result = f"{rule} Kick failed: missing Kick Members or role hierarchy."
        else:
            try:
                await member.kick(reason=f"{self.bot.brand_name} Anti-Raid: {rule}"[:480])
                kicked = True
                result = f"{rule} Member was kicked."
            except discord.Forbidden:
                result = f"{rule} Kick failed: Discord denied the action."
            except discord.HTTPException as exc:
                result = f"{rule} Kick failed: {exc}"
        embed = EmbedFactory.log("🛡️ Anti-Raid • Suspicious Account", theme=bundle.settings.theme_color)
        EmbedFactory.add_field(embed, "Actor", f"{self.bot.brand_name} Anti-Raid (automated)\n`{self.bot.user.id if self.bot.user else 0}`")
        EmbedFactory.add_field(embed, "Target", f"{member}\n`{member.id}`")
        EmbedFactory.add_field(embed, "Action", "Suspicious-account screening (`antiraid`)")
        EmbedFactory.add_field(embed, "Count / Limit", f"Account age **{age_days:.2f}d** / minimum **{required_days}d**")
        EmbedFactory.add_field(embed, "Remaining", f"**{max(0.0, required_days - age_days):.2f}d** short of the minimum")
        EmbedFactory.add_field(embed, "Reset Window", "Evaluated on every join")
        EmbedFactory.add_field(embed, "Rule", rule, inline=False)
        EmbedFactory.add_field(embed, "Outcome", result, inline=False)
        await self.bot.notifications.send_alert(guild, embed)
        return not kicked

    def forget(self, guild_id: int) -> None:
        """Drop in-memory raid state when the bot leaves a guild."""
        self._joins.pop(guild_id, None)
        self._raid_until.pop(guild_id, None)
        self._locks.pop(guild_id, None)

    def purge_expired(self) -> None:
        now = time.monotonic()
        for gid, until in list(self._raid_until.items()):
            if until <= now:
                self._raid_until.pop(gid, None)
        for gid, bucket in list(self._joins.items()):
            if not bucket:
                self._joins.pop(gid, None)
