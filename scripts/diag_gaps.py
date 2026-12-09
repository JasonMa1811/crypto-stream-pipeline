"""Temporary: report missing buckets per coin and range, exactly as the dashboard queries them."""
import sys
from datetime import UTC, datetime, timedelta

import pandas as pd

sys.path.insert(0, "dashboard")
from warehouse import BigQueryBackend  # noqa: E402

RANGES = {"15m": (timedelta(minutes=15), "raw", 1), "1H": (timedelta(hours=1), "raw", 5),
          "6H": (timedelta(hours=6), "fct_candles_1m", 60), "1D": (timedelta(days=1), "fct_candles_1m", 300),
          "5D": (timedelta(days=5), "fct_candles_1m", 900), "1W": (timedelta(days=7), "fct_candles_1h", 3600),
          "1M": (timedelta(days=30), "fct_candles_1h", 14400), "3M": (timedelta(days=90), "fct_candles_1d", 86400),
          "1Y": (timedelta(days=365), "fct_candles_1d", 86400)}
b = BigQueryBackend("my-data-jobs")
end = datetime.now(UTC).replace(tzinfo=None)
for sym in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]:
    for rng, (span, table, bs) in RANGES.items():
        start = end - span
        d = b.candles(table, sym, bs, start, end)
        if table != "raw":
            last = b.latest_bucket(table, sym)
            tail_from = max(last, end - timedelta(hours=3)) if last else end - timedelta(hours=3)
            tail = b.candles("raw", sym, bs, tail_from, end)
            if not d.empty and not tail.empty:
                tail = tail[tail.t > d.t.max()]
            d = pd.concat([d, tail], ignore_index=True)
        exp = int(span.total_seconds() // bs)
        gaps = d.t.diff().dt.total_seconds()
        big = d.t[gaps > max(30, 3 * bs)]
        desc = "; ".join(f"{(t - timedelta(seconds=g)).strftime('%m-%d %H:%M:%S')}→{t.strftime('%H:%M:%S')}"
                         for t, g in zip(big, gaps[gaps > max(30, 3 * bs)]))[:300]
        first = d.t.min() if not d.empty else None
        print(f"{sym} {rng:>3} {table:15} buckets {len(d):6}/{exp:6} first {first} gaps {len(big)} {desc}")
q = b._q("""select symbol, data_source, count(*) n, min(bucket_start) lo, max(bucket_start) hi
            from `{p}.crypto.fct_candles_1m` where bucket_start > timestamp_sub(current_timestamp(), interval 3 day)
            group by 1,2 order by 1,2""")
print(q.to_string())
q = b._q("""select symbol, candle_interval, count(*) n, min(open_time) lo, max(open_time) hi from `{p}.crypto_raw.klines`
            where open_time > timestamp('2000-01-01') group by 1,2 order by 1,2""")
print(q.to_string())
