# Discord Security Bot

A self-hosted security and moderation bot for up to three Discord servers. Set `GUILD_ID` to run it on just one server.

**Ready to install?** Open the [setup and 24/7 hosting guide](HOSTING.md).

## Protection and moderation

| Feature | What it does |
| --- | --- |
| Anti-Nuke | Applies configurable limits to actions such as mass bans, role changes, channel deletions, and webhook creation. |
| Anti-Bot | Checks who added a new bot. Bots on the server's trusted list and bots added by authorized members are allowed. |
| Anti-Raid | Watches for sudden spikes in joins and can trigger a temporary lockdown. |
| AutoMod | Filters spam, mass mentions, and unwanted invites. Filters can be configured per server. |
| Moderation | Supports warnings, bans, kicks, timed mutes, jail, and channel lockdowns, with logs and case history. A dedicated jail channel is optional. |

### Adding another bot

Anti-Bot checks authorization in **your server**. If you already know which bot you want to add, use `/whitelist addbot` and enter its Discord user ID before inviting it. The server owner and other members covered by the server's bypass settings can also add bots. With the `bot_add` policy enabled, an unlisted bot added by a member without that authorization can be kicked, and the member can be sanctioned under that policy.

Use `/antinuke view` to check the policy or `/antinuke disable bot_add` if you want to turn off this check.

## Useful commands

| Command | What it shows or does |
| --- | --- |
| `/help` | Lists available commands. The default text prefix is `,`, so `,help` also works. |
| `/config view` | Shows server settings. |
| `/security` | Shows the current protection status. |
| `/warn`, `/jail`, `/ban`, `/kick` | Accept a mention or Discord user ID. The reason is optional. |
| `/invite` | Shows the install button. |
| `/botinfo` | Shows bot information and the current version. |

## Server data

Settings and moderation records are stored in `data/bot.db`. If the bot leaves a server, it keeps that server's data for seven days so it can restore the data if it rejoins. If the bot was offline when removed, the seven days start when it reconnects and detects the removal.

## License

You can use the bot privately or commercially, modify it, and share your own version. Keep the copyright notice and MIT license when distributing copies. The software comes without a warranty. See [LICENSE.md](LICENSE.md) for the full terms.
