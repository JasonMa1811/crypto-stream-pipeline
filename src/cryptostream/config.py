"""Settings, read from environment variables (or CLI flags in __main__)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_SYMBOLS = "BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT"


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    source: str = field(default_factory=lambda: _env("SOURCE", "binance"))
    symbols: list[str] = field(
        default_factory=lambda: [s.strip().upper() for s in _env("SYMBOLS", DEFAULT_SYMBOLS).split(",") if s.strip()]
    )
    sink: str = field(default_factory=lambda: _env("SINK", "stdout"))
    gcp_project: str = field(default_factory=lambda: _env("GCP_PROJECT", ""))
    bars_topic: str = field(default_factory=lambda: _env("BARS_TOPIC", "crypto-bars-1s"))
    alerts_topic: str = field(default_factory=lambda: _env("ALERTS_TOPIC", "crypto-alerts"))
    duckdb_path: str = field(default_factory=lambda: _env("DUCKDB_PATH", "demo/warehouse.duckdb"))
    replay_file: str = field(default_factory=lambda: _env("REPLAY_FILE", "data/sample/binance_aggtrades.jsonl.gz"))
    replay_speed: float = field(default_factory=lambda: float(_env("REPLAY_SPEED", "0")))
    window_ms: int = field(default_factory=lambda: int(_env("WINDOW_MS", "1000")))
    allowed_lateness_ms: int = field(default_factory=lambda: int(_env("ALLOWED_LATENESS_MS", "2000")))
    spike_threshold_pct: float = field(default_factory=lambda: float(_env("SPIKE_THRESHOLD_PCT", "0.5")))
    spike_lookback_s: int = field(default_factory=lambda: int(_env("SPIKE_LOOKBACK_S", "60")))
    spike_cooldown_s: int = field(default_factory=lambda: int(_env("SPIKE_COOLDOWN_S", "300")))
    stale_after_s: int = field(default_factory=lambda: int(_env("STALE_AFTER_S", "60")))
    stats_every_s: int = field(default_factory=lambda: int(_env("STATS_EVERY_S", "60")))
