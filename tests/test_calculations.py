from contextlib import closing
import sqlite3
import unittest

from calculations import condensation_status, derived, trend
from config import DewPointMargin
from database import Channel, iso_seconds


class CalculationsTests(unittest.TestCase):
    def test_condensation_thresholds_and_hysteresis(self):
        """Check exact thresholds and the recovery bands for warning and alarm."""
        settings = DewPointMargin()
        for margin, previous, expected in (
            (None, "alarm", None),
            (5.0, None, "normal"),
            (4.99, "normal", "warning"),
            (2.0, "warning", "warning"),
            (1.99, "warning", "alarm"),
            (2.49, "alarm", "alarm"),
            (2.5, "alarm", "warning"),
            (5.49, "warning", "warning"),
            (5.5, "warning", "normal"),
        ):
            with self.subTest(margin=margin, previous=previous):
                self.assertEqual(condensation_status(margin, previous, settings), expected)
        custom = DewPointMargin(warning_below_c=6, alarm_below_c=3, hysteresis_c=1)
        self.assertEqual(condensation_status(3.9, "alarm", custom), "alarm")
        self.assertEqual(condensation_status(4.0, "alarm", custom), "warning")

    def test_humidity(self):
        """Check the Magnus calculation and zero or invalid humidity inputs."""
        dew, absolute = derived(22.5, 48.3)
        self.assertEqual((round(dew, 1), round(absolute, 1)), (11, 9.6))
        self.assertEqual(derived(20, 0), (None, 0))
        self.assertEqual(derived(20, -1), (None, None))

    def test_regression_window_and_minimum_coverage(self):
        """Check that regression requires sufficient coverage within its configured window."""
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE sensor_values(channel_id, timestamp, value)")
            now = 86400
            rows = [(17, iso_seconds(now - i * 60), 1000 - i / 150) for i in range(61)]
            db.executemany("INSERT INTO sensor_values VALUES (?, ?, ?)", rows)
            self.assertIsNone(trend(db, Channel(17), now, 6))
            self.assertIsNone(trend(db, Channel(1), now, 1))
            self.assertAlmostEqual(trend(db, Channel(17), now, 1), 0.4)
