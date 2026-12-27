"""Audit-log lookup with retries and de-duplication.

Discord writes audit log entries shortly after the gateway event, so a lookup
performed immediately can miss the entry. This resolver retries a few times and
claims entries so an action is never counted twice.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict

import discord

log = logging.getLogger("vigil.audit")


class AuditResolver:
    def __init__(self, seen_limit: int = 6000, max_age_seconds: float = 90.0) -> None:
        self._seen: OrderedDict[int, float] = OrderedDict()
        self._seen_limit = seen_limit
        self._max_age = max_age_seconds

    def _remember(self, entry_id: int, now: float) -> None:
        self._seen[entry_id] = now
        self._seen.move_to_end(entry_id)
        while len(self._seen) > self._seen_limit:
            self._seen.popitem(last=False)

    def claim(self, entry_id: int, now: float | None = None) -> bool:
        """Return True if this audit entry has not been handled before."""
        ts = time.time() if now is None else now
        previous = self._seen.get(entry_id)
        if previous is not None and ts - previous <= 300:
            return False
        self._remember(entry_id, ts)
        return True

    async def find_entry(
        self,
        guild: discord.Guild,
        action: discord.AuditLogAction,
        target_id: int,
        *,
        attempts: int = 4,
        delays: tuple[float, ...] = (0.25, 0.5, 0.8, 1.2),
        max_age_seconds: float | None = None,
    ) -> discord.AuditLogEntry | None:
        """Find the freshest audit entry for ``action`` on ``target_id``."""
        max_age = self._max_age if max_age_seconds is None else max_age_seconds
        for attempt in range(max(1, attempts)):
            try:
                async for entry in guild.audit_logs(limit=8, action=action):
                    if not self._matches(entry, target_id, max_age):
                        continue
                    return entry
            except discord.Forbidden:
                log.warning("Missing View Audit Log permission in guild %s", guild.id)
                return None
            except discord.HTTPException as exc:
                log.debug("Audit lookup failed in guild %s: %s", guild.id, exc)
            if attempt < attempts - 1:
                await asyncio.sleep(delays[min(attempt, len(delays) - 1)])
        return None

    async def resolve_new(
        self,
        guild: discord.Guild,
        action: discord.AuditLogAction,
        target_id: int,
        *,
        attempts: int = 4,
        delays: tuple[float, ...] = (0.25, 0.5, 0.8, 1.2),
    ) -> discord.AuditLogEntry | None:
        entry = await self.find_entry(guild, action, target_id, attempts=attempts, delays=delays)
        if entry is None:
            return None
        if not self.claim(entry.id):
            return None
        return entry

    @staticmethod
    def _matches(entry: discord.AuditLogEntry, target_id: int, max_age_seconds: float) -> bool:
        try:
            if entry.target is None or int(entry.target.id) != int(target_id):
                return False
        except (AttributeError, TypeError, ValueError):
            return False
        try:
            age = (discord.utils.utcnow() - entry.created_at).total_seconds()
        except (TypeError, ValueError):
            age = 0.0
        return -5.0 <= age <= max_age_seconds
