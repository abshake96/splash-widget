"""Windowed tok/s rates from Splash's cumulative counters, plus ring history."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Optional

from .client import Metrics, Status

HISTORY = 60  # ~1 minute at 1 s cadence


def _windowed_rate(d_tokens: float, d_ms: float) -> Optional[float]:
    """Rate from a counter delta: None when the wall clock didn't advance and
    tokens didn't either beyond a reset (negative tokens = engine restart)."""
    if d_ms > 0 and d_tokens >= 0:
        return d_tokens / (d_ms / 1000.0)
    if d_ms == 0:
        return 0.0  # no work since last poll = idle
    return None  # counter reset: unknown


@dataclass
class Rates:
    prefill_live: Optional[float] = None   # windowed tok/s, None = unknown
    decode_live: Optional[float] = None
    prefill_avg: Optional[float] = None    # lifetime gauge from server
    decode_avg: Optional[float] = None

    @property
    def known(self) -> bool:
        return self.prefill_live is not None or self.decode_live is not None


class RateTracker:
    """Computes windowed prefill/decode tok/s by delta-ing cumulative counters.

    Splash's own *_tokens_per_second gauges are lifetime averages since engine
    start, which lag badly. Deltas of prefill_input_tokens/prefill_wall_ms and
    decode_output_tokens/decode_wall_ms between polls give a responsive rate.
    """

    def __init__(self) -> None:
        self._prev: Optional[tuple[float, float, float, float]] = None
        # (prefill_tokens, prefill_wall_ms, decode_tokens, decode_wall_ms)
        self.prefill_history: deque[Optional[float]] = deque(maxlen=HISTORY)
        self.decode_history: deque[Optional[float]] = deque(maxlen=HISTORY)
        self.last: Rates = Rates()

    def update(self, status: Status) -> Rates:
        m: Optional[Metrics] = status.metrics
        if m is None:
            self._roll()
            return self.last

        prefill_avg = m.prefill_tokens_per_second
        decode_avg = m.decode_tokens_per_second

        cur: Optional[tuple[float, float, float, float]] = None
        if (
            m.prefill_input_tokens is not None
            and m.prefill_wall_ms is not None
            and m.decode_output_tokens is not None
            and m.decode_wall_ms is not None
        ):
            cur = (
                m.prefill_input_tokens,
                m.prefill_wall_ms,
                m.decode_output_tokens,
                m.decode_wall_ms,
            )

        prefill_live: Optional[float] = None
        decode_live: Optional[float] = None

        if cur is not None and self._prev is not None:
            prefill_live = _windowed_rate(
                cur[0] - self._prev[0], cur[1] - self._prev[1]
            )
            decode_live = _windowed_rate(
                cur[2] - self._prev[2], cur[3] - self._prev[3]
            )

        # Fallback only when counters are missing or were reset (first tick
        # after start): instantaneous current-batch rate. Never used for the
        # normal idle case — a zero delta there means 0, not "stale batch".
        if prefill_live is None and m.current_prefill_batch.valid:
            prefill_live = m.current_prefill_batch.tokens_per_second
        if decode_live is None and m.current_decode_batch.valid:
            decode_live = m.current_decode_batch.tokens_per_second

        self._prev = cur
        self.last = Rates(
            prefill_live=prefill_live,
            decode_live=decode_live,
            prefill_avg=prefill_avg,
            decode_avg=decode_avg,
        )
        # oMLX lesson: roll 0 (not None) for unknown ticks so sparkline
        # timelines stay contiguous; unknown-vs-idle is distinguished by
        # format_tps(None) -> "–" at display time.
        self.prefill_history.append(prefill_live if prefill_live is not None else 0.0)
        self.decode_history.append(decode_live if decode_live is not None else 0.0)
        return self.last

    def _roll(self) -> None:
        self.last = Rates()
        self.prefill_history.append(0.0)
        self.decode_history.append(0.0)

    def reset(self) -> None:
        self._prev = None