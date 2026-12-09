"""Event-time tumbling windows with a watermark.

Trades are grouped into fixed windows (default 1 second) by the time the trade
happened at the exchange, not the time we received it. A window is only
closed once the watermark (newest event time seen minus `allowed_lateness_ms`)
has passed its end, so trades that arrive a little late still land in the
right bar. Trades that arrive after their window closed are counted and
dropped, so a bar is never emitted twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import Bar, Trade


@dataclass
class WindowStats:
    trades_in: int = 0
    late_trades: int = 0
    duplicate_trades: int = 0
    bars_out: int = 0


@dataclass
class TumblingWindowAggregator:
    window_ms: int = 1000
    allowed_lateness_ms: int = 2000
    stats: WindowStats = field(default_factory=WindowStats)
    _open: dict[tuple[str, int], Bar] = field(default_factory=dict)
    _watermark_ms: int = 0
    _max_event_ms: int = 0
    # Last trade id seen per symbol: exchanges may resend a trade after a reconnect.
    _last_id: dict[str, int] = field(default_factory=dict)

    @property
    def watermark_ms(self) -> int:
        return self._watermark_ms

    def window_start(self, event_time_ms: int) -> int:
        return event_time_ms - (event_time_ms % self.window_ms)

    def add(self, trade: Trade) -> list[Bar]:
        """Add one trade; return any bars that are now complete."""
        self.stats.trades_in += 1
        if trade.trade_id <= self._last_id.get(trade.symbol, -1):
            self.stats.duplicate_trades += 1
            return []
        self._last_id[trade.symbol] = trade.trade_id

        start = self.window_start(trade.event_time_ms)
        if start + self.window_ms <= self._watermark_ms:
            self.stats.late_trades += 1
            return []

        key = (trade.symbol, start)
        bar = self._open.get(key)
        notional = trade.price * trade.quantity
        buy = 0.0 if trade.is_buyer_maker else trade.quantity
        if bar is None:
            self._open[key] = Bar(
                source=trade.source,
                symbol=trade.symbol,
                window_start_ms=start,
                window_ms=self.window_ms,
                open=trade.price,
                high=trade.price,
                low=trade.price,
                close=trade.price,
                volume=trade.quantity,
                quote_volume=notional,
                buy_volume=buy,
                trade_count=1,
                first_trade_id=trade.trade_id,
                last_trade_id=trade.trade_id,
            )
        else:
            # Trade ids increase with time, so they decide open/close order.
            if trade.trade_id < bar.first_trade_id:
                bar.open, bar.first_trade_id = trade.price, trade.trade_id
            if trade.trade_id > bar.last_trade_id:
                bar.close, bar.last_trade_id = trade.price, trade.trade_id
            bar.high = max(bar.high, trade.price)
            bar.low = min(bar.low, trade.price)
            bar.volume += trade.quantity
            bar.quote_volume += notional
            bar.buy_volume += buy
            bar.trade_count += 1

        if trade.event_time_ms > self._max_event_ms:
            self._max_event_ms = trade.event_time_ms
        return self.advance_watermark(self._max_event_ms - self.allowed_lateness_ms)

    def advance_watermark(self, watermark_ms: int) -> list[Bar]:
        """Move the watermark forward (never back) and emit closed windows in time order."""
        if watermark_ms <= self._watermark_ms:
            return []
        self._watermark_ms = watermark_ms
        closed = [k for k in self._open if k[1] + self.window_ms <= watermark_ms]
        closed.sort(key=lambda k: (k[1], k[0]))
        bars = [self._open.pop(k) for k in closed]
        self.stats.bars_out += len(bars)
        return bars

    def flush(self) -> list[Bar]:
        """Emit every open window, e.g. on shutdown."""
        bars = sorted(self._open.values(), key=lambda b: (b.window_start_ms, b.symbol))
        self._open.clear()
        self.stats.bars_out += len(bars)
        return bars
