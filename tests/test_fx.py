from cryptostream.fx import parse_rates


def test_parse_single_day():
    payload = {
        "data": {
            "currency_code": "USD",
            "unit": 1,
            "rate": {"date": "2026-12-08", "buying_rate": 4.40, "selling_rate": 4.42, "middle_rate": 4.41},
        }
    }
    assert parse_rates(payload) == [{"rate_date": "2026-12-08", "myr_per_usd": 4.41}]


def test_parse_month_and_fallback_to_buy_sell_average():
    payload = {
        "data": {
            "unit": 1,
            "rate": [
                {"date": "2026-12-01", "buying_rate": 4.40, "selling_rate": 4.44, "middle_rate": None},
                {"date": "2026-12-02", "middle_rate": 4.43},
                {"date": None, "middle_rate": 4.5},
            ],
        }
    }
    assert parse_rates(payload) == [
        {"rate_date": "2026-12-01", "myr_per_usd": 4.42},
        {"rate_date": "2026-12-02", "myr_per_usd": 4.43},
    ]


def test_parse_empty():
    assert parse_rates({}) == []
