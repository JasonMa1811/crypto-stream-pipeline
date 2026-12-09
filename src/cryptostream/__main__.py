"""Run the stream reader: `python -m cryptostream --help`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal

from .config import Settings
from .pipeline import Pipeline, make_sink


def parse_args() -> Settings:
    s = Settings()
    p = argparse.ArgumentParser(prog="cryptostream", description=__doc__)
    p.add_argument("--source", choices=["binance", "coinbase", "replay"], default=s.source)
    p.add_argument("--sink", choices=["pubsub", "duckdb", "stdout"], default=s.sink)
    p.add_argument("--symbols", default=",".join(s.symbols))
    p.add_argument("--replay-file", default=s.replay_file)
    p.add_argument("--replay-speed", type=float, default=s.replay_speed)
    p.add_argument("--duckdb-path", default=s.duckdb_path)
    p.add_argument("--spike-threshold-pct", type=float, default=s.spike_threshold_pct)
    a = p.parse_args()
    s.source, s.sink = a.source, a.sink
    s.symbols = [x.strip().upper() for x in a.symbols.split(",") if x.strip()]
    s.replay_file, s.replay_speed, s.duckdb_path = a.replay_file, a.replay_speed, a.duckdb_path
    s.spike_threshold_pct = a.spike_threshold_pct
    return s


async def amain(settings: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await Pipeline(settings, make_sink(settings)).run(stop)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = parse_args()
    logging.getLogger(__name__).info(
        "starting source=%s sink=%s symbols=%s", settings.source, settings.sink, settings.symbols
    )
    asyncio.run(amain(settings))


if __name__ == "__main__":
    main()
