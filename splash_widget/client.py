"""Typed view of Splash's GET /status (subset we use).

Shapes verified against a live splash 1.8.0 server; see
research/splash-engine-findings.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .providers import parse_number as _num


@dataclass
class Batch:
    valid: bool = False
    tokens_per_second: Optional[float] = None


@dataclass
class Metrics:
    prefill_input_tokens: Optional[float] = None
    prefill_wall_ms: Optional[float] = None
    decode_output_tokens: Optional[float] = None
    decode_wall_ms: Optional[float] = None
    current_prefill_batch: Batch = field(default_factory=Batch)
    current_decode_batch: Batch = field(default_factory=Batch)


@dataclass
class Status:
    metrics: Optional[Metrics] = None
    active_request_count: Optional[int] = None
    prefill_active: Optional[bool] = None
    decode_active: Optional[bool] = None


def _batch(raw: Optional[dict]) -> Batch:
    if not isinstance(raw, dict):
        return Batch()
    return Batch(
        valid=bool(raw.get("valid")),
        tokens_per_second=_num(raw.get("tokens_per_second")),
    )


def _active_requests(data: dict) -> tuple[list, Optional[int]]:
    """Return active rows and a count, preserving missing-vs-empty state."""
    raw = data.get("active_requests")
    if isinstance(raw, list):
        return raw, len(raw)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return [], int(raw)
    requests = data.get("requests")
    if isinstance(requests, dict):
        raw = requests.get("active_requests")
        if isinstance(raw, list):
            return raw, len(raw)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return [], int(raw)
        active = requests.get("active")
        if isinstance(active, (int, float)) and not isinstance(active, bool):
            return [], int(active)
    return [], None


def _activity_flags(rows: list, count: Optional[int]) -> tuple[Optional[bool], Optional[bool]]:
    if count == 0:
        return False, False
    if not rows:
        return None, None
    prefill_phases = {"prefill", "reading", "prompt", "prefilling"}
    decode_phases = {"decode", "decoding", "generation", "generating", "answer", "answering"}
    inactive_phases = {
        "queued", "waiting", "waiting_resources", "waiting_prefix",
        "waiting_mask", "completed", "cancelled", "failed", "idle",
        "empty", "free",
    }
    known_phases = prefill_phases | decode_phases | inactive_phases
    phases = []
    unknown = False
    for row in rows:
        if not isinstance(row, dict):
            unknown = True
            continue
        phase = str(row.get("phase", row.get("state", ""))).lower()
        phases.append(phase)
        if phase not in known_phases:
            unknown = True
    has_prefill = any(phase in prefill_phases for phase in phases)
    has_decode = any(phase in decode_phases for phase in phases)
    if not has_prefill and not has_decode:
        if unknown:
            return None, None
        # Queued/waiting requests are not executing either phase.  Do not
        # leave a stale current-batch rate visible for them.
        return False, False
    prefill = True if has_prefill else (None if unknown else False)
    decode = True if has_decode else (None if unknown else False)
    return prefill, decode


def parse_status(data: dict) -> Status:
    metrics_raw = data.get("metrics") or {}
    metrics = Metrics(
        prefill_input_tokens=_num(metrics_raw.get("prefill_input_tokens")),
        prefill_wall_ms=_num(metrics_raw.get("prefill_wall_ms")),
        decode_output_tokens=_num(metrics_raw.get("decode_output_tokens")),
        decode_wall_ms=_num(metrics_raw.get("decode_wall_ms")),
        current_prefill_batch=_batch(metrics_raw.get("current_prefill_batch")),
        current_decode_batch=_batch(metrics_raw.get("current_decode_batch")),
    )

    active_requests, active_count = _active_requests(data)
    prefill_active, decode_active = _activity_flags(active_requests, active_count)
    return Status(
        metrics=metrics,
        active_request_count=active_count,
        prefill_active=prefill_active,
        decode_active=decode_active,
    )
