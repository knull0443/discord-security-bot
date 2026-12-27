"""Moderation cases and warnings persistence."""

from __future__ import annotations

import json
import time
from typing import Any

from vigil.core.models import ModerationCase, WarningEntry
from vigil.database.database import Database


def _row_to_case(row) -> ModerationCase:
    try:
        metadata = json.loads(row["metadata_json"] or "{}")
    except (ValueError, TypeError):
        metadata = {}
    return ModerationCase(
        id=int(row["id"]), guild_id=int(row["guild_id"]), action=str(row["action"]),
        target_id=row["target_id"], moderator_id=int(row["moderator_id"]),
        reason=row["reason"], duration_seconds=row["duration_seconds"],
        metadata=metadata if isinstance(metadata, dict) else {},
        created_at=int(row["created_at"]),
    )


def _row_to_warning(row) -> WarningEntry:
    return WarningEntry(
        id=int(row["id"]), guild_id=int(row["guild_id"]), user_id=int(row["user_id"]),
        moderator_id=int(row["moderator_id"]), reason=str(row["reason"]),
        case_id=row["case_id"], created_at=int(row["created_at"]),
    )


class ModerationRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_case(
        self, guild_id: int, action: str, target_id: int | None, moderator_id: int,
        reason: str | None = None, duration_seconds: int | None = None,
        metadata: dict[str, Any] | None = None, now: int | None = None,
    ) -> ModerationCase:
        ts = int(now if now is not None else time.time())
        case_id = await self.db.execute_insert(
            """
            INSERT INTO moderation_cases
                (guild_id, action, target_id, moderator_id, reason, duration_seconds, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id, action, target_id, moderator_id, reason, duration_seconds,
                json.dumps(metadata or {}, separators=(",", ":")), ts,
            ),
        )
        return ModerationCase(
            id=case_id, guild_id=guild_id, action=action, target_id=target_id,
            moderator_id=moderator_id, reason=reason, duration_seconds=duration_seconds,
            metadata=metadata or {}, created_at=ts,
        )

    async def get_case(self, guild_id: int, case_id: int) -> ModerationCase | None:
        row = await self.db.fetchone(
            "SELECT * FROM moderation_cases WHERE guild_id = ? AND id = ?", (guild_id, case_id)
        )
        return _row_to_case(row) if row else None

    async def list_cases(
        self, guild_id: int, *, target_id: int | None = None, limit: int = 10, offset: int = 0
    ) -> list[ModerationCase]:
        if target_id is not None:
            rows = await self.db.fetchall(
                """
                SELECT * FROM moderation_cases
                WHERE guild_id = ? AND target_id = ? ORDER BY id DESC LIMIT ? OFFSET ?
                """,
                (guild_id, target_id, limit, offset),
            )
        else:
            rows = await self.db.fetchall(
                "SELECT * FROM moderation_cases WHERE guild_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
                (guild_id, limit, offset),
            )
        return [_row_to_case(row) for row in rows]

    async def create_warning(
        self, guild_id: int, user_id: int, moderator_id: int, reason: str,
        case_id: int | None = None, now: int | None = None,
    ) -> WarningEntry:
        ts = int(now if now is not None else time.time())
        warning_id = await self.db.execute_insert(
            """
            INSERT INTO warnings (guild_id, user_id, moderator_id, reason, case_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (guild_id, user_id, moderator_id, reason, case_id, ts),
        )
        return WarningEntry(
            id=warning_id, guild_id=guild_id, user_id=user_id, moderator_id=moderator_id,
            reason=reason, case_id=case_id, created_at=ts,
        )

    async def get_warning(self, guild_id: int, warning_id: int) -> WarningEntry | None:
        row = await self.db.fetchone(
            "SELECT * FROM warnings WHERE guild_id = ? AND id = ?", (guild_id, warning_id)
        )
        return _row_to_warning(row) if row else None

    async def list_warnings(
        self, guild_id: int, user_id: int, *, limit: int = 50, offset: int = 0
    ) -> list[WarningEntry]:
        rows = await self.db.fetchall(
            """
            SELECT * FROM warnings WHERE guild_id = ? AND user_id = ?
            ORDER BY id DESC LIMIT ? OFFSET ?
            """,
            (guild_id, user_id, limit, offset),
        )
        return [_row_to_warning(row) for row in rows]

    async def delete_warning(self, guild_id: int, warning_id: int) -> WarningEntry | None:
        warning = await self.get_warning(guild_id, warning_id)
        if warning is None:
            return None
        await self.db.execute(
            "DELETE FROM warnings WHERE guild_id = ? AND id = ?", (guild_id, warning_id)
        )
        return warning

    async def count_cases(self, guild_id: int, *, target_id: int | None = None) -> int:
        if target_id is not None:
            return int(await self.db.scalar(
                "SELECT COUNT(*) FROM moderation_cases WHERE guild_id = ? AND target_id = ?",
                (guild_id, target_id), 0,
            ))
        return int(await self.db.scalar(
            "SELECT COUNT(*) FROM moderation_cases WHERE guild_id = ?", (guild_id,), 0
        ))

    async def count_warnings(self, guild_id: int, user_id: int) -> int:
        return int(await self.db.scalar(
            "SELECT COUNT(*) FROM warnings WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id), 0,
        ))
