from cryptostream.backfill import parse_kline


def test_parse_kline():
    row = [1765238400000, "47000.1", "47100", "46900", "47050.5", "12.5", 1765238459999,
           "588000.25", 1234, "6.25", "294000.1", "0"]  # fmt: skip
    r = parse_kline(row, "BTCUSDT", "1m", "2026-12-09 01:00:00")
    assert r["open_time"] == "2025-12-09 00:00:00"
    assert (r["open"], r["high"], r["low"], r["close"]) == (47000.1, 47100.0, 46900.0, 47050.5)
    assert r["volume"] == 12.5 and r["quote_volume"] == 588000.25
    assert r["buy_volume"] == 6.25 and r["trade_count"] == 1234
    assert r["data_source"] == "binance_rest" and r["candle_interval"] == "1m"
