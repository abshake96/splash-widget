"""Provider configuration, normalized snapshots, URL handling, and histories.

This module is deliberately GUI-free so provider behavior can be tested without
AppKit or a running inference server.
"""

from __future__ import annotations

import math
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

PROVIDER_ORDER = ("splash", "omlx", "strata")
PROVIDER_LABELS = {"splash": "Splash", "omlx": "oMLX", "strata": "Strata"}
PROVIDER_ABBREVIATIONS = {"splash": "SP", "omlx": "OM", "strata": "ST"}
PROVIDER_COLORS = {
    "splash": "systemBlueColor",
    "omlx": "systemOrangeColor",
    "strata": "systemGreenColor",
}
HISTORY = 60
MAX_TELEMETRY_BYTES = 2 * 1024 * 1024


@dataclass
class ProviderConfig:
    """A provider's read-only connection settings.

    ``api_key`` is intentionally excluded from ``repr``.  Keys are held in
    memory or supplied through environment references, never persisted by the
    widget in NSUserDefaults.
    """

    provider: str
    url: str
    api_key: Optional[str] = field(default=None, repr=False)
    timeout: float = 2.0
    enabled: bool = True
    auth_style: str = "bearer"  # bearer or x-api-key

    def __post_init__(self) -> None:
        if self.provider not in PROVIDER_ORDER:
            raise ValueError(f"unknown provider: {self.provider}")
        if not 0 < self.timeout <= 30:
            raise ValueError("timeout must be between 0 and 30 seconds")
        if self.auth_style not in ("bearer", "x-api-key"):
            raise ValueError("auth_style must be bearer or x-api-key")


@dataclass
class ProviderSnapshot:
    """Normalized, provider-independent view of one poll.

    ``online`` describes reachability, while ``busy`` describes work.  A
    successful empty activity response can therefore be online and idle, and
    a 401 can be reachable but have ``auth_required=True``.
    """

    provider: str
    online: bool = False
    busy: Optional[bool] = None
    auth_required: bool = False
    prefill_live: Optional[float] = None
    decode_live: Optional[float] = None
    instance_id: Optional[str] = None
    error: Optional[str] = None

    @classmethod
    def unknown(cls, provider: str) -> "ProviderSnapshot":
        return cls(provider=provider, error="unknown")

    @classmethod
    def failure(cls, provider: str, error: str, *, auth: bool = False) -> "ProviderSnapshot":
        return cls(
            provider=provider,
            online=auth,
            busy=None,
            auth_required=auth,
            error=error,
        )


class ProviderTracker:
    """Independent display history for one provider.

    Each provider has its own deques.  A non-None instance change clears that
    provider's history; an outage appends a gap instead of joining samples
    across restarts.
    """

    def __init__(self, provider: str) -> None:
        self.provider = provider
        self.snapshot = ProviderSnapshot.unknown(provider)
        self.prefill_history = deque(maxlen=HISTORY)
        self.decode_history = deque(maxlen=HISTORY)
        self._instance_id: Optional[str] = None

    def update(self, snapshot: ProviderSnapshot) -> ProviderSnapshot:
        if (
            snapshot.instance_id is not None
            and snapshot.instance_id != self._instance_id
        ):
            self.prefill_history.clear()
            self.decode_history.clear()
            self._instance_id = snapshot.instance_id
        # A missing instance ID is unknown, not a reason to forget the last
        # known boot identity.  This keeps outage gaps contiguous.
        self.prefill_history.append(
            snapshot.prefill_live if snapshot.prefill_live is not None else 0.0
        )
        self.decode_history.append(
            snapshot.decode_live if snapshot.decode_live is not None else 0.0
        )
        self.snapshot = snapshot
        return snapshot

    def reset(self) -> None:
        self.prefill_history.clear()
        self.decode_history.clear()
        self._instance_id = None
        self.snapshot = ProviderSnapshot.unknown(self.provider)


def parse_number(value) -> Optional[float]:
    """Return a finite float, or None for missing/invalid numeric values."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def parse_count(value) -> Optional[int]:
    number = parse_number(value)
    return None if number is None else int(number)


def _parse_base_url(raw: str) -> urllib.parse.SplitResult:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("URL must be a non-empty string")
    value = raw.strip()
    if any(char.isspace() for char in value):
        raise ValueError("URL must not contain whitespace")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL must use http or https")
    if not parsed.hostname:
        raise ValueError("URL must include a host")
    if "@" in parsed.netloc or parsed.username is not None or parsed.password is not None:
        raise ValueError("URL must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("URL must not contain a query or fragment")
    return parsed


def valid_provider_url(raw, provider: Optional[str] = None) -> bool:
    """Pure validation for a persisted/provider-supplied base URL.

    Paths are allowed because a reverse-proxy prefix or Strata's API-base
    form (``.../v1``) is useful.  Query strings, fragments, and embedded
    credentials are rejected for every provider.
    """
    try:
        _parse_base_url(raw)
    except (TypeError, ValueError):
        return False
    return True


def normalized_base_url(raw: str) -> str:
    parsed = _parse_base_url(raw)
    # Keep an explicit path prefix, but remove only trailing slash(es).
    value = raw.strip().rstrip("/")
    if not value:
        raise ValueError("URL must include a host")
    # urlsplit validates the original; reconstructing from the original avoids
    # accidentally dropping a reverse-proxy path.
    return value


def join_endpoint(base_url: str, endpoint: str) -> str:
    """Append a read-only endpoint without discarding a base path prefix."""
    base = normalized_base_url(base_url)
    return base + "/" + endpoint.lstrip("/")


def strata_telemetry_url(base_url: str) -> str:
    """Return the telemetry URL for standard roots and API-base URLs.

    Standard Strata roots use ``/v1/telemetry``.  If the configured base
    already ends in ``/v1`` (the supplied hosted interface), append only
    ``/telemetry``.  This avoids the ambiguous ``/v1/v1/telemetry`` result.
    """
    parsed = _parse_base_url(base_url)
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        return join_endpoint(base_url, "/telemetry")
    return join_endpoint(base_url, "/v1/telemetry")


def is_loopback_host(hostname: Optional[str]) -> bool:
    if not hostname:
        return False
    host = hostname.strip("[]").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")


def remote_plain_http(url: str) -> bool:
    parsed = _parse_base_url(url)
    return parsed.scheme == "http" and not is_loopback_host(parsed.hostname)
