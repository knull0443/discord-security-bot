"""Per-guild configuration and lifecycle persistence."""

from __future__ import annotations

import time
from typing import Any

from vigil.core.models import GuildSettings
from vigil.database.database import Database

_UPDATABLE = frozenset(
    {
        "prefix", "theme_color", "log_channel_id", "mod_log_channel_id",
        "jail_role_id", "jail_channel_id", "mute_role_id", "dm_owner_on_actions",
        "bypass_above_bot", "bypass_administrators", "bypass_whitelist",
        "antiraid_json", "automod_json", "removed_at",
    }
)


class GuildRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def ensure(self, guild_id: int, now: int | None = None) -> tuple[GuildSettings, bool]:
        """Create the default row if missing. Returns (settings, was_created)."""
        ts = int(now if now is not None else time.time())
        inserted = await self.db.execute(
            """
            INSERT OR IGNORE INTO guilds (guild_id, created_at, updated_at)
            VALUES (?, ?, ?)
            """,
            (guild_id, ts, ts),
        )
        row = await self.db.fetchone("SELECT * FROM guilds WHERE guild_id = ?", (guild_id,))
        if row is None:  # pragma: no cover - defensive
            raise RuntimeError("Failed to create guild settings")
        return GuildSettings.from_row(row), inserted > 0

    async def get(self, guild_id: int) -> GuildSettings | None:
        row = await self.db.fetchone("SELECT * FROM guilds WHERE guild_id = ?", (guild_id,))
        return GuildSettings.from_row(row) if row else None

    async def update(self, guild_id: int, *, now: int | None = None, **fields: Any) -> None:
        clean = {key: value for key, value in fields.items() if key in _UPDATABLE}
        if not clean:
            return
        ts = int(now if now is not None else time.time())
        assignments = ", ".join(f"{key} = ?" for key in clean)
        params = list(clean.values()) + [ts, guild_id]
        await self.db.execute(
            f"UPDATE guilds SET {assignments}, updated_at = ? WHERE guild_id = ?", params
        )

    async def mark_removed(self, guild_id: int, now: int | None = None) -> None:
        ts = int(now if now is not None else time.time())
        await self.db.execute(
            "UPDATE guilds SET removed_at = ?, updated_at = ? WHERE guild_id = ? AND removed_at IS NULL",
            (ts, ts, guild_id),
        )

    async def mark_active(self, guild_id: int, now: int | None = None) -> None:
        ts = int(now if now is not None else time.time())
        await self.db.execute(
            "UPDATE guilds SET removed_at = NULL, updated_at = ? WHERE guild_id = ? AND removed_at IS NOT NULL",
            (ts, guild_id),
        )

    async def list_guild_ids(self) -> list[int]:
        rows = await self.db.fetchall("SELECT guild_id FROM guilds ORDER BY guild_id")
        return [int(row["guild_id"]) for row in rows]

    async def list_removed_before(self, cutoff: int) -> list[int]:
        rows = await self.db.fetchall(
            "SELECT guild_id FROM guilds WHERE removed_at IS NOT NULL AND removed_at <= ?",
            (int(cutoff),),
        )
        return [int(row["guild_id"]) for row in rows]

    async def purge(self, guild_id: int) -> None:
        """Delete a guild and every per-guild row (cascade)."""
        async with self.db.transaction() as conn:
            await conn.execute("DELETE FROM guilds WHERE guild_id = ?", (guild_id,))

    async def reset_settings(self, guild_id: int, *, now: int | None = None) -> None:
        """Reset configurable settings to defaults, keeping lifecycle fields."""
        ts = int(now if now is not None else time.time())
        await self.db.execute(
            """
            UPDATE guilds SET
                prefix = ',', theme_color = 16766720, log_channel_id = NULL,
                mod_log_channel_id = NULL, jail_role_id = NULL, jail_channel_id = NULL,
                mute_role_id = NULL, dm_owner_on_actions = 1, bypass_above_bot = 1,
                bypass_administrators = 1, bypass_whitelist = 1,
                antiraid_json = '{}', automod_json = '{}', updated_at = ?
            WHERE guild_id = ?
            """,
            (ts, guild_id),
        )
