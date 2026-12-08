"""Plain data records that flow through the pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class Trade:
    """One trade from an exchange, normalised across sources."""

    source: str
    symbol: str  # e.g. "BTCUSDT"
    trade_id: int
    price: float
    quantity: float
    event_time_ms: int  # when the trade happened, from the exchange
    is_buyer_maker: bool  # True means the seller was the aggressor


@dataclass(slots=True)
class Bar:
    """OHLCV summary of all trades for one symbol in one window."""

    source: str
    symbol: str
    window_start_ms: int
    window_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float  # in base asset, e.g. BTC
    quote_volume: float  # in quote asset, e.g. USDT
    buy_volume: float  # volume where the buyer was the aggressor
    trade_count: int
    first_trade_id: int
    last_trade_id: int

    def to_record(self, ingested_at_ms: int) -> dict:
        """Row shape for the BigQuery `bars_1s` table (timestamps in microseconds)."""
        d = asdict(self)
        d["window_start"] = d.pop("window_start_ms") * 1000
        d["ingested_at"] = ingested_at_ms * 1000
        d.pop("window_ms")
        # Sums of floats pick up long tails (0.30000000000000004); rounding keeps messages small.
        for k in ("volume", "buy_volume"):
            d[k] = round(d[k], 8)
        d["quote_volume"] = round(d["quote_volume"], 4)
        return d


@dataclass(frozen=True, slots=True)
class Alert:
    """A sudden price move detected on the live stream."""

    alert_id: str
    source: str
    symbol: str
    window_start_ms: int  # bar that triggered the alert
    lookback_seconds: int
    ref_price: float  # price `lookback_seconds` earlier
    price: float
    pct_change: float
    direction: str  # "up" or "down"

    def to_record(self, ingested_at_ms: int) -> dict:
        d = asdict(self)
        d["window_start"] = d.pop("window_start_ms") * 1000
        d["detected_at"] = ingested_at_ms * 1000
        return d
