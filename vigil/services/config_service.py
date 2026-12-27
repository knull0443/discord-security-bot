"""In-memory guild configuration cache backed by SQLite repositories."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from vigil.core.defaults import ANTINUKE_KEYS, AUTOMOD_FILTER_NAMES, filter_key
from vigil.core.models import (
    ActionConfig,
    AntiRaidConfig,
    AutomodMeta,
    CommandGrant,
    GuildSettings,
)
from vigil.database.repositories import (
    AccessRepository,
    ActionRepository,
    GuildRepository,
    WhitelistRepository,
)

log = logging.getLogger("vigil.config")


@dataclass(slots=True)
class GuildBundle:
    settings: GuildSettings
    actions: dict[str, ActionConfig]
    whitelist: dict[str, set[int]] = field(default_factory=dict)
    grants: list[CommandGrant] = field(default_factory=list)
    command_enabled: dict[str, bool] = field(default_factory=dict)

    def whitelisted(self, target_type: str, target_id: int) -> bool:
        return target_id in self.whitelist.get(target_type, set())

    def is_command_enabled(self, command_key: str) -> bool:
        return self.command_enabled.get(command_key, True)


class ConfigService:
    """Loads a guild's whole configuration into one small cached bundle.

    Writes invalidate the bundle. Since guild configuration is read on every
    message/event, this keeps hot paths away from SQLite.
    """

    def __init__(
        self,
        guilds: GuildRepository,
        actions: ActionRepository,
        whitelist: WhitelistRepository,
        access: AccessRepository,
        default_prefix: str = ",",
        retention_days: int = 7,
    ) -> None:
        self.guilds = guilds
        self.actions = actions
        self.whitelist = whitelist
        self.access = access
        self.default_prefix = default_prefix
        self.retention_seconds = max(1, int(retention_days)) * 86400
        self._cache: dict[int, GuildBundle] = {}

    def invalidate(self, guild_id: int) -> None:
        self._cache.pop(guild_id, None)

    def peek(self, guild_id: int) -> GuildBundle | None:
        """Return the cached bundle without touching SQLite (or None)."""
        return self._cache.get(guild_id)

    async def _create_default(self, guild_id: int, now: int | None = None) -> GuildSettings:
        settings, _ = await self.guilds.ensure(guild_id, now=now)
        if self.default_prefix != ",":
            await self.guilds.update(guild_id, prefix=self.default_prefix, now=now)
            settings = await self.guilds.get(guild_id) or settings
        return settings

    async def get(self, guild_id: int) -> GuildBundle:
        cached = self._cache.get(guild_id)
        if cached is not None:
            return cached
        settings = await self.guilds.get(guild_id)
        if settings is None:
            settings = await self._create_default(guild_id)
        bundle = await self._load(guild_id, settings)
        self._cache[guild_id] = bundle
        return bundle

    async def reload(self, guild_id: int) -> GuildBundle:
        self.invalidate(guild_id)
        return await self.get(guild_id)

    async def _load(self, guild_id: int, settings: GuildSettings) -> GuildBundle:
        actions = await self.actions.all(guild_id)
        entries = await self.whitelist.list(guild_id)
        whitelist: dict[str, set[int]] = {"user": set(), "role": set(), "bot": set()}
        for entry in entries:
            whitelist.setdefault(entry.target_type, set()).add(entry.target_id)
        grants = await self.access.list_grants(guild_id)
        enabled = await self.access.list_settings(guild_id)
        return GuildBundle(
            settings=settings, actions=actions, whitelist=whitelist,
            grants=grants, command_enabled=enabled,
        )

    async def activate(self, guild_id: int, now: int | None = None) -> tuple[GuildBundle, bool, bool]:
        """Mark a guild active after the bot joins.

        Returns ``(bundle, created_new, restored_existing)``. If a previous row
        still exists within the retention window its settings are kept. A row
        whose retention window elapsed is purged and recreated with defaults.
        """
        ts = int(now if now is not None else time.time())
        existing = await self.guilds.get(guild_id)
        if existing is not None and existing.removed_at is not None:
            if ts - int(existing.removed_at) > self.retention_seconds:
                await self.guilds.purge(guild_id)
                existing = None
        if existing is None:
            settings = await self._create_default(guild_id, now=ts)
            bundle = await self._load(guild_id, settings)
            self._cache[guild_id] = bundle
            return bundle, True, False

        restored = existing.removed_at is not None
        if restored:
            await self.guilds.mark_active(guild_id, now=ts)
        bundle = await self.reload(guild_id)
        return bundle, False, restored

    async def deactivate(self, guild_id: int, now: int | None = None) -> None:
        await self.guilds.mark_removed(guild_id, now=now)
        self.invalidate(guild_id)

    async def purge(self, guild_id: int) -> None:
        await self.guilds.purge(guild_id)
        self.invalidate(guild_id)

    async def update_settings(self, guild_id: int, **fields: Any) -> GuildBundle:
        await self.guilds.ensure(guild_id)
        await self.guilds.update(guild_id, **fields)
        return await self.reload(guild_id)

    async def save_action(self, guild_id: int, action_key: str, config: ActionConfig) -> GuildBundle:
        await self.guilds.ensure(guild_id)
        await self.actions.upsert(guild_id, action_key, config)
        return await self.reload(guild_id)

    async def reset_action(self, guild_id: int, action_key: str | None = None) -> GuildBundle:
        await self.guilds.ensure(guild_id)
        await self.actions.delete(guild_id, action_key)
        return await self.reload(guild_id)

    async def update_antiraid(self, guild_id: int, **changes: Any) -> GuildBundle:
        bundle = await self.get(guild_id)
        data = bundle.settings.antiraid.to_dict()
        data.update(changes)
        cfg = AntiRaidConfig(**data).validate()
        return await self.update_settings(guild_id, antiraid_json=json.dumps(cfg.to_dict(), separators=(",", ":")))

    async def update_automod_meta(self, guild_id: int, **changes: Any) -> GuildBundle:
        bundle = await self.get(guild_id)
        domains = list(changes.get("allowed_domains", bundle.settings.automod.allowed_domains))
        channels = list(changes.get("ignored_channels", bundle.settings.automod.ignored_channels))
        meta = AutomodMeta(allowed_domains=domains, ignored_channels=channels)
        return await self.update_settings(guild_id, automod_json=meta.to_json())

    async def whitelist_add(
        self, guild_id: int, target_type: str, target_id: int, added_by: int, note: str | None = None
    ) -> bool:
        await self.guilds.ensure(guild_id)
        created = await self.whitelist.add(guild_id, target_type, target_id, added_by, note)
        self.invalidate(guild_id)
        return created

    async def whitelist_remove(self, guild_id: int, target_type: str, target_id: int) -> bool:
        removed = await self.whitelist.remove(guild_id, target_type, target_id)
        self.invalidate(guild_id)
        return removed

    async def whitelist_clear(self, guild_id: int) -> int:
        count = await self.whitelist.clear(guild_id)
        self.invalidate(guild_id)
        return count

    async def grant_add(
        self, guild_id: int, command_key: str, target_type: str, target_id: int,
        unlimited: bool, added_by: int,
    ) -> bool:
        await self.guilds.ensure(guild_id)
        created = await self.access.add_grant(
            guild_id, command_key, target_type, target_id, unlimited, added_by
        )
        self.invalidate(guild_id)
        return created

    async def grant_remove(
        self, guild_id: int, command_key: str, target_type: str, target_id: int
    ) -> bool:
        removed = await self.access.remove_grant(guild_id, command_key, target_type, target_id)
        self.invalidate(guild_id)
        return removed

    async def set_command_enabled(self, guild_id: int, command_key: str, enabled: bool) -> None:
        await self.guilds.ensure(guild_id)
        await self.access.set_enabled(guild_id, command_key, enabled)
        self.invalidate(guild_id)

    async def reset_command_enabled(self, guild_id: int, command_key: str) -> None:
        await self.access.clear_enabled(guild_id, command_key)
        self.invalidate(guild_id)

    async def reset_access(self, guild_id: int, command_key: str | None = None) -> None:
        await self.access.reset(guild_id, command_key)
        self.invalidate(guild_id)

    async def reset_guild_settings(self, guild_id: int) -> GuildBundle:
        """Reset server settings, action policies, whitelist and command access."""
        await self.guilds.ensure(guild_id)
        await self.guilds.reset_settings(guild_id)
        await self.actions.delete(guild_id)
        await self.whitelist.clear(guild_id)
        await self.access.reset(guild_id)
        await self.update_default_prefix_after_reset(guild_id)
        return await self.reload(guild_id)

    async def update_default_prefix_after_reset(self, guild_id: int) -> None:
        if self.default_prefix != ",":
            await self.guilds.update(guild_id, prefix=self.default_prefix)

    def antinuke_actions(self, bundle: GuildBundle) -> list[tuple[str, ActionConfig]]:
        return [(key, bundle.actions[key]) for key in ANTINUKE_KEYS]

    def automod_actions(self, bundle: GuildBundle) -> list[tuple[str, ActionConfig]]:
        return [(filter_key(name), bundle.actions[filter_key(name)]) for name in AUTOMOD_FILTER_NAMES]
