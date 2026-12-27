"""Per-guild whitelist: trusted users, roles and bots that are exempt from automation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from vigil.commands.base import VigilCog, parse_snowflake
from vigil.core.embeds import EmbedFactory, chunk_lines
from vigil.core.errors import NotFoundError, ValidationError
from vigil.services.config_service import GuildBundle

if TYPE_CHECKING:
    from vigil.bot import VigilBot

TYPE_LABELS: dict[str, str] = {"user": "Users", "role": "Roles", "bot": "Trusted Bots"}
TYPE_EMPTY: dict[str, str] = {
    "user": "No whitelisted users.",
    "role": "No whitelisted roles.",
    "bot": "No trusted bots.",
}
MAX_FIELDS_PER_TYPE = 8


class WhitelistCommands(VigilCog):
    """Manage the server whitelist stored in SQLite."""

    def __init__(self, bot: "VigilBot") -> None:
        super().__init__(bot)

    # ------------------------------------------------------------------ helpers
    def _line(self, guild: discord.Guild, target_type: str, target_id: int) -> str:
        if target_type == "role":
            role = guild.get_role(target_id)
            if role is not None:
                return f"• {role.mention} — `{target_id}`"
            return f"• `{target_id}` — deleted role"
        member = guild.get_member(target_id)
        if member is not None:
            return f"• {member.mention} — `{target_id}`"
        return f"• <@{target_id}> — `{target_id}` (not in this server)"

    def _bypass_status(self, bundle: GuildBundle) -> str:
        if bundle.settings.bypass_whitelist:
            return (
                "✅ **Whitelist bypass is active.** Whitelisted users and members with a whitelisted role "
                "are exempt from anti-nuke, anti-bot, AutoMod and raid screening, and can use every command "
                "(unless it is disabled)."
            )
        return (
            "🚫 **Whitelist bypass is off** (strict mode via `config bypass whitelist`). Entries stay saved, "
            "but whitelisted users and roles do not bypass automation or command restrictions while it is off. "
            "Trusted bots are still recognised as trusted."
        )

    def _overview_embed(
        self, guild: discord.Guild, bundle: GuildBundle, *, title: str = "📋 Server Whitelist",
        note: str | None = None,
    ) -> discord.Embed:
        prefix = bundle.settings.prefix
        description = (
            (f"{note}\n\n" if note else "")
            + self._bypass_status(bundle)
            + f"\nManage it with `{prefix}whitelist add|addrole|addbot|remove|removerole|removebot|clear`."
        )
        embed = EmbedFactory.base(title, description, color=bundle.settings.theme_color)
        # Entries come from the cached bundle (no extra database read); only the
        # IDs are needed to render mentions and names from the guild cache.
        for target_type in ("user", "role", "bot"):
            label = TYPE_LABELS[target_type]
            ids = sorted(bundle.whitelist.get(target_type, set()))
            if not ids:
                EmbedFactory.add_field(embed, f"{label} (0)", TYPE_EMPTY[target_type], inline=False)
                continue
            lines = [self._line(guild, target_type, target_id) for target_id in ids]
            chunks = chunk_lines(lines, 1000)
            shown_lines = 0
            for index, chunk in enumerate(chunks[:MAX_FIELDS_PER_TYPE]):
                shown_lines += chunk.count("\n") + 1
                name = f"{label} ({len(ids)})" if len(chunks) == 1 else f"{label} ({index + 1}/{len(chunks)})"
                EmbedFactory.add_field(embed, name, chunk, inline=False)
            if len(chunks) > MAX_FIELDS_PER_TYPE:
                omitted = len(lines) - shown_lines
                EmbedFactory.add_field(
                    embed,
                    f"{label} — truncated",
                    f"…and **{omitted}** more entr{'y' if omitted == 1 else 'ies'} not shown here.",
                    inline=False,
                )
        return embed

    def _confirmation_embed(
        self, bundle: GuildBundle, title: str, description: str, *, note: str | None = None
    ) -> discord.Embed:
        embed = EmbedFactory.base(title, description, color=bundle.settings.theme_color)
        if note:
            EmbedFactory.add_field(embed, "Heads-up", note, inline=False)
        counts = bundle.whitelist
        EmbedFactory.add_field(
            embed,
            "Whitelist Now",
            f"Users: **{len(counts.get('user', set()))}** · Roles: **{len(counts.get('role', set()))}** · "
            f"Trusted bots: **{len(counts.get('bot', set()))}**",
            inline=False,
        )
        return embed

    def _strict_note_for_member(self, bundle: GuildBundle) -> str | None:
        if bundle.settings.bypass_whitelist:
            return None
        return (
            "Whitelist bypass is currently **off** (`config bypass whitelist on` to enable it). "
            "The entry is saved but will not exempt this target from automation until bypass is on."
        )

    # --------------------------------------------------------------------- group
    @commands.hybrid_group(
        name="whitelist",
        description="Manage trusted users, roles and bots that bypass bot automation.",
        invoke_without_command=True,
        with_app_command=True,
    )
    @commands.guild_only()
    async def whitelist(self, ctx: commands.Context) -> None:
        """Root of the whitelist group. Bare invocation shows all entries."""
        bundle, _ = await self.check_access(ctx, "whitelist")
        if ctx.invoked_subcommand is not None:
            return
        guild = ctx.guild
        assert guild is not None
        await self.respond(ctx, self._overview_embed(guild, bundle), ephemeral=True)

    @whitelist.command(name="list", description="List whitelisted users, roles and trusted bots.")
    @commands.guild_only()
    async def whitelist_list(self, ctx: commands.Context) -> None:
        bundle, _ = await self.check_access(ctx, "whitelist")
        guild = ctx.guild
        assert guild is not None
        await self.respond(ctx, self._overview_embed(guild, bundle), ephemeral=True)

    # ----------------------------------------------------------------------- add
    @whitelist.command(name="add", description="Whitelist a user so they bypass automation and command restrictions.")
    @commands.guild_only()
    @app_commands.describe(user="User to whitelist (mention, ID or picker).")
    async def whitelist_add(self, ctx: commands.Context, user: discord.User) -> None:
        bundle, actor = await self.check_access(ctx, "whitelist")
        guild = ctx.guild
        assert guild is not None
        if bundle.whitelisted("user", user.id):
            raise ValidationError(f"**{user}** is already whitelisted.")
        await self.bot.config.whitelist_add(guild.id, "user", user.id, actor.id)
        bundle = await self.bot.config.get(guild.id)
        embed = self._confirmation_embed(
            bundle,
            "✅ User Whitelisted",
            f"**{user}** (`{user.id}`) was added to the server whitelist.",
            note=self._strict_note_for_member(bundle),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @whitelist.command(name="addrole", description="Whitelist a role so its members bypass automation and command restrictions.")
    @commands.guild_only()
    @app_commands.describe(role="Role whose members should be whitelisted.")
    async def whitelist_addrole(self, ctx: commands.Context, role: discord.Role) -> None:
        bundle, actor = await self.check_access(ctx, "whitelist")
        guild = ctx.guild
        assert guild is not None
        if role.is_default():
            raise ValidationError(
                "The @everyone role cannot be whitelisted — it would apply to every member and disable "
                "protection server-wide. Whitelist specific roles or users instead."
            )
        if bundle.whitelisted("role", role.id):
            raise ValidationError(f"**{role.name}** is already whitelisted.")
        await self.bot.config.whitelist_add(guild.id, "role", role.id, actor.id)
        bundle = await self.bot.config.get(guild.id)
        embed = self._confirmation_embed(
            bundle,
            "✅ Role Whitelisted",
            f"**{role.name}** ({role.mention}) was added to the server whitelist. "
            f"Every member with this role now counts as whitelisted.",
            note=self._strict_note_for_member(bundle),
        )
        await self.respond(ctx, embed, ephemeral=True)

    @whitelist.command(name="addbot", description="Trust a bot so adding it does not trigger anti-bot protection.")
    @commands.guild_only()
    @app_commands.describe(bot_id="Bot user ID or mention. You can add the ID before inviting the bot.")
    async def whitelist_addbot(self, ctx: commands.Context, bot_id: str) -> None:
        bundle, actor = await self.check_access(ctx, "whitelist")
        guild = ctx.guild
        assert guild is not None
        target_id = parse_snowflake(bot_id, label="bot ID or mention")
        if bundle.whitelisted("bot", target_id):
            raise ValidationError(f"`{target_id}` is already a trusted bot.")
        member = guild.get_member(target_id)
        if member is not None and not member.bot:
            raise ValidationError(
                f"`{target_id}` belongs to a member that is not a bot. Use `whitelist add` for users."
            )
        await self.bot.config.whitelist_add(guild.id, "bot", target_id, actor.id)
        bundle = await self.bot.config.get(guild.id)
        shown = f"**{member}** (`{target_id}`)" if member is not None else f"`{target_id}`"
        embed = self._confirmation_embed(
            bundle,
            "✅ Bot Trusted",
            f"{shown} was added to the trusted bots list. When this bot is added to the server it is not "
            "treated as an unauthorized bot and it is exempt from automated actions.",
            note=(
                "Trusted bots are only recognised in this server."
            ),
        )
        await self.respond(ctx, embed, ephemeral=True)

    # -------------------------------------------------------------------- remove
    @whitelist.command(name="remove", description="Remove a user from the whitelist.")
    @commands.guild_only()
    @app_commands.describe(user="Whitelisted user to remove.")
    async def whitelist_remove(self, ctx: commands.Context, user: discord.User) -> None:
        bundle, _ = await self.check_access(ctx, "whitelist")
        if not bundle.whitelisted("user", user.id):
            raise NotFoundError(f"**{user}** is not on the whitelist.")
        await self.bot.config.whitelist_remove(ctx.guild.id, "user", user.id)
        bundle = await self.bot.config.get(ctx.guild.id)
        embed = self._confirmation_embed(
            bundle, "✅ User Removed from Whitelist", f"**{user}** (`{user.id}`) no longer bypasses automated protection."
        )
        await self.respond(ctx, embed, ephemeral=True)

    @whitelist.command(name="removerole", description="Remove a role from the whitelist.")
    @commands.guild_only()
    @app_commands.describe(role="Whitelisted role to remove.")
    async def whitelist_removerole(self, ctx: commands.Context, role: discord.Role) -> None:
        bundle, _ = await self.check_access(ctx, "whitelist")
        if not bundle.whitelisted("role", role.id):
            raise NotFoundError(f"**{role.name}** is not on the whitelist.")
        await self.bot.config.whitelist_remove(ctx.guild.id, "role", role.id)
        bundle = await self.bot.config.get(ctx.guild.id)
        embed = self._confirmation_embed(
            bundle,
            "✅ Role Removed from Whitelist",
            f"**{role.name}** (`{role.id}`) no longer bypasses automated protection. "
            "Members with this role keep any other grants or whitelist entries they have.",
        )
        await self.respond(ctx, embed, ephemeral=True)

    @whitelist.command(name="removebot", description="Remove a bot from the trusted bots list.")
    @commands.guild_only()
    @app_commands.describe(bot_id="Bot ID or mention to remove from the trusted bots list.")
    async def whitelist_removebot(self, ctx: commands.Context, bot_id: str) -> None:
        bundle, _ = await self.check_access(ctx, "whitelist")
        target_id = parse_snowflake(bot_id, label="bot ID or mention")
        if not bundle.whitelisted("bot", target_id):
            raise NotFoundError(f"`{target_id}` is not on the trusted bots list.")
        await self.bot.config.whitelist_remove(ctx.guild.id, "bot", target_id)
        bundle = await self.bot.config.get(ctx.guild.id)
        embed = self._confirmation_embed(
            bundle,
            "✅ Bot Removed from Trusted List",
            f"`{target_id}` is no longer trusted. If it is removed and re-added later without a trusted "
            "adder, the `bot_add` anti-nuke policy applies again.",
        )
        await self.respond(ctx, embed, ephemeral=True)

    # --------------------------------------------------------------------- clear
    @whitelist.command(name="clear", description="Remove every user, role and trusted bot from the whitelist.")
    @commands.guild_only()
    @app_commands.describe(confirmation="Type `confirm` to clear the entire whitelist.")
    async def whitelist_clear(self, ctx: commands.Context, confirmation: str = "") -> None:
        bundle, _ = await self.check_access(ctx, "whitelist")
        guild = ctx.guild
        assert guild is not None
        total = sum(len(bundle.whitelist.get(kind, set())) for kind in ("user", "role", "bot"))
        if confirmation.strip().lower() != "confirm":
            embed = EmbedFactory.warning(
                "⚠️ Clear Server Whitelist?",
                f"This removes **{len(bundle.whitelist.get('user', set()))}** user(s), "
                f"**{len(bundle.whitelist.get('role', set()))}** role(s) and "
                f"**{len(bundle.whitelist.get('bot', set()))}** trusted bot(s) from this server's whitelist. "
                "Nobody will be whitelisted afterwards until you add them again.\n\n"
                f"Run `{bundle.settings.prefix}whitelist clear confirm` to proceed.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        if total == 0:
            embed = EmbedFactory.base(
                "📋 Whitelist Already Empty", "There were no whitelist entries to remove.",
                color=bundle.settings.theme_color,
            )
            await self.respond(ctx, embed, ephemeral=True)
            return
        removed = await self.bot.config.whitelist_clear(guild.id)
        bundle = await self.bot.config.get(guild.id)
        embed = EmbedFactory.base(
            "🧹 Whitelist Cleared",
            f"Removed **{removed}** whitelist entr{'y' if removed == 1 else 'ies'} from **{guild.name}**.",
            color=bundle.settings.theme_color,
        )
        await self.respond(ctx, embed, ephemeral=True)


async def setup(bot: "VigilBot") -> None:
    await bot.add_cog(WhitelistCommands(bot))
