from cryptostream.detector import SpikeDetector
from cryptostream.models import Bar


def bar(t_s: int, close: float, symbol: str = "BTCUSDT") -> Bar:
    return Bar("binance", symbol, t_s * 1000, 1000, close, close, close, close, 1, close, 0, 1, 1, 1)


def test_no_alert_without_enough_history():
    d = SpikeDetector(threshold_pct=0.5, lookback_seconds=60)
    assert d.update(bar(0, 100)) is None
    assert d.update(bar(30, 110)) is None  # only 30s of history


def test_alert_on_big_move_within_lookback():
    d = SpikeDetector(threshold_pct=0.5, lookback_seconds=60)
    for t in range(0, 61):
        a = d.update(bar(t, 100))
        assert a is None
    a = d.update(bar(61, 101))  # +1% vs 60s ago
    assert a is not None
    assert a.direction == "up"
    assert a.pct_change == 1.0
    assert a.ref_price == 100


def test_small_move_is_ignored():
    d = SpikeDetector(threshold_pct=0.5, lookback_seconds=60)
    for t in range(0, 61):
        d.update(bar(t, 100))
    assert d.update(bar(61, 100.2)) is None


def test_cooldown_suppresses_repeat_alerts():
    d = SpikeDetector(threshold_pct=0.5, lookback_seconds=60, cooldown_seconds=300)
    for t in range(0, 61):
        d.update(bar(t, 100))
    assert d.update(bar(61, 99)) is not None
    assert d.update(bar(62, 98)) is None  # same move, inside cooldown


def test_data_gap_does_not_trigger_alert():
    d = SpikeDetector(threshold_pct=0.5, lookback_seconds=60)
    d.update(bar(0, 100))
    assert d.update(bar(500, 120)) is None  # 8 minutes of missing data


def test_symbols_are_independent():
    d = SpikeDetector(threshold_pct=0.5, lookback_seconds=60)
    for t in range(0, 61):
        d.update(bar(t, 100, "BTCUSDT"))
        d.update(bar(t, 50, "ETHUSDT"))
    assert d.update(bar(61, 100, "BTCUSDT")) is None
    a = d.update(bar(61, 49, "ETHUSDT"))
    assert a is not None and a.symbol == "ETHUSDT" and a.direction == "down"


def test_history_is_bounded():
    d = SpikeDetector(threshold_pct=50, lookback_seconds=60)
    for t in range(0, 10_000):
        d.update(bar(t, 100))
    assert len(d._history["BTCUSDT"]) <= 62
