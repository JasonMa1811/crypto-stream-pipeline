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
def minute_bars(symbol, start, end):
    return backend.minute_bars(symbol, start, end)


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


def with_gaps(d: pd.DataFrame, max_gap_s: int = 30) -> pd.DataFrame:
    """Insert an empty point where data is missing for over 30s, so the chart shows a break, not a straight line."""
    if len(d) < 2:
        return d
    d = d.sort_values("window_start")
    gap_starts = d.window_start[d.window_start.diff().dt.total_seconds() > max_gap_s]
    if gap_starts.empty:
        return d
    breaks = pd.DataFrame({"window_start": gap_starts - pd.Timedelta(seconds=1), "close": float("nan")})
    return pd.concat([d, breaks]).sort_values("window_start")


def price_fmt(x: float) -> str:
    return f"{x:,.2f}" if x >= 1 else f"{x:,.4f}"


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

        d = with_gaps(df[df.symbol == symbol])
        fig = go.Figure(
            go.Scatter(x=d.window_start, y=d.close, mode="lines", line={"width": 1.5}, name="Price", connectgaps=False)
        )
        a = alerts(end)
        a = a[(a.symbol == symbol) & (a.alert_at > end - WINDOW)]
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
                )
            )
        fig.update_layout(
            height=380,
            margin={"l": 10, "r": 10, "t": 30, "b": 10},
            title=f"{COINS[symbol]} · every second, last 15 minutes (USD)",
            showlegend=False,
        )
        st.plotly_chart(fig, use_container_width=True)
        st.caption(f"Up to {end:%Y-%m-%d %H:%M:%S} UTC · {len(d):,} one-second bars shown")

    live_panel()

with tab_history:
    end = time_range()[1]
    sym2 = st.selectbox("Coin ", list(COINS), format_func=lambda s: COINS[s])
    m = minute_bars(sym2, end - timedelta(hours=24), end)
    if not m.empty:
        fig = go.Figure(go.Candlestick(x=m.minute_start, open=m.open, high=m.high, low=m.low, close=m.close, name=sym2))
        fig.update_layout(
            height=380,
            margin={"l": 10, "r": 10, "t": 30, "b": 10},
            title=f"{COINS[sym2]} · 1-minute candles",
            xaxis_rangeslider_visible=False,
        )
        st.plotly_chart(fig, use_container_width=True)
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
