from cryptostream.models import Trade


def make_trade(
    trade_id: int, t_ms: int, price: float = 100.0, qty: float = 1.0, symbol: str = "BTCUSDT", buyer_maker: bool = False
) -> Trade:
    return Trade("binance", symbol, trade_id, price, qty, t_ms, buyer_maker)
