"""Typed view of Splash's GET /status (subset we use).

Shapes verified against a live splash 1.8.0 server; see
research/splash-engine-findings.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Batch:
    valid: bool = False
    tokens_per_second: Optional[float] = None


@dataclass
class Metrics:
    prefill_input_tokens: Optional[float] = None
    prefill_wall_ms: Optional[float] = None
    prefill_tokens_per_second: Optional[float] = None  # lifetime avg
    decode_output_tokens: Optional[float] = None
    decode_wall_ms: Optional[float] = None
    decode_tokens_per_second: Optional[float] = None  # lifetime avg
    current_prefill_batch: Batch = field(default_factory=Batch)
    current_decode_batch: Batch = field(default_factory=Batch)


@dataclass
class Status:
    metrics: Optional[Metrics] = None


def _batch(raw: Optional[dict]) -> Batch:
    if not isinstance(raw, dict):
        return Batch()
    return Batch(
        valid=bool(raw.get("valid")),
        tokens_per_second=_num(raw.get("tokens_per_second")),
    )


def _num(value) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def parse_status(data: dict) -> Status:
    metrics_raw = data.get("metrics") or {}
    metrics = Metrics(
        prefill_input_tokens=_num(metrics_raw.get("prefill_input_tokens")),
        prefill_wall_ms=_num(metrics_raw.get("prefill_wall_ms")),
        prefill_tokens_per_second=_num(metrics_raw.get("prefill_tokens_per_second")),
        decode_output_tokens=_num(metrics_raw.get("decode_output_tokens")),
        decode_wall_ms=_num(metrics_raw.get("decode_wall_ms")),
        decode_tokens_per_second=_num(metrics_raw.get("decode_tokens_per_second")),
        current_prefill_batch=_batch(metrics_raw.get("current_prefill_batch")),
        current_decode_batch=_batch(metrics_raw.get("current_decode_batch")),
    )

    return Status(metrics=metrics)
