"""Local-only HTTP contract tests; no external server is contacted."""

import http.server
import json
import threading
import unittest

from splash_widget.provider_client import FetchError, StrataAdapter, request_json
from splash_widget.providers import ProviderConfig


class LocalHTTPTests(unittest.TestCase):
    def setUp(self):
        self.final_calls = []
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/final")
                    self.end_headers()
                    return
                if self.path == "/final":
                    test.final_calls.append(self.path)
                    body = b"{}"
                elif self.path == "/unauthorized":
                    self.send_response(401)
                    self.end_headers()
                    return
                elif self.path == "/large":
                    body = b" " * 128
                elif self.path == "/v1/telemetry":
                    body = json.dumps({
                        "schema_version": 1,
                        "instance": {"id": "local-boot"},
                        "work": {"active": 1, "waiting": 0},
                        "rates": {"prefill_tok_s": 8, "answer_tok_s": 9},
                    }).encode()
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        def stop_server():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)

        self.addCleanup(stop_server)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def test_redirect_is_not_followed(self):
        with self.assertRaises(FetchError) as raised:
            request_json(self.base + "/redirect")
        self.assertEqual(raised.exception.kind, "http_error")
        self.assertEqual(raised.exception.status, 302)
        self.assertEqual(self.final_calls, [])

    def test_401_is_auth_required(self):
        with self.assertRaises(FetchError) as raised:
            request_json(self.base + "/unauthorized")
        self.assertEqual(raised.exception.kind, "auth_required")
        self.assertEqual(raised.exception.status, 401)

    def test_response_size_is_bounded(self):
        with self.assertRaises(FetchError) as raised:
            request_json(self.base + "/large", max_bytes=32)
        self.assertEqual(raised.exception.kind, "response_too_large")

    def test_strata_adapter_uses_standard_v1_telemetry_url(self):
        config = ProviderConfig("strata", self.base)
        snapshot = StrataAdapter().fetch(config)
        self.assertTrue(snapshot.online)
        self.assertTrue(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 8)
        self.assertEqual(snapshot.decode_live, 9)
        self.assertEqual(snapshot.instance_id, "local-boot")


if __name__ == "__main__":
    unittest.main()
