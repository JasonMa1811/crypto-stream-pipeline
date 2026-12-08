"""Shared reconnect loop for WebSocket sources."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Callable

import websockets

from ..models import Trade

log = logging.getLogger(__name__)


class SourceStats:
    def __init__(self) -> None:
        self.messages = 0
        self.parse_errors = 0
        self.reconnects = 0


async def stream_with_reconnect(
    url: str,
    parse: Callable[[str], Trade | None],
    stats: SourceStats,
    subscribe_message: str | None = None,
    max_backoff_s: float = 60.0,
) -> AsyncIterator[Trade]:
    """Yield trades forever, reconnecting with exponential backoff and jitter."""
    attempt = 0
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=2**22) as ws:
                log.info("connected to %s", url.split("?")[0])
                if subscribe_message:
                    await ws.send(subscribe_message)
                attempt = 0
                async for raw in ws:
                    stats.messages += 1
                    try:
                        trade = parse(raw)
                    except (KeyError, ValueError, TypeError) as exc:
                        stats.parse_errors += 1
                        log.warning("could not parse message: %s (%s)", raw[:200], exc)
                        continue
                    if trade is not None:
                        yield trade
        except (TimeoutError, OSError, websockets.WebSocketException) as exc:
            log.warning("connection lost: %r", exc)
        # Exchanges also close connections on purpose (Binance after 24 hours).
        stats.reconnects += 1
        attempt += 1
        delay = min(max_backoff_s, 2 ** min(attempt, 6)) * (0.5 + random.random() / 2)
        log.info("reconnecting in %.1fs", delay)
        await asyncio.sleep(delay)
