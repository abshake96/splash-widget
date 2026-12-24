"""User-editable environment configuration for splash-widget.

The file is intentionally outside the repository.  The widget creates a
secret-free template, while the user may edit it in a text editor.  API keys
can be referenced as ${ENV_VAR_NAME}; direct values are never logged or
written by the widget.
"""

from __future__ import annotations

import os
import select
import threading
from pathlib import Path
from typing import Iterable, Optional

DEFAULT_CONFIG_PATH = (
    Path.home() / "Library" / "Application Support" / "splash-widget" / "config.env"
)
DEFAULT_CONFIG_TEXT = """# splash-widget configuration
# Edit and save; saved changes are reloaded automatically.
SPLASH_WIDGET_SPLASH_URL=http://127.0.0.1:8002
SPLASH_WIDGET_OMLX_URL=http://127.0.0.1:8000
SPLASH_WIDGET_STRATA_URL=http://127.0.0.1:8080
SPLASH_WIDGET_REFRESH_INTERVAL=1
# API keys: uncomment one per provider and set its value here.
# SPLASH_WIDGET_SPLASH_API_KEY=
# SPLASH_WIDGET_OMLX_API_KEY=
# SPLASH_WIDGET_STRATA_API_KEY=
# ${ENV_VAR_NAME} references are also supported.
"""


def ensure_config_file(path: Path, content: str = DEFAULT_CONFIG_TEXT) -> Path:
    """Create a private config file without overwriting user edits."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
        except FileExistsError:
            pass
    else:
        try:
            path.chmod(0o600)
        except OSError:
            pass
    return path


def parse_env(text: str, allowed_keys: Iterable[str]) -> dict:
    """Parse KEY=VALUE lines, ignoring comments and unrelated variables."""
    allowed = set(allowed_keys)
    values = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in allowed:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("\"", "'"):
            value = value[1:-1]
        values[key] = value
    return values


def read_env_file(path: Path, allowed_keys: Iterable[str]) -> dict:
    return parse_env(Path(path).read_text(encoding="utf-8"), allowed_keys)


def file_signature(path: Path) -> tuple[int, int]:
    stat = Path(path).stat()
    return stat.st_mtime_ns, stat.st_size


class ConfigWatcher:
    """Watch one config file with kqueue and signal the main-thread drainer.

    The watcher only sets an event; it never touches AppKit or reads secrets.
    Editors that save by rename are reopened on the next event.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.changed = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._fd = None
        self._kq = None

    def start(self) -> None:
        self._open()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="splash-config-watcher"
        )
        self._thread.start()

    def _open(self) -> None:
        fd = os.open(self.path, os.O_RDONLY)
        try:
            kq = select.kqueue()
            kq.control(
                [
                    select.kevent(
                        fd,
                        select.KQ_FILTER_VNODE,
                        select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                        select.KQ_NOTE_WRITE
                        | select.KQ_NOTE_RENAME
                        | select.KQ_NOTE_ATTRIB
                        | select.KQ_NOTE_DELETE
                        | select.KQ_NOTE_REVOKE,
                    )
                ],
                0,
                0,
            )
        except Exception:
            os.close(fd)
            raise
        self._fd = fd
        self._kq = kq

    def _close(self) -> None:
        if self._kq is not None:
            self._kq.close()
            self._kq = None
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._kq is None:
                try:
                    self._open()
                except OSError:
                    self._stop.wait(0.2)
                    continue
            try:
                events = self._kq.control([], 1, 0.5)
            except (OSError, ValueError):
                self._stop.wait(0.2)
                continue
            if not events:
                continue
            self.changed.set()
            replaced = (
                select.KQ_NOTE_RENAME
                | select.KQ_NOTE_DELETE
                | select.KQ_NOTE_REVOKE
            )
            if any(event.fflags & replaced for event in events):
                self._close()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float = 2.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        self._close()


def resolve_env_reference(value: str, environ: Optional[dict] = None) -> Optional[str]:
    """Resolve ${ENV_VAR_NAME}; ordinary values are returned unchanged."""
    if value.startswith("${") and value.endswith("}"):
        name = value[2:-1].strip()
        source = os.environ if environ is None else environ
        return source.get(name)
    return value
