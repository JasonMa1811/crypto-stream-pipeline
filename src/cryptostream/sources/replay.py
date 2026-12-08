"""Replay a recorded file of raw Binance messages, for demos and tests.

`speed=0` replays as fast as possible; `speed=1` keeps the real gaps between
trades; `speed=10` plays ten times faster.
"""

from __future__ import annotations

import asyncio
import gzip
from collections.abc import AsyncIterator
from pathlib import Path

from ..models import Trade
from . import binance
from .base import SourceStats


async def trades(path: str | Path, stats: SourceStats, speed: float = 0.0) -> AsyncIterator[Trade]:
    opener = gzip.open if str(path).endswith(".gz") else open
    prev_ms: int | None = None
    with opener(path, "rt") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            stats.messages += 1
            try:
                trade = binance.parse_message(line)
            except (KeyError, ValueError, TypeError):
                stats.parse_errors += 1
                continue
            if trade is None:
                continue
            if speed > 0 and prev_ms is not None and trade.event_time_ms > prev_ms:
                await asyncio.sleep((trade.event_time_ms - prev_ms) / 1000 / speed)
            prev_ms = trade.event_time_ms
            yield trade
