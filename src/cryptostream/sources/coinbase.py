"""Coinbase Exchange public feed (no API key): the `matches` channel.

Fallback source if Binance is unreachable from where the reader runs.
Symbols are mapped so the rest of the pipeline sees "BTCUSD"-style names.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime

from ..models import Trade
from .base import SourceStats, stream_with_reconnect

URL = "wss://ws-feed.exchange.coinbase.com"


def product_id(symbol: str) -> str:
    """BTCUSDT or BTCUSD -> BTC-USD."""
    s = symbol.upper()
    for quote in ("USDT", "USD"):
        if s.endswith(quote):
            return f"{s[: -len(quote)]}-USD"
    raise ValueError(f"unsupported symbol {symbol}")


def parse_message(raw: str) -> Trade | None:
    msg = json.loads(raw)
    if msg.get("type") not in ("match", "last_match"):
        return None
    ts = datetime.fromisoformat(msg["time"].replace("Z", "+00:00"))
    return Trade(
        source="coinbase",
        symbol=msg["product_id"].replace("-", ""),
        trade_id=int(msg["trade_id"]),
        price=float(msg["price"]),
        quantity=float(msg["size"]),
        event_time_ms=int(ts.timestamp() * 1000),
        # Coinbase "side" is the maker's side: "sell" maker means a buyer took it.
        is_buyer_maker=msg["side"] == "buy",
    )


def trades(symbols: list[str], stats: SourceStats) -> AsyncIterator[Trade]:
    sub = json.dumps({"type": "subscribe", "product_ids": [product_id(s) for s in symbols], "channels": ["matches"]})
    return stream_with_reconnect(URL, parse_message, stats, subscribe_message=sub)
