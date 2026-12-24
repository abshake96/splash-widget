"""Unit tests for the metric pipeline (no UI, no server needed)."""

import unittest

from splash_widget.client import parse_status
from splash_widget.glyph import format_tps, format_tps_unit
from splash_widget.rates import RateTracker

STATUS_SAMPLE = {
    "metrics": {
        "prefill_input_tokens": 1000,
        "prefill_wall_ms": 1000.0,
        "decode_output_tokens": 200,
        "decode_wall_ms": 2000.0,
        "current_prefill_batch": {"valid": True, "tokens_per_second": 1500.0},
        "current_decode_batch": {"valid": True, "tokens_per_second": 90.0},
    },
}


class ParseStatusTests(unittest.TestCase):
    def test_full_sample(self):
        s = parse_status(STATUS_SAMPLE)
        self.assertEqual(s.metrics.prefill_input_tokens, 1000)
        self.assertEqual(s.metrics.decode_output_tokens, 200)
        self.assertTrue(s.metrics.current_prefill_batch.valid)
        self.assertEqual(s.metrics.current_prefill_batch.tokens_per_second, 1500.0)
        self.assertTrue(s.metrics.current_decode_batch.valid)
        self.assertEqual(s.metrics.current_decode_batch.tokens_per_second, 90.0)

    def test_missing_blocks(self):
        s = parse_status({})
        self.assertIsNone(s.metrics.prefill_input_tokens)
        self.assertIsNone(s.metrics.decode_wall_ms)

    def test_active_phases_distinguish_idle_and_active_metrics(self):
        decode_only = parse_status({
            **STATUS_SAMPLE,
            "active_requests": [{"phase": "decode"}],
        })
        self.assertFalse(decode_only.prefill_active)
        self.assertTrue(decode_only.decode_active)

        empty = parse_status({**STATUS_SAMPLE, "active_requests": []})
        self.assertFalse(empty.prefill_active)
        self.assertFalse(empty.decode_active)

        unknown = parse_status({**STATUS_SAMPLE, "active_requests": [{"phase": "other"}]})
        self.assertIsNone(unknown.prefill_active)
        self.assertIsNone(unknown.decode_active)

        decode_with_queued = parse_status({
            **STATUS_SAMPLE,
            "active_requests": [{"phase": "decode"}, {"phase": "queued"}],
        })
        self.assertFalse(decode_with_queued.prefill_active)
        self.assertTrue(decode_with_queued.decode_active)

        queued_only = parse_status({
            **STATUS_SAMPLE,
            "active_requests": [{"phase": "queued"}, {"phase": "waiting_prefix"}],
        })
        self.assertFalse(queued_only.prefill_active)
        self.assertFalse(queued_only.decode_active)


class RateTrackerTests(unittest.TestCase):
    def test_windowed_rates_from_deltas(self):
        tracker = RateTracker()
        s1 = parse_status(STATUS_SAMPLE)
        tracker.update(s1)  # first tick: no deltas yet

        sample2 = dict(STATUS_SAMPLE)
        sample2["metrics"] = dict(STATUS_SAMPLE["metrics"])
        sample2["metrics"]["prefill_input_tokens"] = 1500   # +500 tokens
        sample2["metrics"]["prefill_wall_ms"] = 1500.0      # +0.5 s -> 1000 tok/s
        sample2["metrics"]["decode_output_tokens"] = 260    # +60 tokens
        sample2["metrics"]["decode_wall_ms"] = 4000.0       # +2 s -> 30 tok/s
        rates = tracker.update(parse_status(sample2))

        self.assertAlmostEqual(rates.prefill_live, 1000.0, places=3)
        self.assertAlmostEqual(rates.decode_live, 30.0, places=3)

    def test_idle_zero_delta_shows_zero_not_stale_batch(self):
        tracker = RateTracker()
        tracker.update(parse_status(STATUS_SAMPLE))
        # Identical counters (server idle): deltas are zero -> rates must be
        # 0.0 (idle), NOT the stale current_*_batch values.
        rates = tracker.update(parse_status(STATUS_SAMPLE))
        self.assertEqual(rates.prefill_live, 0.0)
        self.assertEqual(rates.decode_live, 0.0)

    def test_counter_reset_goes_unknown(self):
        tracker = RateTracker()
        tracker.update(parse_status(STATUS_SAMPLE))
        sample2 = dict(STATUS_SAMPLE)
        sample2["metrics"] = dict(STATUS_SAMPLE["metrics"])
        sample2["metrics"]["decode_output_tokens"] = 10  # went backwards
        sample2["metrics"]["decode_wall_ms"] = 2100.0
        rates = tracker.update(parse_status(sample2))
        # decode delta negative -> falls back to current batch
        self.assertEqual(rates.decode_live, 90.0)

    def test_no_metrics_rolls_zero_history(self):
        tracker = RateTracker()
        rates = tracker.update(parse_status({}))
        self.assertEqual(list(tracker.decode_history), [0.0])

    def test_inactive_prefill_is_zero_while_decode_continues(self):
        tracker = RateTracker()
        first = parse_status({
            **STATUS_SAMPLE,
            "active_requests": [{"phase": "decode"}],
        })
        tracker.update(first)
        sample2 = dict(STATUS_SAMPLE)
        sample2["active_requests"] = [{"phase": "decode"}]
        sample2["metrics"] = dict(STATUS_SAMPLE["metrics"])
        sample2["metrics"]["decode_output_tokens"] = 260
        sample2["metrics"]["decode_wall_ms"] = 4000.0
        rates = tracker.update(parse_status(sample2))
        self.assertEqual(rates.prefill_live, 0.0)
        self.assertAlmostEqual(rates.decode_live, 30.0, places=3)

    def test_no_active_requests_overrides_stale_batch_rates(self):
        tracker = RateTracker()
        rates = tracker.update(parse_status({
            **STATUS_SAMPLE,
            "active_requests": [],
        }))
        self.assertEqual(rates.prefill_live, 0.0)
        self.assertEqual(rates.decode_live, 0.0)

    def test_queued_rows_do_not_preserve_stale_prefill_rate(self):
        tracker = RateTracker()
        rates = tracker.update(parse_status({
            **STATUS_SAMPLE,
            "active_requests": [{"phase": "decode"}, {"phase": "queued"}],
        }))
        self.assertEqual(rates.prefill_live, 0.0)
        self.assertEqual(rates.decode_live, 90.0)

        queued_only = RateTracker()
        rates = queued_only.update(parse_status({
            **STATUS_SAMPLE,
            "active_requests": [{"phase": "queued"}],
        }))
        self.assertEqual(rates.prefill_live, 0.0)
        self.assertEqual(rates.decode_live, 0.0)


class GlyphTests(unittest.TestCase):
    def test_format_tps(self):
        self.assertEqual(format_tps(None), "–")
        self.assertEqual(format_tps(0), "0")
        self.assertEqual(format_tps(131), "131")
        self.assertEqual(format_tps(1618), "1,618")
        self.assertEqual(format_tps(12345), "12.3k")
        self.assertEqual(format_tps(1_000_000), "1.0M")
        self.assertEqual(format_tps(1_000_000_000), "1.0B")
        self.assertEqual(format_tps(1_000_000_000_000), "1.0e+12")

    def test_format_tps_unit(self):
        self.assertEqual(format_tps_unit(None), "–")
        self.assertEqual(format_tps_unit(0), "0tk/s")
        self.assertEqual(format_tps_unit(131), "131tk/s")
        self.assertEqual(format_tps_unit(12345), "12.3ktk/s")


if __name__ == "__main__":
    unittest.main()
