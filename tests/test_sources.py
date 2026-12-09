import json

import pytest

from cryptostream.sources import binance, coinbase


def test_binance_aggtrade_parse():
    raw = json.dumps(
        {
            "stream": "btcusdt@aggTrade",
            "data": {
                "e": "aggTrade",
                "E": 1,
                "s": "BTCUSDT",
                "a": 42,
                "p": "97000.10",
                "q": "0.005",
                "f": 1,
                "l": 2,
                "T": 1733650000123,
                "m": True,
                "M": True,
            },
        }
    )
    t = binance.parse_message(raw)
    assert t.symbol == "BTCUSDT" and t.trade_id == 42
    assert t.price == 97000.10 and t.quantity == 0.005
    assert t.event_time_ms == 1733650000123 and t.is_buyer_maker is True


def test_binance_ignores_other_events():
    assert binance.parse_message(json.dumps({"result": None, "id": 1})) is None


def test_binance_stream_url():
    assert binance.stream_url(["BTCUSDT", "ethusdt"]).endswith("btcusdt@aggTrade/ethusdt@aggTrade")


def test_coinbase_match_parse():
    raw = json.dumps(
        {
            "type": "match",
            "trade_id": 7,
            "product_id": "BTC-USD",
            "price": "97000",
            "size": "0.1",
            "side": "sell",
            "time": "2026-12-08T08:00:00.250000Z",
        }
    )
    t = coinbase.parse_message(raw)
    assert t.symbol == "BTCUSD" and t.trade_id == 7 and t.is_buyer_maker is False
    assert t.event_time_ms % 1000 == 250


def test_coinbase_product_id():
    assert coinbase.product_id("BTCUSDT") == "BTC-USD"
    with pytest.raises(ValueError):
        coinbase.product_id("BTCEUR")


def test_bad_message_raises_value_error():
    with pytest.raises(ValueError):
        binance.parse_message("not json")
