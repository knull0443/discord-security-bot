"""Bot entrypoint."""

from __future__ import annotations

import asyncio
import logging
import sys

import discord

from vigil.bot import VigilBot
from vigil.config import load_settings
from vigil.logging_setup import configure_logging

log = logging.getLogger("vigil.main")


async def run() -> None:
    settings = load_settings()
    configure_logging(settings.log_level)
    if not settings.token or settings.token == "YOUR_DISCORD_BOT_TOKEN":
        log.critical("Set DISCORD_TOKEN in .env to the bot token from the Discord Developer Portal.")
        raise SystemExit(1)

    bot = VigilBot(settings)
    try:
        await bot.start(settings.token)
    except discord.LoginFailure:
        log.critical("Discord rejected the bot token. Check DISCORD_TOKEN in .env.")
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        pass
    finally:
        if not bot.is_closed():
            await bot.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except Exception:
        logging.getLogger("vigil.main").exception("Fatal error while running the bot")
        sys.exit(1)


if __name__ == "__main__":
    main()
