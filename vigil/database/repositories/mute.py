"""Mute records persistence."""

from __future__ import annotations

from vigil.core.models import MuteRecord
from vigil.database.database import Database


def _row_to_record(row) -> MuteRecord:
    return MuteRecord(
        guild_id=int(row["guild_id"]), user_id=int(row["user_id"]),
        muted_by=int(row["muted_by"]), reason=row["reason"],
        muted_at=int(row["muted_at"]), expires_at=row["expires_at"],
    )


class MuteRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(self, record: MuteRecord) -> None:
        await self.db.execute(
            """
            INSERT INTO mute_records
                (guild_id, user_id, muted_by, reason, muted_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                muted_by = excluded.muted_by, reason = excluded.reason,
                muted_at = excluded.muted_at, expires_at = excluded.expires_at
            """,
            (
                record.guild_id, record.user_id, record.muted_by, record.reason,
                record.muted_at, record.expires_at,
            ),
        )

    async def get(self, guild_id: int, user_id: int) -> MuteRecord | None:
        row = await self.db.fetchone(
            "SELECT * FROM mute_records WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return _row_to_record(row) if row else None

    async def delete(self, guild_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM mute_records WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )

    async def list_all(self) -> list[MuteRecord]:
        rows = await self.db.fetchall("SELECT * FROM mute_records ORDER BY muted_at")
        return [_row_to_record(row) for row in rows]

    async def list_guild(self, guild_id: int) -> list[MuteRecord]:
        rows = await self.db.fetchall(
            "SELECT * FROM mute_records WHERE guild_id = ? ORDER BY muted_at", (guild_id,)
        )
        return [_row_to_record(row) for row in rows]
