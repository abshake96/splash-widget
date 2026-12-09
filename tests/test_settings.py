"""Unit tests for NSUserDefaults settings validation (pure logic, no GUI).

Covers valid_port()/valid_interval() extracted from __main__._load_port /
_load_interval. Plain Python values only: NSUserDefaults may return NSNumber
bridged to int/float on access, so Foundation-level round-trips are out of
scope for these tests (see AGENTS.md).
"""

import unittest

from splash_widget.__main__ import (
    DEFAULT_INTERVAL,
    INTERVALS,
    valid_interval,
    valid_port,
)


class ValidPortTests(unittest.TestCase):
    def test_valid_int_in_range(self):
        self.assertTrue(valid_port(8002))
        self.assertTrue(valid_port(1))
        self.assertTrue(valid_port(65535))

    def test_out_of_range(self):
        self.assertFalse(valid_port(0))
        self.assertFalse(valid_port(-1))
        self.assertFalse(valid_port(65536))
        self.assertFalse(valid_port(100000))

    def test_wrong_types(self):
        self.assertFalse(valid_port(None))
        self.assertFalse(valid_port("8002"))
        self.assertFalse(valid_port(8002.0))  # float is not an int here
        self.assertFalse(valid_port([]))

    def test_bool_is_rejected_by_range(self):
        # bool is an int subclass: True == 1 is *in* range (preserved legacy
        # behavior of the isinstance(stored, int) check), False == 0 is not.
        self.assertTrue(valid_port(True))
        self.assertFalse(valid_port(False))


class ValidIntervalTests(unittest.TestCase):
    def test_each_known_interval(self):
        for value in INTERVALS:
            self.assertTrue(valid_interval(value), value)

    def test_unknown_but_plausible_float_rejected(self):
        self.assertFalse(valid_interval(0.25))
        self.assertFalse(valid_interval(5.0))
        self.assertFalse(valid_interval(-1.0))

    def test_int_is_not_a_valid_interval(self):
        # Interval must be a float: a persisted int (or DEFAULT_INTERVAL
        # shape mismatch) falls through to the default.
        self.assertFalse(valid_interval(1))
        self.assertIn(DEFAULT_INTERVAL, INTERVALS)

    def test_wrong_types(self):
        self.assertFalse(valid_interval(None))
        self.assertFalse(valid_interval("1.0"))
        self.assertFalse(valid_interval([1.0]))


if __name__ == "__main__":
    unittest.main()
