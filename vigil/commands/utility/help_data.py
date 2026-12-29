"""Static catalogue that powers the ``help`` command.

Kept separate from the cog so the catalogue can be unit-tested without a live
Discord connection. Every entry maps to an access key in ``COMMAND_KEYS``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HelpCategory:
    id: str
    title: str


@dataclass(frozen=True, slots=True)
class CommandHelp:
    key: str
    usage: str
    summary: str
    category: str
    details: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()
    subcommands: tuple[tuple[str, str], ...] = ()
    aliases: tuple[str, ...] = ()


CATEGORIES: tuple[HelpCategory, ...] = (
    HelpCategory("moderation", "Moderation"),
    HelpCategory("information", "Information"),
    HelpCategory("configuration", "Configuration"),
)

COMMANDS: tuple[CommandHelp, ...] = (
    CommandHelp(
        "ban", "ban <user> [reason...]", "Ban a user and open a moderation case.", "moderation",
        details=("Accepts a mention or user ID, including users outside the server. The ban quota also applies to softbans.",),
        examples=("ban 123456789012345678",),
    ),
    CommandHelp("softban", "softban <user> [reason...]", "Ban and immediately unban a user to clear recent messages.", "moderation"),
    CommandHelp(
        "kick", "kick <member> [reason...]", "Remove a member and open a moderation case.", "moderation",
        details=("The kick quota and Discord role hierarchy apply.",),
        examples=("kick @Trouble",),
    ),
    CommandHelp(
        "unban", "unban <user> [reason...]", "Lift a user's ban.", "moderation",
        details=("Use the user's ID if they are outside the server.",),
        examples=("unban 123456789012345678 appeal accepted",),
    ),
    CommandHelp(
        "mute", "mute <member> [duration] [reason...]", "Prevent a member from posting, reacting or speaking.", "moderation",
        details=("Mutes survive rejoins. Use a duration such as `10m` or omit it for an indefinite mute.",),
        examples=("mute @Member 10m spamming",),
    ),
    CommandHelp("unmute", "unmute <member> [reason...]", "Remove a member's mute and timeout.", "moderation"),
    CommandHelp(
        "jail", "jail <member> [duration] [reason...]", "Isolate a member and save their roles for release.", "moderation",
        details=("Use a mention or user ID. Roles are restored on release or expiry.", "The jail channel is optional. Use `config jailchannel` to set one.",),
        examples=("jail 123456789012345678",),
    ),
    CommandHelp("unjail", "unjail <member> [reason...]", "Release a member and restore their saved roles.", "moderation"),
    CommandHelp(
        "warn", "warn <member> [reason...]", "Issue a warning and open a moderation case.", "moderation",
        details=("The bot tries to DM the member. Use `warnings` to find the ID of a warning.",),
        examples=("warn 123456789012345678",),
    ),
    CommandHelp("warnings", "warnings <user>", "Show the latest warnings for a user.", "moderation"),
    CommandHelp(
        "delwarn", "delwarn <warning_id> [reason...]", "Delete a warning by its ID.", "moderation",
        details=("Use `warnings` to find the warning ID.",),
        examples=("delwarn 12 forgiven",),
    ),
    CommandHelp(
        "clear", "clear <amount> [user]", "Delete recent messages, optionally from one user.", "moderation",
        details=("Scans up to the requested number of messages. Discord allows bulk deletion for messages less than 14 days old.",),
        examples=("clear 50",),
    ),
    CommandHelp(
        "slowmode", "slowmode [duration|off] [channel]", "View or change a text channel's slowmode (up to 6 hours).", "moderation",
        details=("Use `off` to disable slowmode. The maximum delay is six hours.",),
        examples=("slowmode 10s",),
    ),
    CommandHelp(
        "lock", "lock [channel] [duration] [reason...]", "Lock a channel and save its permissions for restoration.", "moderation",
        details=("Defaults to the current channel. An optional duration restores the original permissions automatically.",),
        examples=("lock #general 30m raid",),
    ),
    CommandHelp("unlock", "unlock [channel] [reason...]", "Restore a locked channel's permissions.", "moderation"),
    CommandHelp(
        "lockall", "lockall [duration] [reason...]", "Lock the server's channels.", "moderation",
        details=("Use a duration such as `15m` or run `unlockall` to lift the lockdown manually.",),
        examples=("lockall 15m raid in progress",),
    ),
    CommandHelp("unlockall", "unlockall [reason...]", "Restore the permissions saved during lockdown.", "moderation"),
    CommandHelp("cases", "cases [user] [page]", "Browse moderation cases, newest first (10 per page).", "moderation"),

    CommandHelp("help", "help [command]", "Show this help or detailed help for one command.", "information"),
    CommandHelp(
        "security", "security", "Show the security dashboard for this server.", "information",
        aliases=("dashboard",),
    ),
    CommandHelp(
        "userinfo", "userinfo [user]", "Show account, membership, warning, jail and moderation details for a user.", "information",
        aliases=("whois",),
    ),
    CommandHelp("serverinfo", "serverinfo", "Show server details, protections and channel/role counts.", "information"),
    CommandHelp("ping", "ping", "Show bot latency and database response time.", "information"),
    CommandHelp("botinfo", "botinfo", "Show the bot's version, protections and install button.", "information"),
    CommandHelp("invite", "invite", "Show the install button.", "information"),

    CommandHelp(
        "config", "config [subcommand]", "View or change the server configuration.", "configuration",
        details=("Use `config view` to check current settings. Jail can run without a dedicated channel.",),
        examples=("config jailchannel #jail",),
        subcommands=(
            ("view", "Show the full server configuration overview."),
            ("prefix [new_prefix]", "Show or change the command prefix (1–5 characters)."),
            ("color [hex]", "Show or change the embed theme colour, e.g. `#FFD700`."),
            ("jailrole [role]", "Select an existing jail role (reset clears it for auto-create/adopt)."),
            ("muterole [role]", "Select an existing mute role (reset clears it for auto-create/adopt)."),
            ("jailchannel [channel]", "Select an optional jail channel. Clear it with `config jailchannel true` or the slash reset option."),
            ("dmowner [on|off]", "Toggle owner DMs for moderation and security actions (mandatory alerts stay on)."),
            ("bypass [above-bot|administrators|whitelist|all] [on|off]", "Toggle default bypass groups. Turning all off enables strict mode."),
            ("logs view", "Show the configured log channels."),
            ("logs security <channel>", "Set the security log channel (anti-nuke, AutoMod, raids, jail)."),
            ("logs moderation <channel>", "Set the moderation log channel (falls back to the security channel)."),
            ("logs clear <security|moderation|all>", "Clear one or both log channels."),
            ("reset confirm", "Reset settings, policies, whitelist and access grants to defaults."),
        ),
    ),
    CommandHelp(
        "antinuke", "antinuke [subcommand]", "Configure independent per-action anti-nuke limits and punishments.", "configuration",
        details=("Each action has its own limit, window and response. Commands with limited grants share the manual-action quota.",),
        examples=("antinuke set channel_delete 3 10m ban",),
        subcommands=(
            ("view", "Show every anti-nuke policy with its status, limit, window and punishment."),
            ("set <action> <threshold> <window> <punishment> [duration]", "Set one action policy (threshold 1–1000, window 10s–24h)."),
            ("enable <action|all>", "Enable one policy or all of them."),
            ("disable <action|all>", "Disable one policy or all of them."),
            ("reset [action]", "Reset one policy (or all anti-nuke policies) to the defaults."),
        ),
    ),
    CommandHelp(
        "antiraid", "antiraid [subcommand]", "Configure join-rate raid detection, raid mode, age gates and auto lockdown.", "configuration",
        details=("View the join threshold, screening settings and active raid state.",),
        examples=("antiraid trigger 10 10s",),
        subcommands=(
            ("view", "Show anti-raid settings, raid-mode status and currently locked channels."),
            ("enable / disable", "Turn anti-raid protection on or off."),
            ("trigger <joins> <window>", "Set the join count (3–250) and rolling window (3–300s) that trigger raid mode."),
            ("lockdown <on|off> [duration]", "Enable/disable automatic lockdown and optionally set its duration (1m–24h)."),
            ("minage <days>", "Kick accounts younger than this on every join (0–365, 0 turns it off)."),
            ("raidage <days>", "Account age below which accounts are kicked while raid mode is active (0–365)."),
            ("kick <on|off>", "Enable or disable suspicious-account kicks during raid mode."),
            ("reset", "Reset every anti-raid setting to defaults."),
        ),
    ),
    CommandHelp(
        "automod", "automod [subcommand]", "Configure AutoMod content filters, trusted domains and ignored channels.", "configuration",
        details=("Filters: invites, links, everyone, mentions, spam and caps. Manage exceptions with the trusted domains and ignored channels settings.",),
        examples=("automod set caps 2 2m mute 5m",),
        subcommands=(
            ("view", "Show every filter with its status, trigger, limit, window and punishment."),
            ("set <filter> <threshold> <window> <punishment> [duration]", "Set one filter policy (window 10s–24h)."),
            ("enable <filter|all> / disable <filter|all>", "Enable or disable one filter or all of them."),
            ("reset [filter]", "Reset one filter (or all filters) to defaults."),
            ("domain add <domain>", "Trust a domain (subdomains included) for the External Links filter."),
            ("domain remove <domain>", "Remove a trusted domain."),
            ("domain list", "List trusted domains."),
            ("ignore add <channel>", "Stop AutoMod from monitoring a channel."),
            ("ignore remove <channel_id|mention>", "Resume monitoring an ignored channel."),
            ("ignore list", "List ignored channels."),
        ),
    ),
    CommandHelp(
        "whitelist", "whitelist [subcommand]", "Manage whitelisted users, roles and trusted bots.", "configuration",
        details=("Use `addbot` with a bot ID to approve it before installation.",),
        examples=("whitelist add @TrustedMod",),
        subcommands=(
            ("list", "List whitelisted users, roles and trusted bots."),
            ("add <user>", "Whitelist a user (mention, ID or picker)."),
            ("addrole <role>", "Whitelist every member with a role."),
            ("addbot <bot_id>", "Trust a bot by ID or mention (can be done before inviting it)."),
            ("remove <user>", "Remove a user from the whitelist."),
            ("removerole <role>", "Remove a role from the whitelist."),
            ("removebot <bot_id>", "Remove a bot from the trusted list."),
            ("clear confirm", "Remove every whitelist entry for this server."),
        ),
    ),
    CommandHelp(
        "access", "access [subcommand]", "Control who can use each command: grants, enable/disable and resets.", "configuration",
        details=("Grant individual commands to users or roles. The server owner always has access.",),
        examples=("access grant ban @Moderator",),
        subcommands=(
            ("view [command]", "Show the access overview or details for one command."),
            ("grant <command> <user> [unlimited]", "Grant a user access to one command (limited unless `unlimited` is true)."),
            ("grantrole <command> <role> [unlimited]", "Grant a role access to one command."),
            ("revoke <command> <user>", "Revoke a user's grant."),
            ("revokerole <command> <role>", "Revoke a role's grant."),
            ("enable <command> / disable <command>", "Enable a command or disable it for everyone except the server owner."),
            ("reset <command>", "Remove all grants and the disable override for one command."),
            ("resetall confirm", "Remove every grant and disable override in this server."),
        ),
    ),
)

BY_KEY: dict[str, CommandHelp] = {entry.key: entry for entry in COMMANDS}

ALIASES: dict[str, str] = {}
for _entry in COMMANDS:
    for _alias in _entry.aliases:
        ALIASES[_alias] = _entry.key


def resolve_command_help(name: str) -> CommandHelp | None:
    """Resolve a command name or alias (with or without prefix) to its help entry."""
    clean = (name or "").strip().lower().lstrip("/,!.").strip()
    if not clean:
        return None
    if clean in BY_KEY:
        return BY_KEY[clean]
    if clean in ALIASES:
        return BY_KEY[ALIASES[clean]]
    return None
