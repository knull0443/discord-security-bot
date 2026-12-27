"""Jail records persistence."""

from __future__ import annotations

import json

from vigil.core.models import JailRecord
from vigil.database.database import Database


def _row_to_record(row) -> JailRecord:
    try:
        roles = tuple(int(x) for x in json.loads(row["role_ids_json"] or "[]"))
    except (ValueError, TypeError):
        roles = ()
    return JailRecord(
        guild_id=int(row["guild_id"]), user_id=int(row["user_id"]), role_ids=roles,
        jailed_by=int(row["jailed_by"]), reason=row["reason"],
        jailed_at=int(row["jailed_at"]), expires_at=row["expires_at"],
    )


class JailRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(self, record: JailRecord) -> None:
        await self.db.execute(
            """
            INSERT INTO jail_records
                (guild_id, user_id, role_ids_json, jailed_by, reason, jailed_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                role_ids_json = excluded.role_ids_json, jailed_by = excluded.jailed_by,
                reason = excluded.reason, jailed_at = excluded.jailed_at,
                expires_at = excluded.expires_at
            """,
            (
                record.guild_id, record.user_id, json.dumps(list(record.role_ids)),
                record.jailed_by, record.reason, record.jailed_at, record.expires_at,
            ),
        )

    async def get(self, guild_id: int, user_id: int) -> JailRecord | None:
        row = await self.db.fetchone(
            "SELECT * FROM jail_records WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return _row_to_record(row) if row else None

    async def delete(self, guild_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM jail_records WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )

    async def list_all(self) -> list[JailRecord]:
        rows = await self.db.fetchall("SELECT * FROM jail_records ORDER BY jailed_at")
        return [_row_to_record(row) for row in rows]

    async def list_guild(self, guild_id: int) -> list[JailRecord]:
        rows = await self.db.fetchall(
            "SELECT * FROM jail_records WHERE guild_id = ? ORDER BY jailed_at", (guild_id,)
        )
        return [_row_to_record(row) for row in rows]
