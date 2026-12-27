"""Channel lockdown snapshots persistence."""

from __future__ import annotations

from dataclasses import dataclass

from vigil.database.database import Database


@dataclass(frozen=True, slots=True)
class LockdownState:
    guild_id: int
    channel_id: int
    previous_overwrite_json: str | None
    locked_by: int
    reason: str | None
    locked_at: int
    expires_at: int | None


def _from_row(row) -> LockdownState:
    return LockdownState(
        guild_id=int(row["guild_id"]), channel_id=int(row["channel_id"]),
        previous_overwrite_json=row["previous_overwrite_json"], locked_by=int(row["locked_by"]),
        reason=row["reason"], locked_at=int(row["locked_at"]), expires_at=row["expires_at"],
    )


class LockdownRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(self, state: LockdownState) -> None:
        await self.db.execute(
            """
            INSERT INTO lockdown_states
                (guild_id, channel_id, previous_overwrite_json, locked_by, reason, locked_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, channel_id) DO UPDATE SET
                previous_overwrite_json = excluded.previous_overwrite_json,
                locked_by = excluded.locked_by, reason = excluded.reason,
                locked_at = excluded.locked_at, expires_at = excluded.expires_at
            """,
            (
                state.guild_id, state.channel_id, state.previous_overwrite_json,
                state.locked_by, state.reason, state.locked_at, state.expires_at,
            ),
        )

    async def get(self, guild_id: int, channel_id: int) -> LockdownState | None:
        row = await self.db.fetchone(
            "SELECT * FROM lockdown_states WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        )
        return _from_row(row) if row else None

    async def delete(self, guild_id: int, channel_id: int) -> None:
        await self.db.execute(
            "DELETE FROM lockdown_states WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        )

    async def list_guild(self, guild_id: int) -> list[LockdownState]:
        rows = await self.db.fetchall(
            "SELECT * FROM lockdown_states WHERE guild_id = ? ORDER BY channel_id", (guild_id,)
        )
        return [_from_row(row) for row in rows]

    async def list_all(self) -> list[LockdownState]:
        rows = await self.db.fetchall("SELECT * FROM lockdown_states ORDER BY locked_at")
        return [_from_row(row) for row in rows]
