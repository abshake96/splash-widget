"""Unit tests for port discovery (records in tmp dirs; probing faked or real)."""

import http.server
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from splash_widget import discovery
from splash_widget.discovery import DEFAULT_PORT, _port_from_record, discover_ports


def touch_record(directory: Path, port: int, mtime: float) -> Path:
    path = directory / f"serve-{port}.json"
    path.write_text("{}")
    os.utime(path, (mtime, mtime))
    return path


class _AlivePatcher:
    """Swap discovery._is_alive for the duration of one test."""

    def __init__(self, tc: unittest.TestCase, alive) -> None:
        self.tc = tc
        self.alive = alive

    def __enter__(self):
        self.original = discovery._is_alive
        discovery._is_alive = self.alive
        return self.alive

    def __exit__(self, *exc):
        discovery._is_alive = self.original


class PortFromRecordTests(unittest.TestCase):
    def test_valid_records(self):
        self.assertEqual(_port_from_record(Path("serve-8002.json")), 8002)
        self.assertEqual(_port_from_record(Path("/x/y/serve-1234.json")), 1234)

    def test_garbage_stems_return_none(self):
        self.assertIsNone(_port_from_record(Path("serve-.json")))
        self.assertIsNone(_port_from_record(Path("serve-abc.json")))
        self.assertIsNone(_port_from_record(Path("serve-80x2.json")))
        self.assertIsNone(_port_from_record(Path("notes.json")))
        self.assertIsNone(_port_from_record(Path("serve-8002.json.bak")))


class DiscoverPortsTests(unittest.TestCase):
    def test_mtime_ordering_and_stale_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            touch_record(d, 8001, mtime=100.0)  # oldest, dead
            touch_record(d, 8003, mtime=300.0)  # newest, live
            touch_record(d, 8002, mtime=200.0)  # middle, dead
            with _AlivePatcher(self, lambda port: port == 8003):
                self.assertEqual(discover_ports(runtime_dir=d), [8003])

    def test_multiple_live_ports_sorted_by_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            touch_record(d, 8001, mtime=100.0)
            touch_record(d, 8002, mtime=300.0)
            touch_record(d, 8003, mtime=200.0)
            with _AlivePatcher(self, lambda port: True):
                self.assertEqual(discover_ports(runtime_dir=d), [8002, 8003, 8001])

    def test_garbage_records_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            touch_record(d, 8002, mtime=100.0)
            (d / "serve-abc.json").write_text("{}")
            (d / "notes.json").write_text("{}")
            with _AlivePatcher(self, lambda port: True):
                self.assertEqual(discover_ports(runtime_dir=d), [8002])

    def test_fallback_to_default_port_when_nothing_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            touch_record(d, 8001, mtime=100.0)
            touch_record(d, 8002, mtime=200.0)
            with _AlivePatcher(self, lambda port: False):
                self.assertEqual(discover_ports(runtime_dir=d), [DEFAULT_PORT])

    def test_fallback_to_default_port_when_dir_missing(self):
        missing = Path("/nonexistent/splash/runtime/dir")
        self.assertEqual(discover_ports(runtime_dir=missing), [DEFAULT_PORT])


class RealProbeTests(unittest.TestCase):
    """Honest end-to-end check: a real HTTP server answers, dead ports don't."""

    def test_live_server_wins_over_dead_record(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/status":
                    body = b'{"ready": true, "metrics": {}}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *args):  # keep test output quiet
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        live_port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        # A port that was bound once and released (connection refused == dead).
        dead = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        dead.bind(("127.0.0.1", 0))
        dead_port = dead.getsockname()[1]
        dead.close()

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            touch_record(d, dead_port, mtime=200.0)  # stale record, newest
            touch_record(d, live_port, mtime=100.0)  # older but actually alive
            ports = discover_ports(runtime_dir=d)

        self.assertEqual(ports, [live_port])


if __name__ == "__main__":
    unittest.main()
