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
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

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


# Range -> (how far back, which table, bar size in seconds). Short ranges read raw 1-second bars;
# longer ones read dbt candle tables, which never expire, so every query stays small.
RANGES = {
    "15m": (timedelta(minutes=15), "raw", 1),
    "1H": (timedelta(hours=1), "raw", 5),
    "6H": (timedelta(hours=6), "fct_candles_1m", 60),
    "1D": (timedelta(days=1), "fct_candles_1m", 300),
    "5D": (timedelta(days=5), "fct_candles_1m", 900),
    "1W": (timedelta(days=7), "fct_candles_1h", 3600),
    "1M": (timedelta(days=30), "fct_candles_1h", 4 * 3600),
    "3M": (timedelta(days=90), "fct_candles_1d", 86400),
    "1Y": (timedelta(days=365), "fct_candles_1d", 86400),
    "All": (None, "fct_candles_1d", 7 * 86400),
}
LIVE_RANGES = {"15m", "1H"}  # these auto-refresh; longer ranges change too slowly to need it


def bar_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}-second"
    if seconds < 3600:
        return f"{seconds // 60}-minute"
    if seconds < 86400:
        return f"{seconds // 3600}-hour"
    return "daily" if seconds == 86400 else "weekly"


@st.cache_data(ttl=LIVE_REFRESH_S, show_spinner=False)
def candles(table, symbol, bucket_s, start, end):
    return backend.candles(table, symbol, bucket_s, start, end)


@st.cache_data(ttl=300, show_spinner=False)
def latest_bucket(table, symbol):
    return backend.latest_bucket(table, symbol)


def price_history(symbol: str, rng: str, end: datetime) -> pd.DataFrame:
    """Candles for a range. dbt tables refresh hourly, so the newest part comes from raw bars."""
    span, table, bucket_s = RANGES[rng]
    start = end - span if span else None
    if table == "raw":
        return candles("raw", symbol, bucket_s, start, end)
    hist = candles(table, symbol, bucket_s, start, end)
    last = latest_bucket(table, symbol)
    tail_from = max(last, end - timedelta(hours=3)) if last else end - timedelta(hours=3)
    tail = candles("raw", symbol, bucket_s, tail_from, end)
    if not hist.empty and not tail.empty:
        tail = tail[tail.t > hist.t.max()]
    return pd.concat([hist, tail], ignore_index=True)


def add_gaps(d: pd.DataFrame, bucket_s: int) -> pd.DataFrame:
    """Insert empty points where data is missing, so lines show a break instead of a straight join."""
    if len(d) < 2:
        return d
    gap = d.t.diff().dt.total_seconds() > max(30, 3 * bucket_s)
    if not gap.any():
        return d
    breaks = pd.DataFrame({"t": d.t[gap] - pd.Timedelta(seconds=bucket_s)})
    return pd.concat([d, breaks], ignore_index=True).sort_values("t")


def price_chart(symbol: str, key: str, default_range: str, paused: bool) -> None:
    rng = st.segmented_control("Range", list(RANGES), default=default_range, key=f"range_{key}") or default_range
    span, table, bucket_s = RANGES[rng]
    refresh = rng in LIVE_RANGES and not paused

    @st.fragment(run_every=(LIVE_REFRESH_S if live else 3) if refresh else None)
    def chart() -> None:
        if rng in LIVE_RANGES:
            end = now_cursor()
        else:  # history ranges end now, rounded to 5 minutes so the query cache is shared
            t = int(time.time()) // 300 * 300
            end = datetime.fromtimestamp(t, UTC).replace(tzinfo=None)
        d = price_history(symbol, rng, end)
        if d.empty:
            st.info(f"No data for {COINS[symbol]} in this range yet.")
            return
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.78, 0.22], vertical_spacing=0.03)
        if bucket_s < 60:
            g = add_gaps(d, bucket_s)
            fig.add_trace(
                go.Scatter(x=g.t, y=g.close, mode="lines", line={"width": 1.5}, name="Price", connectgaps=False),
                row=1,
                col=1,
            )
        else:
            fig.add_trace(
                go.Candlestick(x=d.t, open=d.open, high=d.high, low=d.low, close=d.close, name="Price"),
                row=1,
                col=1,
            )
        up = d.close >= d.open
        fig.add_trace(
            go.Bar(
                x=d.t, y=d.quote_volume, name="Volume (USD)", marker_color=["#26a69a" if u else "#ef5350" for u in up]
            ),
            row=2,
            col=1,
        )
        if span is not None and span <= timedelta(days=1):
            a = alerts(end)
            a = a[(a.symbol == symbol) & (a.alert_at > end - span)]
            if not a.empty:
                fig.add_trace(
                    go.Scatter(
                        x=a.alert_at,
                        y=a.price,
                        mode="markers",
                        name="Spike alert",
                        marker={
                            "size": 13,
                            "symbol": ["triangle-up" if x == "up" else "triangle-down" for x in a.direction],
                            "color": ["#2ca02c" if x == "up" else "#d62728" for x in a.direction],
                        },
                        hovertext=[
                            f"Spike {x} {p:+.2f}% in 60s" for x, p in zip(a["direction"], a["pct_change"], strict=True)
                        ],
                    ),
                    row=1,
                    col=1,
                )
        fig.update_layout(
            height=480,
            margin={"l": 10, "r": 10, "t": 40, "b": 10},
            title=f"{COINS[symbol]} · {bar_label(bucket_s)} bars · {rng} (USD)",
            showlegend=False,
            dragmode="pan",
            xaxis_rangeslider_visible=False,
            uirevision=f"{key}-{symbol}-{rng}",  # keep the user's zoom when the chart refreshes
        )
        fig.update_yaxes(title_text="Volume", row=2, col=1)
        st.plotly_chart(
            fig,
            use_container_width=True,
            key=f"chart_{key}",
            config={"scrollZoom": True, "displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]},
        )
        st.caption(
            f"Scroll to zoom, drag to move, double-click to reset · up to {end:%Y-%m-%d %H:%M} UTC · "
            f"{len(d):,} bars"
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
            last, first = d.close.iloc[-1], d.close.iloc[0]
            col.metric(
                name,
                f"${price_fmt(last)}",
                f"{(last - first) / first * 100:+.2f}% (15m)",
                help=f"≈ RM {price_fmt(last * myr)}" if myr else None,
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
    h = health()
    if not h.empty:
        c1, c2, c3, c4 = st.columns(4)
        latest = h[h.hour_start == h.hour_start.max()]
        c1.metric("Stream uptime (latest hour)", f"{latest.stream_uptime_pct.max():.0f}%")
        btc = h[h.symbol == "BTCUSDT"]
        c2.metric("Bitcoin coverage", f"{btc.coverage_pct.mean():.1f}%" if not btc.empty else "–")
        c3.metric("p95 ingest delay", f"{h.p95_ingest_lag_seconds.median():.1f}s")
        c4.metric("Duplicate rows removed", f"{int(h.duplicate_rows.sum()):,}")
        st.dataframe(h, hide_index=True, use_container_width=True)
