"""Live crypto market dashboard.

LIVE mode reads BigQuery (when GCP secrets are set). DEMO mode replays the
recorded sample from the local DuckDB file, so anyone can run it with no keys.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

sys.path.insert(0, str(Path(__file__).parent))
from warehouse import DEMO_DB, ROOT, BigQueryBackend, DuckDBBackend  # noqa: E402

st.set_page_config(page_title="Live Crypto Stream", page_icon="📈", layout="wide")

COINS = {"BTCUSDT": "Bitcoin", "ETHUSDT": "Ethereum", "SOLUSDT": "Solana", "BNBUSDT": "BNB", "XRPUSDT": "XRP"}
WINDOW = timedelta(minutes=15)
DEMO_SPEED = 5  # demo plays the recording 5x faster than real time
LIVE_REFRESH_S = 15
# Auto-refresh pauses after this long so a forgotten browser tab can't run up BigQuery costs.
AUTO_PAUSE_AFTER = timedelta(minutes=20)


def read_secrets() -> dict:
    """Streamlit secrets if a secrets.toml exists (checked first, so demo mode shows no warning)."""
    candidates = [Path.home() / ".streamlit" / "secrets.toml", Path.cwd() / ".streamlit" / "secrets.toml"]
    if not any(p.exists() for p in candidates):
        return {}
    try:
        return dict(st.secrets)
    except FileNotFoundError:
        return {}


@st.cache_resource
def get_backend():
    secrets = read_secrets()
    if secrets.get("gcp_project"):
        info = None
        if secrets.get("gcp_key_b64"):  # base64 key in a multi-line string: safe to copy and paste
            info = json.loads(base64.b64decode("".join(secrets["gcp_key_b64"].split())))
        elif "gcp_service_account" in secrets:
            info = dict(secrets["gcp_service_account"])
        return BigQueryBackend(secrets["gcp_project"], info)
    if not DEMO_DB.exists():
        with st.spinner("First run: building the demo database from the recorded sample (about a minute) ..."):
            subprocess.run([sys.executable, str(ROOT / "demo" / "build_demo.py")], check=True, cwd=ROOT)
    return DuckDBBackend()


backend = get_backend()
live = backend.mode == "live"


@st.cache_data(ttl=600)
def time_range():
    return backend.time_range()


@st.cache_data(ttl=LIVE_REFRESH_S, show_spinner=False)
def recent(start, end):
    return backend.recent_seconds(start, end)


@st.cache_data(ttl=LIVE_REFRESH_S, show_spinner=False)
def alerts(end):
    return backend.alerts(end)


@st.cache_data(ttl=300, show_spinner=False)
def daily():
    return backend.daily()


@st.cache_data(ttl=300, show_spinner=False)
def health():
    return backend.health()


@st.cache_data(ttl=300, show_spinner=False)
def last_refresh():
    return backend.last_refresh()


@st.cache_data(ttl=300, show_spinner=False)
def outcomes():
    return backend.spike_outcomes()


@st.cache_data(ttl=3600, show_spinner=False)
def fx():
    return backend.fx_rate()


def now_cursor() -> datetime:
    """'Now' for the charts: real time when live; a looping playhead over the recording in demo."""
    if live:
        # Rounded down to the refresh step so all viewers share one cached query.
        t = int(time.time()) // LIVE_REFRESH_S * LIVE_REFRESH_S
        return datetime.fromtimestamp(t, UTC).replace(tzinfo=None)  # naive UTC everywhere
    lo, hi = time_range()
    span = (hi - lo).total_seconds() - WINDOW.total_seconds()
    if span <= 0:
        return hi
    if "demo_t0" not in st.session_state:
        st.session_state.demo_t0 = time.time()
    played = ((time.time() - st.session_state.demo_t0) * DEMO_SPEED) % span
    return (lo + WINDOW + timedelta(seconds=played)).replace(microsecond=0)


def price_fmt(x: float) -> str:
    return f"{x:,.2f}" if x >= 1 else f"{x:,.4f}"


# Range buttons are shortcuts: they set how much time the chart shows first. After that, scrolling and
# zooming decide what is loaded (see time_chart below).
RANGES = {
    "15m": timedelta(minutes=15),
    "1H": timedelta(hours=1),
    "6H": timedelta(hours=6),
    "1D": timedelta(days=1),
    "5D": timedelta(days=5),
    "1W": timedelta(days=7),
    "1M": timedelta(days=30),
    "3M": timedelta(days=90),
    "1Y": timedelta(days=365),
    "All": None,
}
LIVE_RANGES = {"15m", "1H"}  # these auto-refresh; longer ranges change too slowly to need it
EARLIEST = datetime(2017, 7, 1)  # before Binance existed: "All" starts here

# Bar sizes the chart can switch between, and where each one is read from. Short bars come from raw
# 1-second data (kept 60 days); longer bars from dbt candle tables, which never expire. The chart picks
# the smallest bar that keeps the visible part under MAX_BARS, so every query stays small.
BAR_SIZES = [1, 5, 15, 60, 300, 900, 3600, 4 * 3600, 86400, 7 * 86400]
MAX_BARS = 900
MYT_OFFSET_S = 8 * 3600  # the chart's time axis shows Malaysia time

_time_chart = components.declare_component("time_chart", path=str(Path(__file__).parent / "time_chart"))


def pick_bar(span_s: float) -> int:
    return next((b for b in BAR_SIZES if span_s / b <= MAX_BARS), BAR_SIZES[-1])


def source_table(bar_s: int) -> str:
    if bar_s < 60:
        return "raw"
    if bar_s < 3600:
        return "fct_candles_1m"
    if bar_s < 86400:
        return "fct_candles_1h"
    return "fct_candles_1d"


def bar_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}-second"
    if seconds < 3600:
        return f"{seconds // 60}-minute"
    if seconds < 86400:
        return f"{seconds // 3600}-hour"
    return "daily" if seconds == 86400 else "weekly"


@st.cache_data(ttl=LIVE_REFRESH_S, show_spinner=False, max_entries=500)
def candles(table, symbol, bucket_s, start, end):
    return backend.candles(table, symbol, bucket_s, start, end)


@st.cache_data(ttl=300, show_spinner=False)
def latest_bucket(table, symbol):
    return backend.latest_bucket(table, symbol)


def load_bars(symbol: str, bar_s: int, start: datetime, end: datetime) -> pd.DataFrame:
    """Candles of bar_s seconds between start and end, from the cheapest table that has them.

    - dbt tables refresh hourly, so their newest part is topped up from raw bars.
    - Raw 1-second data only goes back 60 days (and to when the stream started), so for older
      times the chart falls back to 1-minute candles.
    """
    table = source_table(bar_s)
    if table == "raw":
        d = candles("raw", symbol, bar_s, start, end)
        first = pd.Timestamp(d.t.min()) if not d.empty else pd.Timestamp(end)
        if first > pd.Timestamp(start) + pd.Timedelta(minutes=5):
            older = load_bars(symbol, 60, start, first.to_pydatetime())
            older = older[older.t < first]
            if not older.empty:
                d = pd.concat([older, d], ignore_index=True)
                d.attrs["coarse_before"] = first
        return d
    hist = candles(table, symbol, bar_s, start, end)
    last = latest_bucket(table, symbol)
    if end > datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=24) or not live:
        tail_from = max(last, end - timedelta(hours=24)) if last else end - timedelta(hours=24)
        tail = candles("raw", symbol, bar_s, max(tail_from, start), end)
        if not hist.empty and not tail.empty:
            tail = tail[tail.t > hist.t.max()]
        hist = pd.concat([hist, tail], ignore_index=True)
    return hist


def _floor(t: datetime, step_s: int) -> datetime:
    ts = int(t.replace(tzinfo=UTC).timestamp())
    return datetime.fromtimestamp(ts // step_s * step_s, UTC).replace(tzinfo=None)


def _num(x) -> float:
    return 0.0 if pd.isna(x) else float(x)


def _epoch(t) -> int:
    return int(pd.Timestamp(t).tz_localize("UTC").timestamp())


@st.cache_data(ttl=300, show_spinner=False)
def opening_price(symbol: str, rng: str, end: datetime) -> float | None:
    """Price at the start of a range button's period, from the cheapest candle table that covers it."""
    span = RANGES[rng]
    start = end - span if span else EARLIEST
    # Same bars as the chart shows for that range, so the % matches the chart's first candle.
    d = load_bars(symbol, pick_bar((end - start).total_seconds()), start, end).dropna(subset=["open"])
    return float(d.sort_values("t").open.iloc[0]) if not d.empty else None


def price_chart(symbol: str, key: str, default_range: str, paused: bool) -> None:
    """A price chart you can scroll back in time. Zooming out switches to bigger bars automatically."""
    sk, rk = f"view_{key}", f"range_{key}"

    def on_range():  # clicking the selected button again un-selects it: treat that as "jump back"
        if st.session_state[rk] is None:
            st.session_state[rk] = st.session_state.get(f"{rk}_last", default_range)
        st.session_state[f"{rk}_last"] = st.session_state[rk]
        st.session_state.pop(sk, None)

    if rk not in st.session_state:
        st.session_state[rk] = default_range
    st.segmented_control("Range", list(RANGES), key=rk, on_change=on_range)
    if st.session_state.get(f"{sk}_symbol") != symbol:
        st.session_state.pop(sk, None)
        st.session_state[f"{sk}_symbol"] = symbol

    # Auto-refresh only while watching the last hour or less at the live edge.
    cur = st.session_state.get(sk)
    if cur is None:
        watching_live = (st.session_state[rk] or default_range) in LIVE_RANGES
    else:
        watching_live = cur["follow"] and (cur["to"] - cur["from"]) <= timedelta(hours=1)
    refresh = watching_live and not paused

    @st.fragment(run_every=(LIVE_REFRESH_S if live else 3) if refresh else None)
    def chart() -> None:
        now = now_cursor()
        v = st.session_state.get(sk)
        if v is None:  # first view, or a range button was pressed
            span = RANGES[st.session_state[rk] or default_range]
            frm = now - span if span else EARLIEST
            v = {"from": frm, "to": now, "follow": True, "nonce": st.session_state.get(f"{sk}_n", 0) + 1, "seq": 0}
            st.session_state[f"{sk}_n"] = v["nonce"]
            st.session_state[sk] = v
            jump = True
        else:
            jump = False

        ev = st.session_state.get(f"chart_{key}")  # what the chart asked for last time
        if ev and ev.get("nonce") == v["nonce"] and ev.get("seq", 0) > v["seq"]:
            v["seq"] = ev["seq"]
            v["from"] = datetime.fromtimestamp(ev["from"], UTC).replace(tzinfo=None)
            v["to"] = min(datetime.fromtimestamp(ev["to"], UTC).replace(tzinfo=None), now)
            v["follow"] = v["to"] >= now - timedelta(seconds=3 * pick_bar((v["to"] - v["from"]).total_seconds()))
            v["custom"] = True

        width = max((v["to"] - v["from"]).total_seconds(), 60)
        bar = pick_bar(width)
        if v["follow"]:  # live: keep the right edge at "now"
            v["to"] = now
            v["from"] = now - timedelta(seconds=width) if not jump else v["from"]
        grid = bar * 100  # snap the loaded window to a grid so nearby scrolls reuse the cached query
        load_from = max(_floor(v["from"] - timedelta(seconds=width), grid), EARLIEST)
        load_to = now if v["follow"] else min(_floor(v["to"] + timedelta(seconds=width / 2 + grid), grid), now)
        d = load_bars(symbol, bar, load_from, load_to)
        coarse_before = d.attrs.get("coarse_before")
        d = d.dropna(subset=["close"]).drop_duplicates("t", keep="last").sort_values("t")

        markers = []
        if bar < 3600:
            a = alerts(now)
            a = a[(a.symbol == symbol) & (a.alert_at >= load_from)]
            for r in a.itertuples():
                t = _epoch(r.alert_at) // bar * bar
                up = r.direction == "up"
                markers.append(
                    {
                        "time": t,
                        "position": "belowBar" if up else "aboveBar",
                        "color": "#2ca02c" if up else "#d62728",
                        "shape": "arrowUp" if up else "arrowDown",
                        "text": f"{r.pct_change:+.2f}%",
                    }
                )
            markers.sort(key=lambda m: m["time"])

        has_older = (
            not d.empty
            and load_from > EARLIEST
            and (d.t.min() - pd.Timestamp(load_from)).total_seconds() < 0.25 * (load_to - load_from).total_seconds()
        )
        myt = timedelta(hours=8)
        fmt = "%d %b %H:%M" if width < 3 * 86400 else "%d %b %Y"
        shown = f"{(v['from'] + myt):{fmt}} → {(v['to'] + myt):{fmt}}"
        label = f"**{COINS[symbol]}** · {bar_label(bar)} bars · {shown} MYT"
        if v.get("custom"):
            label += " · *your own zoom: click a range button to reset*"
        if coarse_before is not None:
            label += " · 1-minute bars further back (second-level data only exists since the stream started)"
        st.markdown(label)
        _time_chart(
            data=[
                [_epoch(r.t), float(r.open), float(r.high), float(r.low), float(r.close), _num(r.quote_volume)]
                for r in d.itertuples()
            ],
            bar=bar,
            bar_sizes=BAR_SIZES,
            max_bars=MAX_BARS,
            view={"from": _epoch(v["from"]), "to": _epoch(v["to"])},
            view_nonce=v["nonce"],
            follow=v["follow"],
            has_older=bool(has_older),
            loaded_from=_epoch(load_from),
            loaded_to=_epoch(load_to),
            now=_epoch(now),
            markers=markers,
            tz_offset_s=MYT_OFFSET_S,
            ack=(ev or {}).get("seq", 0),  # echo the chart's last request, so it always gets an answer
            height=520,
            key=f"chart_{key}",
            default=None,
        )
        st.caption(
            "Drag to go back in time, scroll or pinch to zoom. Zoom out and bars grow from seconds to minutes, "
            f"hours and days. {len(d):,} bars loaded. · Charts by "
            "[TradingView Lightweight Charts™](https://www.tradingview.com/lightweight-charts/), "
            "© 2025 [TradingView, Inc.](https://www.tradingview.com/)"
        )

    chart()


# ---------- header ----------
st.title("📈 Live crypto market stream")
if live:
    st.caption("LIVE · Binance trades → 1-second bars → Pub/Sub → BigQuery · refreshes every 15 seconds")
else:
    st.caption(
        f"DEMO · replaying a real recording of Binance trades at {DEMO_SPEED}x speed through the same pipeline code. "
        "Deploy with GCP keys to switch to live data."
    )

tab_live, tab_history, tab_alerts, tab_health = st.tabs(["Live", "Daily summary", "Spike alerts", "Pipeline health"])

with tab_live:
    symbol = st.radio("Coin", list(COINS), format_func=lambda s: COINS[s], horizontal=True)

    if "session_start" not in st.session_state:
        st.session_state.session_start = datetime.now(UTC)
    paused = live and datetime.now(UTC) - st.session_state.session_start > AUTO_PAUSE_AFTER
    if paused:
        st.info("Auto-refresh paused after 20 minutes to save query costs.")
        if st.button("Resume live updates"):
            st.session_state.session_start = datetime.now(UTC)
            st.rerun()

    @st.fragment(run_every=None if paused else (LIVE_REFRESH_S if live else 3))
    def live_panel():
        end = now_cursor()
        rng = st.session_state.get("range_live") or "15m"  # the chart's range button below
        df = recent(end - WINDOW, end)
        myr = fx()
        if df.empty:
            st.warning("No data in the last 15 minutes. The stream reader may be down.")
            return
        lag = (pd.Timestamp(end) - pd.Timestamp(df.window_start.max())).total_seconds()
        cols = st.columns(len(COINS) + 1)
        for col, (sym, name) in zip(cols, COINS.items(), strict=False):
            d = df[df.symbol == sym]
            if d.empty:
                col.metric(name, "–")
                continue
            last = d.close.iloc[-1]
            if rng == "15m":
                first = d.close.iloc[0]
            else:  # follow the range button, e.g. "+1.2% (1D)"; rounded to 5 minutes so the cache is shared
                first = opening_price(sym, rng, end.replace(minute=end.minute // 5 * 5, second=0))
            change = f"{(last - first) / first * 100:+.2f}% ({rng})" if first else None
            col.metric(
                name,
                f"${price_fmt(last)}",
                change,
                help=f"Change since the start of the selected range ({rng}).",
            )
            if myr:
                col.caption(f"RM {price_fmt(last * myr)}")
        cols[-1].metric("Data delay", f"{max(lag, 0):.0f}s", help="Time since the newest 1-second bar.")

    live_panel()
    price_chart(symbol, key="live", default_range="15m", paused=paused)

with tab_history:
    sym2 = st.selectbox("Coin ", list(COINS), format_func=lambda s: COINS[s])
    price_chart(sym2, key="history", default_range="1M", paused=True)
    d = daily()
    if not d.empty:
        show = d[
            [
                "trade_date_myt",
                "asset_name",
                "close_usd",
                "close_myr",
                "change_pct",
                "volume_myr",
                "volatility_pct",
                "spike_alerts",
                "coverage_pct",
                "stream_uptime_pct",
            ]
        ].rename(
            columns={
                "trade_date_myt": "Day (MYT)",
                "asset_name": "Coin",
                "close_usd": "Close (USD)",
                "close_myr": "Close (RM)",
                "change_pct": "Change %",
                "volume_myr": "Volume (RM)",
                "volatility_pct": "Volatility %",
                "spike_alerts": "Alerts",
                "coverage_pct": "Data coverage %",
                "stream_uptime_pct": "Stream uptime %",
            }
        )
        st.dataframe(
            show,
            hide_index=True,
            use_container_width=True,
            column_config={
                "Close (USD)": st.column_config.NumberColumn(format="%.2f"),
                "Close (RM)": st.column_config.NumberColumn(format="%.2f"),
                "Change %": st.column_config.NumberColumn(format="%.2f"),
                "Volume (RM)": st.column_config.NumberColumn(format="%.0f"),
                "Volatility %": st.column_config.NumberColumn(format="%.2f"),
                "Data coverage %": st.column_config.NumberColumn(format="%.1f"),
                "Stream uptime %": st.column_config.NumberColumn(format="%.1f"),
            },
        )
        if not live:
            st.caption("The demo recording is short, so a 'day' here covers only a few minutes.")

with tab_alerts:
    st.markdown(
        "An alert fires when a coin moves more than the threshold within 60 seconds. "
        "dbt then checks whether the move **kept going** or **reversed** in the next 15 minutes."
    )
    o = outcomes()
    if o.empty:
        st.info("No spike alerts yet.")
    else:
        st.dataframe(
            o[
                [
                    "alert_at",
                    "asset_name",
                    "direction",
                    "pct_change",
                    "price",
                    "detection_delay_seconds",
                    "pct_change_next_15m",
                    "outcome",
                ]
            ],
            hide_index=True,
            use_container_width=True,
        )

with tab_health:
    st.markdown(
        "How healthy is the stream itself? **Uptime** is how much of each hour the stream was running. "
        "**Coverage** is the share of those running seconds that had at least one trade (quiet coins like XRP "
        "naturally have some seconds with no trades). **Ingest delay** is the time from a 1-second window "
        "closing to its row landing in BigQuery, and **duplicates** are messages Pub/Sub delivered twice "
        "(removed in dbt). Updated hourly by dbt."
    )
    refreshed = last_refresh()
    if refreshed is not None:
        age = datetime.now(UTC).replace(tzinfo=None) - refreshed
        when = (refreshed + timedelta(hours=8)).strftime("%d %b %H:%M")
        if live and age > timedelta(hours=2):
            st.warning(
                f"These tables were last rebuilt at {when} MYT, {age.total_seconds() / 3600:.0f} hours ago. "
                "The hourly dbt job may have stopped: see docs/scheduling.md (When it breaks)."
            )
        else:
            st.caption(f"Last rebuilt by dbt at {when} MYT.")
    h = health()
    if not h.empty:
        c1, c2, c3, c4 = st.columns(4)
        # Headline uptime uses the last *complete* hour; the current hour is still filling up.
        ref = datetime.now(UTC).replace(tzinfo=None) if live else h.hour_start.max() + timedelta(hours=1)
        full = h[h.hour_start + timedelta(hours=1) <= ref]
        if full.empty:
            latest, label = h[h.hour_start == h.hour_start.max()], "Stream uptime (current hour, so far)"
        else:
            hour = full.hour_start.max()
            latest = full[full.hour_start == hour]
            label = f"Stream uptime ({(hour + timedelta(hours=8)):%H:00}–{(hour + timedelta(hours=9)):%H:00} MYT)"
        c1.metric(
            label,
            f"{latest.stream_uptime_pct.max():.0f}%",
            help="The last full hour. The current hour is still filling up.",
        )
        btc = h[h.symbol == "BTCUSDT"]
        c2.metric("Bitcoin coverage", f"{btc.coverage_pct.mean():.1f}%" if not btc.empty else "–")
        c3.metric("p95 ingest delay", f"{h.p95_ingest_lag_seconds.median():.1f}s")
        c4.metric("Duplicate rows removed", f"{int(h.duplicate_rows.sum()):,}")
        st.dataframe(h, hide_index=True, use_container_width=True)
