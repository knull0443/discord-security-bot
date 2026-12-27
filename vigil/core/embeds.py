"""Consistent, theme-aware embed helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import discord

from vigil.core.emojis import emojify

from vigil.constants import (
    BRAND_COLOR,
    COLORS,
    MAX_DESCRIPTION,
    MAX_EMBED_TITLE,
    MAX_FIELD_VALUE,
)


def truncate(text: str | None, limit: int) -> str:
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def chunk_lines(lines: list[str], limit: int = 1000) -> list[str]:
    """Split lines into chunks whose joined text stays within an embed field limit.

    Lines longer than ``limit`` on their own are hard-split so no returned chunk
    can ever exceed the field limit.
    """
    chunks: list[str] = []
    current: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal current, size
        if current:
            chunks.append("\n".join(current))
        current = []
        size = 0

    for raw_line in lines:
        line = str(raw_line)
        while len(line) > limit:
            flush()
            chunks.append(line[:limit])
            line = line[limit:]
        addition = len(line) + (1 if current else 0)
        if current and size + addition > limit:
            flush()
        current.append(line)
        size += len(line) + (1 if len(current) > 1 else 0)
    flush()
    return chunks


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp_now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


class EmbedFactory:
    """Builds embeds with a consistent identity and configurable theme colour."""

    @staticmethod
    def base(
        title: str,
        description: str | None = None,
        *,
        color: int = BRAND_COLOR,
        timestamp: bool = False,
    ) -> discord.Embed:
        embed = discord.Embed(
            title=truncate(emojify(title), MAX_EMBED_TITLE),
            description=truncate(emojify(description), MAX_DESCRIPTION) if description else None,
            color=discord.Color(int(color)),
        )
        if timestamp:
            embed.timestamp = utc_now()
        return embed

    @staticmethod
    def success(title: str, description: str | None = None, *, color: int | None = None) -> discord.Embed:
        return EmbedFactory.base(title, description, color=color or COLORS["success"])

    @staticmethod
    def error(title: str, description: str | None = None, *, color: int | None = None) -> discord.Embed:
        return EmbedFactory.base(title, description, color=color or COLORS["danger"])

    @staticmethod
    def warning(title: str, description: str | None = None, *, color: int | None = None) -> discord.Embed:
        return EmbedFactory.base(title, description, color=color or COLORS["warning"])

    @staticmethod
    def info(title: str, description: str | None = None, *, color: int | None = None) -> discord.Embed:
        return EmbedFactory.base(title, description, color=color or COLORS["info"])

    @staticmethod
    def brand(title: str, description: str | None = None, *, theme: int = BRAND_COLOR) -> discord.Embed:
        return EmbedFactory.base(title, description, color=theme)

    @staticmethod
    def log(title: str, description: str | None = None, *, theme: int = BRAND_COLOR) -> discord.Embed:
        return EmbedFactory.base(title, description, color=theme, timestamp=True)

    @staticmethod
    def add_field(embed: discord.Embed, name: str, value: Any, *, inline: bool = True) -> discord.Embed:
        embed.add_field(
            name=truncate(emojify(name), 256),
            value=truncate(emojify(str(value)), MAX_FIELD_VALUE) or "—",
            inline=inline,
        )
        return embed
