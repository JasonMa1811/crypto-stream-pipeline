"""Where bars and alerts go: Pub/Sub in production, DuckDB or stdout locally."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Protocol

from .models import Alert, Bar

log = logging.getLogger(__name__)


def now_ms() -> int:
    return int(time.time() * 1000)


class Sink(Protocol):
    def write_bars(self, bars: list[Bar]) -> None: ...
    def write_alerts(self, alerts: list[Alert]) -> None: ...
    def close(self) -> None: ...


class StdoutSink:
    def write_bars(self, bars: list[Bar]) -> None:
        ts = now_ms()
        for b in bars:
            print(json.dumps(b.to_record(ts)))

    def write_alerts(self, alerts: list[Alert]) -> None:
        ts = now_ms()
        for a in alerts:
            print(json.dumps({"ALERT": a.to_record(ts)}))

    def close(self) -> None:
        pass


class PubSubSink:
    """Publishes JSON messages; a BigQuery subscription writes them to tables.

    The JSON keys match the BigQuery table columns, so no extra code is needed
    between Pub/Sub and BigQuery.
    """

    def __init__(self, project: str, bars_topic: str, alerts_topic: str) -> None:
        from google.cloud import pubsub_v1

        # Batch for up to 1 second: few requests, still close to real time.
        settings = pubsub_v1.types.BatchSettings(max_messages=500, max_latency=1.0)
        self._client = pubsub_v1.PublisherClient(batch_settings=settings)
        self._bars = self._client.topic_path(project, bars_topic)
        self._alerts = self._client.topic_path(project, alerts_topic)
        self.published = 0
        self.failed = 0

    def _done(self, future) -> None:
        if future.exception() is None:
            self.published += 1
        else:
            self.failed += 1
            log.error("publish failed: %r", future.exception())

    def _publish(self, topic: str, record: dict, symbol: str) -> None:
        data = json.dumps(record, separators=(",", ":")).encode()
        self._client.publish(topic, data, symbol=symbol).add_done_callback(self._done)

    def write_bars(self, bars: list[Bar]) -> None:
        ts = now_ms()
        for b in bars:
            self._publish(self._bars, b.to_record(ts), b.symbol)

    def write_alerts(self, alerts: list[Alert]) -> None:
        ts = now_ms()
        for a in alerts:
            self._publish(self._alerts, a.to_record(ts), a.symbol)

    def close(self) -> None:
        self._client.stop()  # sends anything still batched


class DuckDBSink:
    """Writes to the same raw tables as BigQuery, in a local DuckDB file (demo mode)."""

    def __init__(self, path: str | Path) -> None:
        import duckdb

        self._con = duckdb.connect(str(path))
        self._con.execute("create schema if not exists crypto_raw")
        self._con.execute(
            """create table if not exists crypto_raw.bars_1s (
                source varchar, symbol varchar, window_start timestamp,
                open double, high double, low double, close double,
                volume double, quote_volume double, buy_volume double,
                trade_count bigint, first_trade_id bigint, last_trade_id bigint,
                ingested_at timestamp)"""
        )
        self._con.execute(
            """create table if not exists crypto_raw.alerts (
                alert_id varchar, source varchar, symbol varchar, window_start timestamp,
                lookback_seconds integer, ref_price double, price double,
                pct_change double, direction varchar, detected_at timestamp)"""
        )

    @staticmethod
    def _ts(us: int) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(us / 1e6)) + f".{us % 1_000_000:06d}"

    def write_bars(self, bars: list[Bar]) -> None:
        if not bars:
            return
        rows = []
        for b in bars:
            # In demo replays, "ingested" is when the bar closed in event time (+ ~2s watermark).
            r = b.to_record(b.window_start_ms + b.window_ms + 2000)
            rows.append(
                (
                    r["source"],
                    r["symbol"],
                    self._ts(r["window_start"]),
                    r["open"],
                    r["high"],
                    r["low"],
                    r["close"],
                    r["volume"],
                    r["quote_volume"],
                    r["buy_volume"],
                    r["trade_count"],
                    r["first_trade_id"],
                    r["last_trade_id"],
                    self._ts(r["ingested_at"]),
                )
            )
        self._con.executemany("insert into crypto_raw.bars_1s values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def write_alerts(self, alerts: list[Alert]) -> None:
        for a in alerts:
            r = a.to_record(a.window_start_ms + 3000)
            self._con.execute(
                "insert into crypto_raw.alerts values (?,?,?,?,?,?,?,?,?,?)",
                (
                    r["alert_id"],
                    r["source"],
                    r["symbol"],
                    self._ts(r["window_start"]),
                    r["lookback_seconds"],
                    r["ref_price"],
                    r["price"],
                    r["pct_change"],
                    r["direction"],
                    self._ts(r["detected_at"]),
                ),
            )

    def close(self) -> None:
        self._con.close()
