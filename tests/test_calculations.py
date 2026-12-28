from contextlib import closing
import sqlite3
import unittest

from calculations import derived, trend
from database import Channel, iso_seconds


class CalculationsTests(unittest.TestCase):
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
