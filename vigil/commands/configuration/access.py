"""Command access control: view access, grants, revokes, enable/disable and resets."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog
from vigil.core.defaults import COMMAND_ACTION_MAP, COMMAND_KEYS, normalize_command_key
from vigil.core.embeds import EmbedFactory, chunk_lines
from vigil.core.errors import NotFoundError
from vigil.core.models import CommandGrant
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot

BYPASS_LABELS: tuple[tuple[str, str], ...] = (
    ("bypass_above_bot", "above-bot roles"),
    ("bypass_administrators", "administrators"),
    ("bypass_whitelist", "whitelist"),
)
MAX_GRANT_FIELDS = 18


def _active_bypass_groups(bundle: GuildBundle) -> list[str]:
    settings = bundle.settings
    return [label for column, label in BYPASS_LABELS if getattr(settings, column)]


def _mode_line(bundle: GuildBundle) -> str:
    groups = _active_bypass_groups(bundle)
    if not groups:
        return (
            "🚨 **Strict mode** — all default bypass groups are off. Only the server owner "
            "and members with an explicit grant can use commands."
        )
    return (
        "Default bypass is active for **" + ", ".join(groups) + "**. These members can use every enabled "
        "command (and ignore anti-nuke quotas for `ban`, `softban` and `kick`)."
    )


async def command_options(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    query = current.strip().casefold().lstrip("/,")
    matches = sorted(key for key in COMMAND_KEYS if query in key)
    return [app_commands.Choice(name=key, value=key) for key in matches[:25]]


class AccessCommands(VigilCog):
    """Owner/authorized configuration of who may use which commands."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    # ------------------------------------------------------------------ helpers
    def _target_text(self, guild: discord.Guild, target_type: str, target_id: int) -> str:
        if target_type == "role":
            role = guild.get_role(target_id)
            if role is not None:
                return role.mention
            return f"`{target_id}` (deleted role)"
        member = guild.get_member(target_id)
        if member is not None:
            return f"{member.mention} (`{member.id}`)"
        return f"<@{target_id}> (`{target_id}`)"

    def _grant_type(self, grant: CommandGrant) -> str:
        return "♾️ Unlimited" if grant.unlimited else "⏳ Limited"

    def _overview_embed(self, guild: discord.Guild, bundle: GuildBundle) -> discord.Embed:
        prefix = bundle.settings.prefix
        embed = EmbedFactory.base(
            "🔐 Command Access",
            "The **server owner** always has unlimited access to every command, including "
            "disabled ones.\n"
            + _mode_line(bundle)
            + "\nMembers without bypass need an explicit **user or role grant** per command. "
            "Grants are **limited** by default and count against the matching anti-nuke quota "
            "(`ban`/`softban` → `ban`, `kick` → `kick`); at the limit the command is refused without "
            "punishment. **Unlimited** grants skip that quota.\n"
            f"Manage with `{prefix}access grant|grantrole|revoke|revokerole|enable|disable|reset|resetall`.",
            color=bundle.settings.theme_color,
        )

        disabled = sorted(
            key for key in COMMAND_KEYS if not bundle.is_command_enabled(key)
        )
        EmbedFactory.add_field(
            embed,
            f"Disabled Commands ({len(disabled)})",
            ", ".join(f"`{key}`" for key in disabled) if disabled else "None — every command is enabled.",
            inline=False,
        )

        grouped: dict[str, list[CommandGrant]] = {}
        for grant in bundle.grants:
            grouped.setdefault(grant.command_key, []).append(grant)
        if not grouped:
            EmbedFactory.add_field(embed, "Explicit Grants (0)", "No explicit grants configured.", inline=False)
        else:
            fields_used = 0
            truncated = False
            for command_key in sorted(grouped):
                lines = [
                    f"• {self._target_text(guild, grant.target_type, grant.target_id)} — {self._grant_type(grant)}"
                    for grant in grouped[command_key]
                ]
                chunks = chunk_lines(lines, 1000)
                for index, chunk in enumerate(chunks):
                    if fields_used >= MAX_GRANT_FIELDS:
                        truncated = True
                        break
                    suffix = f" ({index + 1}/{len(chunks)})" if len(chunks) > 1 else ""
                    EmbedFactory.add_field(
                        embed, f"`{command_key}`{suffix}", chunk, inline=False
                    )
                    fields_used += 1
                if truncated:
                    break
            if truncated:
                EmbedFactory.add_field(
                    embed,
                    "More Grants",
                    f"Only part of the grant list fits here. Use `{prefix}access view <command>` for a specific command.",
                    inline=False,
                )

        without = [key for key in COMMAND_KEYS if key not in grouped]
        EmbedFactory.add_field(
            embed,
            f"Commands Without Explicit Grants ({len(without)})",
            ", ".join(f"`{key}`" for key in without) if without else "Every command has at least one explicit grant.",
            inline=False,
        )
        return embed

    def _command_embed(self, guild: discord.Guild, bundle: GuildBundle, command_key: str) -> discord.Embed:
        prefix = bundle.settings.prefix
        enabled = bundle.is_command_enabled(command_key)
        grants = [grant for grant in bundle.grants if grant.command_key == command_key]
        embed = EmbedFactory.base(
            f"🔐 Command Access — `{command_key}`",
            f"Status: {'✅ Enabled' if enabled else '🚫 Disabled (the server owner can still use it)'}",
            color=bundle.settings.theme_color,
        )
        groups = _active_bypass_groups(bundle)
        if not enabled:
            base_access = (
                "Only the **server owner** can use it while it is disabled — the disabled "
                "flag applies to everyone else, including bypass members and grant holders."
            )
        elif groups:
            base_access = (
                "Allowed without a grant: the **server owner** and members covered by active "
                f"bypass ({', '.join(groups)})."
            )
        else:
            base_access = (
                "Allowed without a grant: **server owner** only. **Strict mode** is active, "
                "so above-bot roles, administrators and the whitelist do not bypass command access."
            )
        EmbedFactory.add_field(embed, "Access Without a Grant", base_access, inline=False)
        if grants:
            lines = [
                f"• {self._target_text(guild, grant.target_type, grant.target_id)} — {self._grant_type(grant)}"
                for grant in grants
            ]
            chunks = chunk_lines(lines, 1000)
            for index, chunk in enumerate(chunks[:6]):
                name = (
                    f"Explicit Grants ({len(grants)})" if len(chunks) == 1
                    else f"Explicit Grants ({index + 1}/{len(chunks)})"
                )
                EmbedFactory.add_field(embed, name, chunk, inline=False)
            if len(chunks) > 6:
                EmbedFactory.add_field(
                    embed, "More Grants",
                    f"{len(chunks) - 6} more batch(es) are not shown; use `{prefix}access view` for the overview.",
                    inline=False,
                )
        else:
            EmbedFactory.add_field(embed, "Explicit Grants (0)", "No explicit grants for this command.", inline=False)
        quota_action = COMMAND_ACTION_MAP.get(command_key)
        if quota_action is not None:
            quota = bundle.actions[quota_action]
            quota_text = (
                f"This command consumes the `{quota_action}` anti-nuke quota, which is currently "
                + (
                    f"**{quota.threshold} use(s) per {quota.window_seconds}s** (shared with manual actions)."
                    if quota.enabled
                    else "**disabled** — the command is not limited by anti-nuke while the policy is off."
                )
                + "\nLimited grant holders are refused at the quota (no punishment); unlimited grant holders "
                "and bypass members are not limited."
            )
            EmbedFactory.add_field(embed, "Anti-Nuke Quota", quota_text, inline=False)
        EmbedFactory.add_field(
            embed,
            "Manage",
            f"`{prefix}access grant {command_key} @user [unlimited]` · "
            f"`{prefix}access grantrole {command_key} @role [unlimited]`\n"
            f"`{prefix}access revoke {command_key} @user` · `{prefix}access revokerole {command_key} @role`\n"
            f"`{prefix}access {'disable' if enabled else 'enable'} {command_key}` · "
            f"`{prefix}access reset {command_key}`",
            inline=False,
        )
        return embed

    def _saved_grant_embed(
        self, bundle: GuildBundle, command_key: str, target_text: str, unlimited: bool, created: bool,
        target_label: str, *, public: bool = False,
    ) -> discord.Embed:
        embed = EmbedFactory.base(
            "✅ Command Grant Saved",
            (
                f"**{target_label}** {target_text} is now authorized to use `{command_key}`."
                if created
                else f"Updated the existing grant: **{target_label}** {target_text} for `{command_key}`."
            ),
            color=bundle.settings.theme_color,
        )
        EmbedFactory.add_field(embed, "Command", f"`{command_key}`")
        EmbedFactory.add_field(embed, "Grant Type", "♾️ Unlimited" if unlimited else "⏳ Limited")
        if public:
            EmbedFactory.add_field(
                embed,
                "Public Command",
                f"Every member has the @everyone role, so `{command_key}` is now usable by the whole server"
                + (" with unlimited quota." if unlimited else " (limited grant: the shared anti-nuke quota still applies where relevant)."),
                inline=False,
            )
        if unlimited:
            effect = "Ignores the anti-nuke quota when using this command and has no count limit."
        else:
            effect = (
                "Shares the per-action anti-nuke quota with manual actions for commands that consume one "
                "(`ban`/`softban` → `ban`, `kick` → `kick`). At the limit the command is refused without "
                "punishment."
            )
        EmbedFactory.add_field(embed, "What It Means", effect, inline=False)
        if not bundle.is_command_enabled(command_key):
            EmbedFactory.add_field(
                embed,
                "Heads-up",
                f"`{command_key}` is currently **disabled**. The grant is saved and works as soon as an "
                f"authorized user runs `access enable {command_key}`.",
                inline=False,
            )
        EmbedFactory.add_field(
            embed,
            "Note",
            "Grants only allow using the command. Discord role hierarchy and protected targets still apply.",
            inline=False,
        )
        return embed

    # --------------------------------------------------------------------- group
    @commands.hybrid_group(
        name="access",
        description="View and manage who can use each command (grants, enable/disable, resets).",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def access(self, ctx: commands.Context) -> None:
        """Root of the access group. Bare invocation shows the access overview."""
        bundle, _ = await self.check_access(ctx, "access")
        if ctx.invoked_subcommand is not None:
            return
        guild = ctx.guild
        assert guild is not None
        await self.respond(ctx, self._overview_embed(guild, bundle), ephemeral=True)

    @access.command(name="view", description="Show the access overview or the access details for one command.")
    @commands.guild_only()
    @app_commands.describe(command="Optional command to inspect in detail (for example ban, config, antinuke).")
    @app_commands.autocomplete(command=command_options)
    async def access_view(self, ctx: commands.Context, command: str | None = None) -> None:
        bundle, _ = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        if command is None:
            await self.respond(ctx, self._overview_embed(guild, bundle), ephemeral=True)
            return
        key = normalize_command_key(command)
        await self.respond(ctx, self._command_embed(guild, bundle, key), ephemeral=True)

    # -------------------------------------------------------------------- grants
    @access.command(name="grant", description="Grant a user access to one command (limited by default).")
    @commands.guild_only()
    @app_commands.describe(
        command="Command to grant (for example ban, clear, config, antinuke).",
        user="User who receives the grant.",
        unlimited="True to ignore the anti-nuke quota for this command; False (default) shares the quota.",
    )
    @app_commands.autocomplete(command=command_options)
    async def access_grant(
        self, ctx: commands.Context, command: str, user: discord.User, unlimited: bool = False
    ) -> None:
        bundle, actor = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        key = normalize_command_key(command)
        created = await self.bot.config.grant_add(guild.id, key, "user", user.id, unlimited, actor.id)
        bundle = await self.bot.config.get(guild.id)
        embed = self._saved_grant_embed(
            bundle, key, f"**{user}** (`{user.id}`)", unlimited, created, "User"
        )
        await self.respond(ctx, embed, ephemeral=True)

    @access.command(name="grantrole", description="Grant every member with a role access to one command.")
    @commands.guild_only()
    @app_commands.describe(
        command="Command to grant (for example ban, clear, config, antinuke).",
        role="Role whose members receive the grant.",
        unlimited="True to ignore the anti-nuke quota for this command; False (default) shares the quota.",
    )
    @app_commands.autocomplete(command=command_options)
    async def access_grantrole(
        self, ctx: commands.Context, command: str, role: discord.Role, unlimited: bool = False
    ) -> None:
        bundle, actor = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        key = normalize_command_key(command)
        created = await self.bot.config.grant_add(guild.id, key, "role", role.id, unlimited, actor.id)
        bundle = await self.bot.config.get(guild.id)
        embed = self._saved_grant_embed(
            bundle, key, f"**{role.name}** ({role.mention})", unlimited, created, "Role",
            public=role.is_default(),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @access.command(name="revoke", description="Revoke a user's grant for one command.")
    @commands.guild_only()
    @app_commands.describe(command="Command to revoke.", user="User whose grant should be removed.")
    @app_commands.autocomplete(command=command_options)
    async def access_revoke(self, ctx: commands.Context, command: str, user: discord.User) -> None:
        bundle, _ = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        key = normalize_command_key(command)
        removed = await self.bot.config.grant_remove(guild.id, key, "user", user.id)
        if not removed:
            raise NotFoundError(f"**{user}** does not have an explicit grant for `{key}`.")
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.base(
            "✅ Command Grant Revoked",
            f"**{user}** (`{user.id}`) no longer has an explicit grant for `{key}`.\n"
            "They keep access only if covered by default bypass or another grant (for example a role grant).",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    @access.command(name="revokerole", description="Revoke a role's grant for one command.")
    @commands.guild_only()
    @app_commands.describe(command="Command to revoke.", role="Role whose grant should be removed.")
    @app_commands.autocomplete(command=command_options)
    async def access_revokerole(self, ctx: commands.Context, command: str, role: discord.Role) -> None:
        bundle, _ = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        key = normalize_command_key(command)
        removed = await self.bot.config.grant_remove(guild.id, key, "role", role.id)
        if not removed:
            raise NotFoundError(f"**{role.name}** does not have an explicit grant for `{key}`.")
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.base(
            "✅ Role Grant Revoked",
            f"**{role.name}** (`{role.id}`) no longer has an explicit grant for `{key}`.\n"
            "Members keep access only if they have their own grant or are covered by default bypass.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)

    # -------------------------------------------------------------- enable/disable
    @access.command(name="enable", description="Enable a command that was disabled in this server.")
    @commands.guild_only()
    @app_commands.describe(command="Command to enable.")
    @app_commands.autocomplete(command=command_options)
    async def access_enable(self, ctx: commands.Context, command: str) -> None:
        await self._set_enabled(ctx, command, True)

    @access.command(name="disable", description="Disable a command for everyone except the server owner.")
    @commands.guild_only()
    @app_commands.describe(command="Command to disable.")
    @app_commands.autocomplete(command=command_options)
    async def access_disable(self, ctx: commands.Context, command: str) -> None:
        await self._set_enabled(ctx, command, False)

    async def _set_enabled(self, ctx: commands.Context, command: str, enabled: bool) -> None:
        bundle, _ = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        key = normalize_command_key(command)
        was_enabled = bundle.is_command_enabled(key)
        if was_enabled == enabled:
            embed = EmbedFactory.base(
                f"{'✅' if enabled else '🚫'} `{key}` Is Already {'Enabled' if enabled else 'Disabled'}",
                _mode_line(bundle) if enabled else
                "Only the server owner can use it while disabled.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        if enabled:
            await self.bot.config.reset_command_enabled(guild.id, key)
        else:
            await self.bot.config.set_command_enabled(guild.id, key, False)
        bundle = await self.bot.config.get(guild.id)
        grants = sum(1 for grant in bundle.grants if grant.command_key == key)
        embed = EmbedFactory.base(
            "✅ Command Enabled" if enabled else "🚫 Command Disabled",
            (
                f"`{key}` is enabled again. {_mode_line(bundle)}"
                if enabled
                else f"`{key}` is now disabled. Only the **server owner** can still use it; "
                "the disabled flag overrides bypass and grants."
            ),
            color=bundle.settings.theme_color,
        )
        EmbedFactory.add_field(
            embed,
            "Explicit Grants",
            (
                f"{grants} grant(s) were kept and apply again." if enabled
                else f"{grants} grant(s) are kept but inactive while the command is disabled."
            ),
        )
        EmbedFactory.add_field(
            embed,
            "Re-enable",
            f"`{bundle.settings.prefix}access enable {key}`",
        )
        await self.respond(ctx, embed, ephemeral=True)

    # --------------------------------------------------------------------- resets
    @access.command(name="reset", description="Remove every grant and enable/disable override for one command.")
    @commands.guild_only()
    @app_commands.describe(command="Command whose access settings should be reset.")
    @app_commands.autocomplete(command=command_options)
    async def access_reset(self, ctx: commands.Context, command: str) -> None:
        bundle, _ = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        key = normalize_command_key(command)
        removed_grants = sum(1 for grant in bundle.grants if grant.command_key == key)
        was_disabled = not bundle.is_command_enabled(key)
        await self.bot.config.reset_access(guild.id, key)
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.base(
            "♻️ Command Access Reset",
            f"`{key}` was restored to its default access: enabled, no explicit grants, usable only by the "
            "server owner and any active default-bypass members.",
            color=bundle.settings.theme_color,
        )
        EmbedFactory.add_field(embed, "Grants Removed", f"**{removed_grants}**")
        EmbedFactory.add_field(embed, "Was Disabled", "Yes — re-enabled" if was_disabled else "No")
        await self.respond(ctx, embed, ephemeral=True)

    @access.command(name="resetall", description="Remove every grant and enable/disable override in this server.")
    @commands.guild_only()
    @app_commands.describe(confirmation="Type `confirm` to reset access for every command.")
    async def access_resetall(self, ctx: commands.Context, confirmation: str = "") -> None:
        bundle, _ = await self.check_access(ctx, "access")
        guild = ctx.guild
        assert guild is not None
        disabled = [key for key in COMMAND_KEYS if not bundle.is_command_enabled(key)]
        if confirmation.strip().lower() != "confirm":
            embed = EmbedFactory.warning(
                "⚠️ Reset All Command Access?",
                f"This removes **{len(bundle.grants)}** explicit grant(s) and clears **{len(disabled)}** "
                "disabled-command override(s) in this server. Afterwards, commands are usable only by the "
                "the server owner and members covered by active default bypass.\n\n"
                f"Run `{bundle.settings.prefix}access resetall confirm` to proceed.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        grant_count = len(bundle.grants)
        disabled_count = len(disabled)
        await self.bot.config.reset_access(guild.id, None)
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.base(
            "♻️ All Command Access Reset",
            f"Removed **{grant_count}** grant(s) and cleared **{disabled_count}** disabled-command "
            f"override(s).\n{_mode_line(bundle)}",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(AccessCommands(bot))
