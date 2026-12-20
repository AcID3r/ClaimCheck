import unittest
from unittest.mock import patch

from monitoring import CheckMonitor


class MonitorTests(unittest.TestCase):
    def test_volume_threshold_exact_rate_and_expiry(self):
        stats = CheckMonitor()
        with patch("monitoring.monotonic", return_value=0):
            for code in [401, 403, 404, 409, 413, 422]:
                stats.record(code)
            self.assertIsNone(stats.snapshot()["availability"])
            stats.record(503)
            for _ in range(98):
                stats.record(200)
            self.assertFalse(stats.snapshot()["alert"])  # 1/99
            stats.record(200)
            self.assertFalse(stats.snapshot()["alert"])  # exactly 1%
        with patch("monitoring.monotonic", return_value=1), self.assertLogs(
                "claimcheck.operations", level="WARNING") as log:
            stats.record(504)
            self.assertTrue(stats.snapshot()["alert"])
            stats.record(500)
            self.assertEqual(len(log.output), 1)
        with patch("monitoring.monotonic", return_value=300), self.assertLogs(
                "claimcheck.operations", level="WARNING"):
            rates = stats.snapshot()
            self.assertEqual(rates["window_valid"], 2)
            self.assertFalse(rates["alert"])
            self.assertEqual(rates["timeouts"], 1)
            self.assertEqual(rates["failures"], 3)
            self.assertAlmostEqual(rates["availability"], 99 / 102)

    def test_reset_at_calendar_boundary(self):
        monitor = CheckMonitor()
        with patch("monitoring.datetime") as clock:
            clock.now.return_value.strftime.return_value = "2026-12"
            monitor.record(503)
            clock.now.return_value.strftime.return_value = "2027-01"
            monitor.record(200)
            sample = monitor.snapshot()
        self.assertEqual(sample["valid"], 1)
        self.assertEqual(sample["window_valid"], 2)
        self.assertEqual(sample["availability"], 1)
