"""Per-guild whitelist persistence (users, roles and trusted bots)."""

from __future__ import annotations

import time

from vigil.core.models import WhitelistEntry
from vigil.database.database import Database

VALID_TYPES = ("user", "role", "bot")


class WhitelistRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add(
        self, guild_id: int, target_type: str, target_id: int, added_by: int, note: str | None = None
    ) -> bool:
        if target_type not in VALID_TYPES:
            raise ValueError(f"Invalid whitelist type: {target_type}")
        ts = int(time.time())
        inserted = await self.db.execute(
            """
            INSERT OR IGNORE INTO whitelist_entries
                (guild_id, target_type, target_id, added_by, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, target_type, target_id, added_by, note, ts),
        )
        return inserted > 0

    async def remove(self, guild_id: int, target_type: str, target_id: int) -> bool:
        removed = await self.db.execute(
            "DELETE FROM whitelist_entries WHERE guild_id = ? AND target_type = ? AND target_id = ?",
            (guild_id, target_type, target_id),
        )
        return removed > 0

    async def list(self, guild_id: int, target_type: str | None = None) -> list[WhitelistEntry]:
        if target_type:
            rows = await self.db.fetchall(
                "SELECT * FROM whitelist_entries WHERE guild_id = ? AND target_type = ? ORDER BY target_type, created_at",
                (guild_id, target_type),
            )
        else:
            rows = await self.db.fetchall(
                "SELECT * FROM whitelist_entries WHERE guild_id = ? ORDER BY target_type, created_at",
                (guild_id,),
            )
        return [
            WhitelistEntry(
                guild_id=int(r["guild_id"]), target_type=str(r["target_type"]),
                target_id=int(r["target_id"]), added_by=int(r["added_by"]),
                note=r["note"], created_at=int(r["created_at"]),
            )
            for r in rows
        ]

    async def clear(self, guild_id: int) -> int:
        return await self.db.execute("DELETE FROM whitelist_entries WHERE guild_id = ?", (guild_id,))
