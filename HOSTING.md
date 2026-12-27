# Setup and hosting

[Back to the bot overview](README.md)

## First-time setup

1. Install Python 3.11 or newer.
2. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications). On its **Bot** page, enable **Server Members Intent** and **Message Content Intent**.
3. Use **Guild Install** with the `bot` and `applications.commands` scopes and the **Administrator** permission. In Discord, move the bot's role above the roles it needs to moderate.
4. Open `.env`, using `.env.example` as a reference. Save your bot token as `DISCORD_TOKEN`.

### Configuration

| Setting | What to enter |
| --- | --- |
| `DISCORD_TOKEN` | The token from your application's **Bot** page. Replace `YOUR_DISCORD_BOT_TOKEN` with your real token. |
| `BOT_NAME` | An optional display name for bot messages, such as `"My Security Bot"`. When blank, the bot uses its Discord account name. |
| `GUILD_ID` | Leave blank for up to three servers. Enter your server's ID to restrict commands, protections, and scheduled moderation to that one server. |

To copy a server ID, enable **Developer Mode** in Discord, then right-click the server and select **Copy Server ID**. When `GUILD_ID` is blank, the bot gives priority to the servers where it has been installed the longest.

Keep your real token in `.env`. Git tracks the example and ignores the local file and the `data/` folder.

### Run on Windows

Double-click [run.bat](run.bat). If `.env` is missing, the launcher creates it and tells you what to edit. Run the file again after saving your token. It creates a local Python environment, checks dependencies, and starts the bot. Press **Ctrl+C** to stop.

### Run on Linux

Run these commands from the project folder. If `.env` is missing, first run `cp .env.example .env` and edit the new file.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -X utf8 main.py
```

## Run 24/7

Run one instance on a computer or VPS that stays on and has internet access. To take a manual backup, stop the bot and copy the `data/` folder.

### Linux with systemd

Complete the Linux setup above first. Create `/etc/systemd/system/discord-security.service` and replace `botuser` and both paths with your own.

```ini
[Unit]
Description=Discord Security Bot
Wants=network-online.target
After=network-online.target

[Service]
User=botuser
WorkingDirectory=/home/botuser/discord-security-bot
ExecStart=/home/botuser/discord-security-bot/.venv/bin/python -X utf8 main.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now discord-security
sudo journalctl -u discord-security -f
```

### Windows with Task Scheduler

Use `run.bat` once to install dependencies and confirm that the bot starts. Close that instance. Open **Task Scheduler**, choose **Create Task**, and set the following options.

| Tab | Setting |
| --- | --- |
| General | Select **Run whether user is logged on or not**. |
| Triggers | Add a trigger for **At startup**. |
| Actions | Set **Program/script** to the full path to `.venv\Scripts\python.exe`, **Add arguments** to `-X utf8 main.py`, and **Start in** to the project folder. |
| Settings | Enable restart on failure, turn off the time limit, and select **Do not start a new instance**. |

Run the task once from Task Scheduler to check that it starts.
