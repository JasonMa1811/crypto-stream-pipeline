import asyncio
import gzip
import json

import duckdb

from cryptostream.config import Settings
from cryptostream.pipeline import Pipeline
from cryptostream.sinks import DuckDBSink


def write_sample(path, n_seconds=180):
    with gzip.open(path, "wt") as f:
        tid = 0
        for s in range(n_seconds):
            # BTC flat at 100, then jumps 2% at 120s
            price = 100.0 if s < 120 else 102.0
            for k in range(3):
                tid += 1
                data = {
                    "e": "aggTrade",
                    "s": "BTCUSDT",
                    "a": tid,
                    "p": str(price),
                    "q": "0.5",
                    "T": 1_700_000_000_000 + s * 1000 + k * 300,
                    "m": k == 1,
                }
                f.write(json.dumps({"stream": "btcusdt@aggTrade", "data": data}) + "\n")


def test_replay_end_to_end_into_duckdb(tmp_path):
    sample = tmp_path / "s.jsonl.gz"
    db = tmp_path / "t.duckdb"
    write_sample(sample)
    s = Settings()
    s.source, s.replay_file, s.replay_speed = "replay", str(sample), 0
    p = Pipeline(s, DuckDBSink(db))
    asyncio.run(p.run())

    con = duckdb.connect(str(db))
    n, trades, vol = con.execute("select count(*), sum(trade_count), sum(volume) from crypto_raw.bars_1s").fetchone()
    assert n == 180  # one bar per second, none lost or doubled
    assert trades == 540
    assert vol == 270
    alerts = con.execute("select symbol, direction, pct_change from crypto_raw.alerts").fetchall()
    assert alerts == [("BTCUSDT", "up", 2.0)]
