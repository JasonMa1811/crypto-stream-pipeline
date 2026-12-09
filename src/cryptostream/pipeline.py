"""The streaming loop: source -> windows -> spike detector -> sink."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator

from .config import Settings
from .detector import SpikeDetector
from .models import Alert, Bar, Trade
from .sinks import DuckDBSink, PubSubSink, Sink, StdoutSink
from .sources import binance, coinbase, replay
from .sources.base import SourceStats
from .windowing import TumblingWindowAggregator

log = logging.getLogger(__name__)


def make_source(s: Settings, stats: SourceStats) -> AsyncIterator[Trade]:
    if s.source == "binance":
        return binance.trades(s.symbols, stats)
    if s.source == "coinbase":
        return coinbase.trades(s.symbols, stats)
    if s.source == "replay":
        return replay.trades(s.replay_file, stats, speed=s.replay_speed)
    raise ValueError(f"unknown source {s.source!r}")


def make_sink(s: Settings) -> Sink:
    if s.sink == "pubsub":
        if not s.gcp_project:
            raise ValueError("GCP_PROJECT is required for the pubsub sink")
        return PubSubSink(s.gcp_project, s.bars_topic, s.alerts_topic)
    if s.sink == "duckdb":
        return DuckDBSink(s.duckdb_path)
    if s.sink == "stdout":
        return StdoutSink()
    raise ValueError(f"unknown sink {s.sink!r}")


class Pipeline:
    def __init__(self, settings: Settings, sink: Sink) -> None:
        self.s = settings
        self.sink = sink
        self.source_stats = SourceStats()
        self.windows = TumblingWindowAggregator(settings.window_ms, settings.allowed_lateness_ms)
        self.detector = SpikeDetector(
            settings.spike_threshold_pct, settings.spike_lookback_s, settings.spike_cooldown_s
        )
        self.alerts_out = 0
        self.last_bar_ms = 0

    def handle_bars(self, bars: list[Bar]) -> None:
        if not bars:
            return
        alerts: list[Alert] = [a for a in (self.detector.update(b) for b in bars) if a is not None]
        self.sink.write_bars(bars)
        if alerts:
            for a in alerts:
                log.warning("SPIKE %s %s %.2f%% in %ss", a.symbol, a.direction, a.pct_change, a.lookback_seconds)
            self.sink.write_alerts(alerts)
            self.alerts_out += len(alerts)
        self.last_bar_ms = bars[-1].window_start_ms

    def handle_trade(self, trade: Trade) -> None:
        self.handle_bars(self.windows.add(trade))

    def log_stats(self) -> None:
        w = self.windows.stats
        lag = (time.time() * 1000 - self.last_bar_ms) / 1000 if self.last_bar_ms else float("nan")
        log.info(
            "stats messages=%d trades=%d bars=%d alerts=%d late=%d dupes=%d parse_errors=%d "
            "reconnects=%d bar_lag_s=%.1f",
            self.source_stats.messages,
            w.trades_in,
            w.bars_out,
            self.alerts_out,
            w.late_trades,
            w.duplicate_trades,
            self.source_stats.parse_errors,
            self.source_stats.reconnects,
            lag,
        )

    async def run(self, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        live = self.s.source != "replay"
        ticker = asyncio.create_task(self._tick(stop)) if live else None
        try:
            while not stop.is_set():
                source = make_source(self.s, self.source_stats)
                finished = await self._consume(source, stop, live)
                if finished:
                    break
        finally:
            if ticker:
                ticker.cancel()
            self.handle_bars(self.windows.flush())
            self.log_stats()
            self.sink.close()

    async def _consume(self, source: AsyncIterator[Trade], stop: asyncio.Event, live: bool) -> bool:
        """Read trades until the source ends (True) or goes quiet and must be restarted (False)."""
        it = aiter(source)
        try:
            while not stop.is_set():
                try:
                    if live:
                        trade = await asyncio.wait_for(anext(it), timeout=self.s.stale_after_s)
                    else:
                        trade = await anext(it)
                except StopAsyncIteration:
                    return True
                except TimeoutError:
                    log.warning("no trades for %ss, restarting the source", self.s.stale_after_s)
                    return False
                self.handle_trade(trade)
            return True
        finally:
            with contextlib.suppress(Exception):
                await it.aclose()

    async def _tick(self, stop: asyncio.Event) -> None:
        """Close windows on wall-clock time too, so quiet markets still produce bars promptly."""
        last_stats = time.monotonic()
        while not stop.is_set():
            await asyncio.sleep(1)
            wall_watermark = int(time.time() * 1000) - self.s.allowed_lateness_ms - 1000
            self.handle_bars(self.windows.advance_watermark(wall_watermark))
            if time.monotonic() - last_stats >= self.s.stats_every_s:
                self.log_stats()
                last_stats = time.monotonic()
