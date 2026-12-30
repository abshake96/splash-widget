"""Pure multi-provider tests: no AppKit rendering and no real servers."""

import unittest
from unittest import mock

from splash_widget.client import parse_status
from splash_widget.glyph import (
    GLYPH_VALUE_PROBES,
    provider_glyph_compact_text,
    provider_glyph_marker,
    provider_glyph_signature,
    provider_glyph_text,
)
from splash_widget.provider_client import (
    FetchError,
    OMLXAdapter,
    SplashAdapter,
    StrataAdapter,
    parse_omlx_activity,
    parse_omlx_status,
    strata_snapshot,
)
from splash_widget.providers import (
    PROVIDER_COLORS,
    PROVIDER_ORDER,
    ProviderConfig,
    ProviderSnapshot,
    ProviderTracker,
    join_endpoint,
    parse_count,
    parse_number,
    strata_telemetry_url,
    valid_provider_url,
)


class SharedParsingTests(unittest.TestCase):
    def test_finite_numbers_and_counts(self):
        self.assertEqual(parse_number(1.5), 1.5)
        self.assertEqual(parse_count(2.9), 2)
        self.assertIsNone(parse_number(True))
        self.assertIsNone(parse_number(float("nan")))
        self.assertIsNone(parse_count("2"))

    def test_provider_color_metadata_covers_every_provider(self):
        self.assertEqual(set(PROVIDER_COLORS), set(PROVIDER_ORDER))


class ProviderURLTests(unittest.TestCase):
    def test_standard_strata_root(self):
        self.assertEqual(
            strata_telemetry_url("http://127.0.0.1:8000"),
            "http://127.0.0.1:8000/v1/telemetry",
        )

    def test_api_base_does_not_double_v1(self):
        self.assertEqual(
            strata_telemetry_url("http://192.0.2.10:8080/v1"),
            "http://192.0.2.10:8080/v1/telemetry",
        )

    def test_endpoint_join_preserves_prefix(self):
        self.assertEqual(
            join_endpoint("http://localhost:8000/prefix/", "/api/status"),
            "http://localhost:8000/prefix/api/status",
        )

    def test_rejects_credentials_query_fragment_and_bad_scheme(self):
        for value in (
            "http://user:pass@localhost:8000",
            "http://localhost:8000?x=1",
            "http://localhost:8000#fragment",
            "ftp://localhost:8000",
            "not a url",
            "http://local host:8000",
        ):
            self.assertFalse(valid_provider_url(value))

    def test_accepts_remote_http_but_credentials_are_not_allowed(self):
        self.assertTrue(valid_provider_url("http://192.0.2.10:8080/v1"))


class SplashProviderTests(unittest.TestCase):
    def test_active_requests_drive_busy_and_empty_list_drives_idle(self):
        data = {
            "metrics": {},
            "active_requests": [{"id": "request-1"}],
        }
        status = parse_status(data)
        self.assertEqual(status.active_request_count, 1)

        empty = parse_status({"metrics": {}, "active_requests": []})
        self.assertEqual(empty.active_request_count, 0)

        missing = parse_status({"metrics": {}})
        self.assertIsNone(missing.active_request_count)

    def test_adapter_preserves_online_busy_and_rates(self):
        data = {
            "metrics": {
                "prefill_input_tokens": 100,
                "prefill_wall_ms": 1000,
                "decode_output_tokens": 20,
                "decode_wall_ms": 2000,
                "current_prefill_batch": {"valid": True, "tokens_per_second": 10},
                "current_decode_batch": {"valid": True, "tokens_per_second": 5},
            },
            "active_requests": [{"id": "request-1"}],
        }
        adapter = SplashAdapter()
        config = ProviderConfig("splash", "http://127.0.0.1:8002")
        with mock.patch("splash_widget.provider_client.request_json", return_value=data):
            snapshot = adapter.fetch(config)
        self.assertTrue(snapshot.online)
        self.assertTrue(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 10)
        self.assertEqual(snapshot.decode_live, 5)

    def test_remote_http_never_sends_a_key(self):
        config = ProviderConfig(
            "strata", "http://192.0.2.10:8080/v1", api_key="not-a-real-key"
        )
        with mock.patch("splash_widget.provider_client.request_json") as request:
            snapshot = StrataAdapter().fetch(config)
        request.assert_not_called()
        self.assertEqual(snapshot.error, "insecure_transport")


class OMLXProviderTests(unittest.TestCase):
    def test_activity_aggregates_all_models_and_clamps_negative_rates(self):
        data = {
            "active_models": {
                "models": [
                    {
                        "prefilling": [{"speed": 480.2}, {"speed": -4}],
                        "generating": [{"tokens_per_second": 41.7}],
                    },
                    {
                        "prefilling": [{"speed": 20}],
                        "generating": [
                            {"tokens_per_second": 8.3},
                            {"tokens_per_second": None},
                        ],
                    },
                ]
            }
        }
        activity = parse_omlx_activity(data)
        self.assertAlmostEqual(activity.prefill_live, 500.2)
        self.assertAlmostEqual(activity.decode_live, 50.0)

    def test_empty_activity_is_zero_but_missing_rows_are_unknown(self):
        empty = parse_omlx_activity({"active_models": {"models": []}})
        self.assertEqual(empty.prefill_live, 0.0)
        self.assertEqual(empty.decode_live, 0.0)

        missing = parse_omlx_activity(
            {"active_models": {"models": [{"prefilling": [{}], "generating": [{}]}]}}
        )
        self.assertIsNone(missing.prefill_live)
        self.assertIsNone(missing.decode_live)

    def test_status_and_activity_produce_online_busy_snapshot(self):
        status = {
            "status": "ok",
            "active_requests": 2,
            "waiting_requests": 1,
        }
        activity = {
            "active_models": {
                "models": [
                    {"prefilling": [{"speed": 12}], "generating": [{"tokens_per_second": 7}]}
                ]
            }
        }
        adapter = OMLXAdapter()
        config = ProviderConfig("omlx", "http://127.0.0.1:8000")
        with mock.patch(
            "splash_widget.provider_client.request_json",
            side_effect=[status, activity],
        ):
            snapshot = adapter.fetch(config)
        self.assertTrue(snapshot.online)
        self.assertTrue(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 12)
        self.assertEqual(snapshot.decode_live, 7)

    def test_admin_login_retries_activity_after_401(self):
        status = {"status": "ok", "active_requests": 0, "waiting_requests": 0}
        activity = {"active_models": {"models": []}}
        adapter = OMLXAdapter()
        config = ProviderConfig("omlx", "http://127.0.0.1:8000", api_key="fake")
        with mock.patch(
            "splash_widget.provider_client.request_json",
            side_effect=[status, FetchError("auth_required", 401), {}, activity],
        ) as request:
            snapshot = adapter.fetch(config)
        self.assertEqual(request.call_count, 4)
        self.assertTrue(snapshot.online)
        self.assertFalse(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 0.0)
        self.assertFalse(snapshot.auth_required)


class StrataProviderTests(unittest.TestCase):
    def test_schema_v1_rates_busy_instance(self):
        data = {
            "schema_version": 1,
            "instance": {"id": "boot-a"},
            "work": {
                "active": 2,
                "slots": [{"state": "reading"}, {"state": "decoding"}],
            },
            "rates": {"prefill_tok_s": 12.5, "answer_tok_s": 34.0},
        }
        snapshot = strata_snapshot(data)
        self.assertTrue(snapshot.online)
        self.assertTrue(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 12.5)
        self.assertEqual(snapshot.decode_live, 34.0)
        self.assertEqual(snapshot.instance_id, "boot-a")

    def test_zero_active_and_idle_slots_are_idle_not_unknown(self):
        data = {
            "schema_version": 1,
            "work": {"active": 0, "slots": [{"state": "idle"}]},
            "rates": {},
        }
        snapshot = strata_snapshot(data)
        self.assertFalse(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 0.0)
        self.assertEqual(snapshot.decode_live, 0.0)

    def test_decode_only_slots_zero_completed_prefill(self):
        data = {
            "schema_version": 1,
            "work": {"active": 1, "slots": [{"state": "decoding"}]},
            "rates": {"prefill_tok_s": 99, "answer_tok_s": 34},
        }
        snapshot = strata_snapshot(data)
        self.assertTrue(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 0.0)
        self.assertEqual(snapshot.decode_live, 34.0)

    def test_solo_decode_progress_zeroes_stale_prefill(self):
        data = {
            "schema_version": 1,
            "work": {
                "active": 1,
                "slots": [],
                "requests": [{
                    "state": "reading",
                    "first_engine_token_s": 1.25,
                    "generated": 4,
                }],
            },
            "rates": {"prefill_tok_s": 99, "answer_tok_s": 34},
        }
        snapshot = strata_snapshot(data)
        self.assertTrue(snapshot.busy)
        self.assertEqual(snapshot.prefill_live, 0.0)
        self.assertEqual(snapshot.decode_live, 34.0)

    def test_prefill_mean_alias_is_supported(self):
        data = {
            "schema_version": 1,
            "work": {
                "active": 1,
                "requests": [{"state": "reading"}, {"state": "generating"}],
            },
            "rates": {"prefill_tok_s_mean": 18, "answer_tok_s": 42},
        }
        snapshot = strata_snapshot(data)
        self.assertEqual(snapshot.prefill_live, 18.0)
        self.assertEqual(snapshot.decode_live, 42.0)

    def test_schema_mismatch_is_an_error_not_a_rate(self):
        with self.assertRaises(ValueError):
            strata_snapshot({"schema_version": 2})
        config = ProviderConfig("strata", "http://127.0.0.1:8000")
        with mock.patch(
            "splash_widget.provider_client.request_json",
            return_value={"schema_version": 2},
        ):
            snapshot = StrataAdapter().fetch(config)
        self.assertEqual(snapshot.error, "unsupported_schema")
        self.assertFalse(snapshot.online)

    def test_bearer_401_can_retry_with_x_api_key(self):
        data = {"schema_version": 1, "rates": {"answer_tok_s": 4}}
        config = ProviderConfig(
            "strata", "http://127.0.0.1:8000", api_key="fake"
        )
        with mock.patch(
            "splash_widget.provider_client.request_json",
            side_effect=[FetchError("auth_required", 401), data],
        ) as request:
            snapshot = StrataAdapter().fetch(config)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(snapshot.decode_live, 4)
        self.assertEqual(
            request.call_args_list[1].kwargs["headers"], {"x-api-key": "fake"}
        )


class ProviderHistoryTests(unittest.TestCase):
    def test_auth_failure_is_reachable_but_not_authorized(self):
        snapshot = ProviderSnapshot.failure("strata", "auth_required", auth=True)
        self.assertTrue(snapshot.online)
        self.assertTrue(snapshot.auth_required)
        self.assertIsNone(snapshot.busy)

    def test_histories_are_independent_and_instance_change_resets_only_one(self):
        first = ProviderTracker("splash")
        second = ProviderTracker("omlx")
        first.update(
            ProviderSnapshot("splash", online=True, prefill_live=1, instance_id="a")
        )
        second.update(
            ProviderSnapshot("omlx", online=True, prefill_live=2, instance_id="a")
        )
        first.update(
            ProviderSnapshot("splash", online=True, prefill_live=3, instance_id="b")
        )
        self.assertEqual(list(first.prefill_history), [3.0])
        self.assertEqual(list(second.prefill_history), [2.0])

    def test_missing_instance_does_not_forget_previous_identity(self):
        tracker = ProviderTracker("strata")
        tracker.update(
            ProviderSnapshot("strata", online=True, prefill_live=1, instance_id="a")
        )
        tracker.update(ProviderSnapshot("strata", online=False, prefill_live=None))
        tracker.update(
            ProviderSnapshot("strata", online=True, prefill_live=2, instance_id="a")
        )
        self.assertEqual(list(tracker.prefill_history), [1.0, 0.0, 2.0])


class ProviderGlyphPureTests(unittest.TestCase):
    def test_value_probes_use_supported_digit_limits(self):
        # Four prefill digits include the thousands separator; decode is
        # capped at three digits. The renderer shares the larger fixed cell.
        self.assertEqual(GLYPH_VALUE_PROBES, ("9,999", "999"))

    def test_text_order_and_unknown_values(self):
        states = {
            "splash": ProviderSnapshot("splash", online=True, prefill_live=1618, decode_live=131),
            "omlx": ProviderSnapshot("omlx", online=True, prefill_live=512, decode_live=43),
            "strata": ProviderSnapshot("strata", online=False),
        }
        self.assertEqual(
            provider_glyph_text(states),
            (("SP", "1,618tk/s", "131tk/s"), ("OM", "512tk/s", "43tk/s"), ("ST", "–", "–")),
        )

    def test_compact_text_omits_units_for_menu_bar_width(self):
        states = {
            "splash": ProviderSnapshot("splash", online=True, prefill_live=1618, decode_live=131),
            "omlx": ProviderSnapshot("omlx", online=True, prefill_live=512, decode_live=43),
            "strata": ProviderSnapshot("strata", online=False),
        }
        self.assertEqual(
            provider_glyph_compact_text(states),
            (("SP", "1,618", "131"), ("OM", "512", "43"), ("ST", "–", "–")),
        )

    def test_state_markers_distinguish_online_busy_offline_and_auth(self):
        self.assertEqual(provider_glyph_marker(ProviderSnapshot("splash", online=True, busy=True)), "*")
        self.assertEqual(provider_glyph_marker(ProviderSnapshot("splash", online=True, busy=False)), "")
        self.assertEqual(provider_glyph_marker(ProviderSnapshot("splash", online=True, busy=None)), "?")
        self.assertEqual(provider_glyph_marker(ProviderSnapshot("splash", online=False)), "-")
        self.assertEqual(provider_glyph_marker(ProviderSnapshot("splash", online=False, auth_required=True)), "!")

    def test_signature_includes_busy_and_auth_not_just_numbers(self):
        states = {
            name: ProviderSnapshot(name, online=True, prefill_live=1, decode_live=2)
            for name in ("splash", "omlx", "strata")
        }
        before = provider_glyph_signature(states)
        states["splash"].busy = True
        states["omlx"].auth_required = True
        after = provider_glyph_signature(states)
        self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
