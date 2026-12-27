"""Vigil Security bot: wiring, lifecycle and startup reconciliation."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import discord
from discord.ext import commands

from vigil.commands.error_handler import handle_prefix_error, handle_tree_error
from vigil.config import Settings
from vigil.constants import get_bot_name, set_bot_name
from vigil.database import Database
from vigil.database.repositories import (
    AccessRepository,
    ActionRepository,
    GuildRepository,
    JailRepository,
    LockdownRepository,
    ModerationRepository,
    MuteRepository,
    WhitelistRepository,
)
from vigil.security.antibot import AntiBotService
from vigil.security.antinuke import AntiNukeService
from vigil.security.antiraid import AntiRaidService
from vigil.security.audit import AuditResolver
from vigil.security.automod import AutoModService
from vigil.security.counters import ActionMeter
from vigil.security.jail import JailService
from vigil.security.lockdown import LockService
from vigil.security.mute import MuteService
from vigil.security.policy import PolicyService
from vigil.security.sanctions import SanctionService
from vigil.services.config_service import ConfigService
from vigil.services.notifications import NotificationService
from vigil.services.welcome import WelcomeService

log = logging.getLogger("vigil.bot")

CORE_EXTENSIONS: tuple[str, ...] = (
    "vigil.events.lifecycle",
    "vigil.events.guild_events",
    "vigil.events.messages",
    "vigil.tasks.maintenance",
    "vigil.commands.utility.info",
    "vigil.commands.utility.help",
    "vigil.commands.utility.dashboard",
    "vigil.commands.moderation.actions",
    "vigil.commands.moderation.timeouts",
    "vigil.commands.moderation.jail",
    "vigil.commands.moderation.warnings",
    "vigil.commands.moderation.messages",
    "vigil.commands.moderation.locks",
    "vigil.commands.moderation.cases",
    "vigil.commands.configuration.config",
    "vigil.commands.configuration.antinuke",
    "vigil.commands.configuration.antiraid",
    "vigil.commands.configuration.automod",
    "vigil.commands.configuration.whitelist",
    "vigil.commands.configuration.access",
)


class PersonalCommandTree(discord.app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return self.client.is_active_guild(interaction.guild_id)


class VigilBot(commands.Bot):
    """Security and moderation for up to three Discord servers."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.message_content = True
        intents.moderation = True
        super().__init__(
            command_prefix=self.get_prefix,
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
            help_command=None,
            tree_cls=PersonalCommandTree,
            case_insensitive=True,
            strip_after_prefix=True,
            chunk_guilds_at_startup=True,
            activity=discord.Activity(type=discord.ActivityType.watching, name="for threats • ,help"),
        )
        self.settings = settings
        self.start_time = time.time()
        self._ready_logged = False
        self._reconcile_lock = asyncio.Lock()
        set_bot_name(settings.bot_name)

        # Storage
        self.db = Database(settings.database_path)
        self.guild_repo = GuildRepository(self.db)
        self.action_repo = ActionRepository(self.db)
        self.whitelist_repo = WhitelistRepository(self.db)
        self.access_repo = AccessRepository(self.db)
        self.moderation_repo = ModerationRepository(self.db)
        self.jail_repo = JailRepository(self.db)
        self.mute_repo = MuteRepository(self.db)
        self.lockdown_repo = LockdownRepository(self.db)

        # Core services
        self.config = ConfigService(
            self.guild_repo,
            self.action_repo,
            self.whitelist_repo,
            self.access_repo,
            default_prefix=settings.default_prefix,
            retention_days=settings.config_retention_days,
        )
        self.policy = PolicyService(self)
        self.action_meter = ActionMeter()
        self.filter_meter = ActionMeter()
        self.audit = AuditResolver()
        self.notifications = NotificationService(self)
        self.welcome = WelcomeService(self)
        self.sanctions = SanctionService(self)
        self.jail = JailService(self)
        self.mute = MuteService(self)
        self.lockdown = LockService(self)
        self.antinuke = AntiNukeService(self)
        self.antibot = AntiBotService(self)
        self.antiraid = AntiRaidService(self)
        self.automod = AutoModService(self)

        self.tree.on_error = self._on_tree_error

    @property
    def brand_name(self) -> str:
        """Owner-chosen name: BOT_NAME override, else the Discord bot account name."""
        if self.settings.bot_name:
            return self.settings.bot_name
        account_name = getattr(self.user, "name", None)
        if isinstance(account_name, str) and account_name.strip():
            return account_name.strip()
        return get_bot_name()

    def _refresh_bot_name(self) -> str:
        name = self.brand_name
        set_bot_name(name)
        return name

    @property
    def active_guilds(self) -> list[discord.Guild]:
        if self.settings.guild_id is not None:
            return [guild for guild in self.guilds if guild.id == self.settings.guild_id]
        # Keep the earliest installations active when another server adds the bot.
        def install_order(guild: discord.Guild) -> tuple[float, int]:
            member = guild.me
            joined = member.joined_at if member else None
            return (joined or discord.utils.snowflake_time(guild.id)).timestamp(), guild.id

        return sorted(self.guilds, key=install_order)[:3]

    def is_active_guild(self, guild_id: int | None) -> bool:
        return guild_id is not None and any(guild.id == guild_id for guild in self.active_guilds)

    # ------------------------------------------------------------------ prefix
    async def get_prefix(self, message: discord.Message) -> Any:
        prefix = self.settings.default_prefix
        if message.guild is not None:
            cached = self.config.peek(message.guild.id)
            if cached is not None:
                prefix = cached.settings.prefix
            else:
                try:
                    stored = await self.guild_repo.get(message.guild.id)
                except Exception:
                    stored = None
                if stored is not None:
                    prefix = stored.prefix
        return commands.when_mentioned_or(prefix)(self, message)

    # ----------------------------------------------------------------- startup
    async def setup_hook(self) -> None:
        self._refresh_bot_name()
        await self.db.connect()
        log.info("Database connected at %s", self.db.path)

        failures: list[str] = []
        for extension in CORE_EXTENSIONS:
            try:
                await self.load_extension(extension)
            except Exception:
                failures.append(extension)
                log.exception("Failed to load extension %s", extension)
        if failures:
            raise RuntimeError(f"Failed to load extension(s): {', '.join(failures)}")
        log.info("Loaded %d extensions", len(CORE_EXTENSIONS))
        await self.sync_application_commands()

    async def reconcile_guilds(self) -> None:
        async with self._reconcile_lock:
            await self._reconcile_guilds()

    async def _reconcile_guilds(self) -> None:
        """Reconcile guild membership with stored configuration at startup.

        Guilds joined while Vigil was offline get a fresh configuration and a
        welcome DM. Guilds removed while offline are marked removed so the
        retention window is respected. Expired rows are purged, and rows that
        were removed but are present again are restored.
        """
        now = int(time.time())
        present = {guild.id for guild in self.guilds}
        for guild in self.active_guilds:
            try:
                bundle, created, restored = await self.config.activate(guild.id, now=now)
            except Exception:
                log.exception("Could not activate configuration for guild %s", guild.id)
                continue
            if created or restored:
                await self.welcome.send_join_welcome(
                    guild, created=created, restored=restored, prefix=bundle.settings.prefix
                )

        for guild_id in await self.guild_repo.list_guild_ids():
            if guild_id in present:
                continue
            row = await self.guild_repo.get(guild_id)
            if row is not None and row.removed_at is None:
                await self.guild_repo.mark_removed(guild_id, now=now)
                self.config.invalidate(guild_id)
                log.info("Guild %s is no longer present; retention window started", guild_id)

        cutoff = now - self.config.retention_seconds
        purged = 0
        for guild_id in await self.guild_repo.list_removed_before(cutoff):
            if guild_id in present:
                continue
            await self.config.purge(guild_id)
            purged += 1
        if purged:
            log.info("Purged configuration for %d expired guild(s)", purged)

    async def sync_application_commands(self) -> None:
        try:
            guild_id = self.settings.guild_id
            if guild_id is None:
                synced = await self.tree.sync()
            else:
                guild = discord.Object(id=guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
            log.info("Synced %s slash commands", len(synced))
        except discord.HTTPException:
            log.exception("Slash command sync failed. Prefix commands are still available.")

    async def on_message(self, message: discord.Message) -> None:
        """Leave message routing to the MessageEvents cog."""
        return

    # ------------------------------------------------------------------ events
    async def on_ready(self) -> None:
        await self.reconcile_guilds()
        if self._ready_logged:
            return
        self._ready_logged = True
        name = self._refresh_bot_name()
        log.info(
            "%s is online as %s (%s) in %d active server(s)",
            name, self.user, getattr(self.user, "id", "?"), len(self.active_guilds),
        )

    async def on_command_error(self, ctx: commands.Context, error: Exception) -> None:
        await handle_prefix_error(self, ctx, error)

    async def _on_tree_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await handle_tree_error(self, interaction, error)

    # ---------------------------------------------------------------- shutdown
    async def close(self) -> None:
        try:
            await super().close()
        finally:
            await self.db.close()
