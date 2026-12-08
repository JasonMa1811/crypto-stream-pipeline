"""Binance public market data (no API key): aggregated trades over WebSocket.

Docs: https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from ..models import Trade
from .base import SourceStats, stream_with_reconnect

BASE_URL = "wss://data-stream.binance.vision/stream?streams="


def stream_url(symbols: list[str]) -> str:
    return BASE_URL + "/".join(f"{s.lower()}@aggTrade" for s in symbols)


def parse_message(raw: str) -> Trade | None:
    """Parse one combined-stream message: {"stream": "...", "data": {aggTrade}}."""
    msg = json.loads(raw)
    data = msg.get("data", msg)
    if data.get("e") != "aggTrade":
        return None
    return Trade(
        source="binance",
        symbol=data["s"],
        trade_id=int(data["a"]),
        price=float(data["p"]),
        quantity=float(data["q"]),
        event_time_ms=int(data["T"]),
        is_buyer_maker=bool(data["m"]),
    )


def trades(symbols: list[str], stats: SourceStats) -> AsyncIterator[Trade]:
    return stream_with_reconnect(stream_url(symbols), parse_message, stats)
