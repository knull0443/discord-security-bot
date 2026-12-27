"""Per-action limit and punishment storage."""

from __future__ import annotations

import time
from typing import Any, Mapping

from vigil.core.defaults import ALL_ACTIONS
from vigil.core.errors import ValidationError
from vigil.core.models import ActionConfig
from vigil.database.database import Database


def _from_row(row: Mapping[str, Any]) -> ActionConfig:
    return ActionConfig(
        enabled=bool(row["enabled"]),
        threshold=int(row["threshold"]),
        window_seconds=int(row["window_seconds"]),
        punishment=str(row["punishment"]),
        duration_seconds=int(row["duration_seconds"]),
    )


class ActionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def default(self, action_key: str) -> ActionConfig:
        try:
            cfg = ALL_ACTIONS[action_key].default
        except KeyError as exc:
            raise ValidationError(f"Unknown action `{action_key}`.") from exc
        return ActionConfig(**cfg.to_dict())

    async def get(self, guild_id: int, action_key: str) -> ActionConfig:
        default = self.default(action_key)
        row = await self.db.fetchone(
            "SELECT * FROM action_configs WHERE guild_id = ? AND action_key = ?",
            (guild_id, action_key),
        )
        if row is None:
            return default
        try:
            return _from_row(row).normalized()
        except ValidationError:
            return default

    async def all(self, guild_id: int) -> dict[str, ActionConfig]:
        result = {key: self.default(key) for key in ALL_ACTIONS}
        rows = await self.db.fetchall(
            "SELECT * FROM action_configs WHERE guild_id = ?", (guild_id,)
        )
        for row in rows:
            key = str(row["action_key"])
            if key not in result:
                continue
            try:
                result[key] = _from_row(row).normalized()
            except ValidationError:
                continue
        return result

    async def upsert(self, guild_id: int, action_key: str, config: ActionConfig) -> ActionConfig:
        if action_key not in ALL_ACTIONS:
            raise ValidationError(f"Unknown action `{action_key}`.")
        normalized = config.normalized()
        ts = int(time.time())
        await self.db.execute(
            """
            INSERT INTO action_configs
                (guild_id, action_key, enabled, threshold, window_seconds, punishment, duration_seconds, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, action_key) DO UPDATE SET
                enabled = excluded.enabled, threshold = excluded.threshold,
                window_seconds = excluded.window_seconds, punishment = excluded.punishment,
                duration_seconds = excluded.duration_seconds, updated_at = excluded.updated_at
            """,
            (
                guild_id, action_key, int(normalized.enabled), normalized.threshold,
                normalized.window_seconds, normalized.punishment, normalized.duration_seconds, ts,
            ),
        )
        return normalized

    async def delete(self, guild_id: int, action_key: str | None = None) -> None:
        if action_key is None:
            await self.db.execute("DELETE FROM action_configs WHERE guild_id = ?", (guild_id,))
        else:
            await self.db.execute(
                "DELETE FROM action_configs WHERE guild_id = ? AND action_key = ?",
                (guild_id, action_key),
            )
