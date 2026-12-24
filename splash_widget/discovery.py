"""Find the port(s) a Splash server is actually listening on."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .provider_client import FetchError, request_json

RUNTIME_DIR = Path.home() / "Library" / "Application Support" / "Splash" / "runtime"
DEFAULT_PORT = 8002
_PROBE_TIMEOUT = 0.5


def _port_from_record(path: Path) -> Optional[int]:
    try:
        return int(path.stem.removeprefix("serve-"))
    except ValueError:
        return None


def _is_alive(port: int) -> bool:
    """True if GET /status on this port answers (record may be stale)."""
    try:
        request_json(
            f"http://127.0.0.1:{port}/status", timeout=_PROBE_TIMEOUT
        )
    except FetchError:
        return False
    return True


def discover_ports(runtime_dir: Optional[Path] = None) -> list[int]:
    """Ports of live Splash servers, most-recently-modified record first.

    Splash leaves stale serve-<port>.json records behind when a server crashes,
    so we probe each candidate's /status before trusting it. Falls back to
    [DEFAULT_PORT] when nothing answers.
    """
    directory = runtime_dir or RUNTIME_DIR
    candidates: list[tuple[float, int]] = []
    if directory.is_dir():
        for path in directory.glob("serve-*.json"):
            port = _port_from_record(path)
            if port is None:
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            candidates.append((mtime, port))

    # Newest record first; keep only ports that actually answer.
    candidates.sort(reverse=True)
    live = [port for _, port in candidates if _is_alive(port)]
    return live or [DEFAULT_PORT]