import pytest
from conftest import make_trade

from cryptostream.windowing import TumblingWindowAggregator


def test_bar_ohlcv_from_trades():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=0)
    assert agg.add(make_trade(1, 1000, price=10, qty=1)) == []
    agg.add(make_trade(2, 1300, price=12, qty=2, buyer_maker=True))
    agg.add(make_trade(3, 1700, price=9, qty=1))
    bars = agg.add(make_trade(4, 2000, price=11))  # next window closes the first
    assert len(bars) == 1
    b = bars[0]
    assert (b.open, b.high, b.low, b.close) == (10, 12, 9, 9)
    assert b.volume == 4
    assert b.quote_volume == pytest.approx(10 + 24 + 9)
    assert b.buy_volume == 2  # trade 2 was seller-initiated
    assert b.trade_count == 3
    assert (b.first_trade_id, b.last_trade_id) == (1, 3)
    assert b.window_start_ms == 1000


def test_late_trade_within_lateness_lands_in_right_window():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=2000)
    agg.add(make_trade(1, 1500, price=10))
    agg.add(make_trade(9, 2500, price=50, symbol="ETHUSDT"))  # another symbol moves time forward
    agg.add(make_trade(2, 1900, price=20))  # arrives late, but before the watermark passes
    bars = agg.add(make_trade(10, 4100, price=51, symbol="ETHUSDT"))  # watermark 2100 closes window 1000
    btc = [b for b in bars if b.symbol == "BTCUSDT"]
    assert [b.window_start_ms for b in btc] == [1000]
    assert btc[0].high == 20
    assert btc[0].close == 20  # highest trade id in the window decides the close


def test_lower_trade_id_is_treated_as_resend():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=5000)
    agg.add(make_trade(5, 1100, price=50))
    agg.add(make_trade(2, 1200, price=20))  # ids only go up on one stream: a lower id is a resend
    bars = agg.flush()
    assert bars[0].open == 50
    assert agg.stats.duplicate_trades == 1


def test_trade_after_window_closed_is_counted_as_late_and_dropped():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=0)
    agg.add(make_trade(1, 1000))
    agg.add(make_trade(2, 3000))  # closes windows up to 3000
    assert agg.add(make_trade(3, 1500)) == []
    assert agg.stats.late_trades == 1


def test_duplicate_trade_ids_are_ignored():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=0)
    agg.add(make_trade(1, 1000, qty=1))
    agg.add(make_trade(1, 1000, qty=1))
    bars = agg.flush()
    assert bars[0].volume == 1
    assert agg.stats.duplicate_trades == 1


def test_symbols_get_separate_bars_in_time_order():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=0)
    agg.add(make_trade(1, 1000, symbol="ETHUSDT"))
    agg.add(make_trade(1, 1100, symbol="BTCUSDT"))
    agg.add(make_trade(2, 2100, symbol="BTCUSDT"))
    bars = agg.add(make_trade(3, 3200, symbol="BTCUSDT"))
    assert [(b.window_start_ms, b.symbol) for b in bars] == [(2000, "BTCUSDT")]


def test_watermark_never_moves_back():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=0)
    agg.add(make_trade(1, 5000))
    assert agg.advance_watermark(1000) == []
    assert agg.watermark_ms == 5000


def test_wall_clock_watermark_closes_quiet_windows():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=2000)
    agg.add(make_trade(1, 1000))
    assert [b.window_start_ms for b in agg.advance_watermark(2000)] == [1000]


def test_record_shape_uses_microseconds():
    agg = TumblingWindowAggregator(window_ms=1000, allowed_lateness_ms=0)
    agg.add(make_trade(1, 1234))
    rec = agg.flush()[0].to_record(ingested_at_ms=5000)
    assert rec["window_start"] == 1_000_000
    assert rec["ingested_at"] == 5_000_000
    assert "window_ms" not in rec
