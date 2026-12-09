"""Spike detection on the stream of 1-second bars.

For each new bar we compare its close with the price `lookback_seconds` ago.
If the move is at least `threshold_pct`, we raise an alert. A cooldown stops
one big move from raising an alert every second.
"""

from __future__ import annotations

import bisect
from collections import deque
from dataclasses import dataclass, field

from .models import Alert, Bar


@dataclass
class SpikeDetector:
    threshold_pct: float = 0.5
    lookback_seconds: int = 60
    cooldown_seconds: int = 300
    _history: dict[str, deque[tuple[int, float]]] = field(default_factory=dict)
    _last_alert_ms: dict[str, int] = field(default_factory=dict)

    def update(self, bar: Bar) -> Alert | None:
        hist = self._history.setdefault(bar.symbol, deque())
        now = bar.window_start_ms
        lookback_ms = self.lookback_seconds * 1000
        hist.append((now, bar.close))
        # Keep one point older than the lookback so there is always a reference price.
        while len(hist) > 2 and hist[1][0] <= now - lookback_ms:
            hist.popleft()

        times = [t for t, _ in hist]
        i = bisect.bisect_right(times, now - lookback_ms) - 1
        if i < 0:
            return None  # not enough history yet
        ref_time, ref_price = hist[i]
        if now - ref_time > 2 * lookback_ms:
            return None  # gap in data: don't compare against a stale price

        pct = (bar.close - ref_price) / ref_price * 100
        if abs(pct) < self.threshold_pct:
            return None
        last = self._last_alert_ms.get(bar.symbol)
        if last is not None and now - last < self.cooldown_seconds * 1000:
            return None
        self._last_alert_ms[bar.symbol] = now
        return Alert(
            alert_id=f"{bar.source}-{bar.symbol}-{now}",
            source=bar.source,
            symbol=bar.symbol,
            window_start_ms=now,
            lookback_seconds=self.lookback_seconds,
            ref_price=ref_price,
            price=bar.close,
            pct_change=round(pct, 4),
            direction="up" if pct > 0 else "down",
        )
