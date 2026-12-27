"""Moderation command grants and enable/disable overrides."""

from __future__ import annotations

import time

from vigil.core.models import CommandGrant
from vigil.database.database import Database


class AccessRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def add_grant(
        self, guild_id: int, command_key: str, target_type: str, target_id: int,
        unlimited: bool, added_by: int,
    ) -> bool:
        ts = int(time.time())
        created = await self.db.execute(
            """
            INSERT OR IGNORE INTO command_grants
                (guild_id, command_key, target_type, target_id, unlimited, added_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (guild_id, command_key, target_type, target_id, int(unlimited), added_by, ts),
        )
        if created == 0:
            await self.db.execute(
                """
                UPDATE command_grants SET unlimited = ?, added_by = ?
                WHERE guild_id = ? AND command_key = ? AND target_type = ? AND target_id = ?
                """,
                (int(unlimited), added_by, guild_id, command_key, target_type, target_id),
            )
        return created > 0

    async def remove_grant(
        self, guild_id: int, command_key: str, target_type: str, target_id: int
    ) -> bool:
        removed = await self.db.execute(
            """
            DELETE FROM command_grants
            WHERE guild_id = ? AND command_key = ? AND target_type = ? AND target_id = ?
            """,
            (guild_id, command_key, target_type, target_id),
        )
        return removed > 0

    async def list_grants(self, guild_id: int, command_key: str | None = None) -> list[CommandGrant]:
        if command_key:
            rows = await self.db.fetchall(
                "SELECT * FROM command_grants WHERE guild_id = ? AND command_key = ? ORDER BY command_key, target_type, created_at",
                (guild_id, command_key),
            )
        else:
            rows = await self.db.fetchall(
                "SELECT * FROM command_grants WHERE guild_id = ? ORDER BY command_key, target_type, created_at",
                (guild_id,),
            )
        return [
            CommandGrant(
                guild_id=int(r["guild_id"]), command_key=str(r["command_key"]),
                target_type=str(r["target_type"]), target_id=int(r["target_id"]),
                unlimited=bool(r["unlimited"]), added_by=int(r["added_by"]),
                created_at=int(r["created_at"]),
            )
            for r in rows
        ]

    async def set_enabled(self, guild_id: int, command_key: str, enabled: bool) -> None:
        await self.db.execute(
            """
            INSERT INTO command_settings (guild_id, command_key, enabled, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, command_key) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at
            """,
            (guild_id, command_key, int(enabled), int(time.time())),
        )

    async def list_settings(self, guild_id: int) -> dict[str, bool]:
        rows = await self.db.fetchall(
            "SELECT command_key, enabled FROM command_settings WHERE guild_id = ?", (guild_id,)
        )
        return {str(r["command_key"]): bool(r["enabled"]) for r in rows}

    async def clear_enabled(self, guild_id: int, command_key: str) -> None:
        await self.db.execute(
            "DELETE FROM command_settings WHERE guild_id = ? AND command_key = ?",
            (guild_id, command_key),
        )

    async def reset(self, guild_id: int, command_key: str | None = None) -> None:
        if command_key:
            await self.db.execute(
                "DELETE FROM command_grants WHERE guild_id = ? AND command_key = ?",
                (guild_id, command_key),
            )
            await self.db.execute(
                "DELETE FROM command_settings WHERE guild_id = ? AND command_key = ?",
                (guild_id, command_key),
            )
        else:
            await self.db.execute("DELETE FROM command_grants WHERE guild_id = ?", (guild_id,))
            await self.db.execute("DELETE FROM command_settings WHERE guild_id = ?", (guild_id,))
