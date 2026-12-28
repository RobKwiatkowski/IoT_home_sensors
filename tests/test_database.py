from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from config import Config, load_config
from database import LEGACY_CHANNELS, channels, connect, iso_seconds, save
from schema import cli, needs_upgrade, upgrade
from tests.test_config import CONFIGS


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        """Prepare isolated storage and a fixed timestamp for migration tests."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.config = load_config(CONFIGS / "development.yaml")
        self.config.storage.database = str(self.directory / "data with spaces.db")
        self.stamp = "2026-01-01T00:00:00+00:00"

    def test_legacy_import_backup_and_migrate(self):
        """Verify a WAL-aware import and a backup after migration."""
        source = self.directory / "old.db"
        backup = self.directory / "backup.db"
        with closing(sqlite3.connect(source)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            db.execute("CREATE TABLE measurements(id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, temperature REAL NOT NULL)")
            db.execute("INSERT INTO measurements VALUES (1, ?, 19.5)", (self.stamp,))
            db.commit()
            with patch("schema.load_config", return_value=self.config):
                with patch("sys.argv", ["schema.py", "--import-from", str(source)]):
                    cli()
                    with self.assertRaises(FileExistsError):
                        cli()
                with patch("sys.argv", ["schema.py", "--existing"]):
                    cli()
                with patch("sys.argv", ["schema.py", "--backup", str(backup)]):
                    cli()
            self.assertEqual(db.execute("SELECT * FROM measurements").fetchall(), [(1, self.stamp, 19.5)])
        with closing(sqlite3.connect(backup)) as snapshot:
            self.assertEqual(snapshot.execute("SELECT COUNT(*) FROM sensor_channels").fetchone(), (6,))
            self.assertEqual(snapshot.execute("SELECT * FROM measurements").fetchall(), [(1, self.stamp, 19.5)])

    def test_migrate_v4_then_change_profile_and_device_id(self):
        """Verify that migrating v4 data and changing profiles or device IDs preserves history."""
        with closing(connect(self.config, "rwc")) as db:
            # Recreate the v4 schema with all legacy channels and readings in both tables.
            db.executescript("""
                CREATE TABLE measurements(id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, temperature REAL NOT NULL);
                CREATE TABLE sensor_channels(id INTEGER PRIMARY KEY, device_id TEXT NOT NULL,
                    sensor TEXT NOT NULL, metric TEXT NOT NULL, unit TEXT NOT NULL, UNIQUE(device_id,sensor,metric));
                CREATE TABLE sensor_values(channel_id INTEGER NOT NULL REFERENCES sensor_channels(id),
                    timestamp TEXT NOT NULL, value REAL NOT NULL,
                    PRIMARY KEY(channel_id,timestamp)) WITHOUT ROWID;
                CREATE VIEW all_measurements AS
                    SELECT timestamp, 'pizerow' AS device_id, 'LM75A' AS sensor,
                           'temperature' AS metric, temperature AS value, '°C' AS unit
                    FROM measurements UNION ALL
                    SELECT v.timestamp,c.device_id,c.sensor,c.metric,v.value,c.unit
                    FROM sensor_values v JOIN sensor_channels c ON c.id=v.channel_id;
            """)
            units = ("°C", "°C", "%", "°C", "hPa", "lx")
            old = [(c.number, "pizerow", c.sensor, c.metric, unit) for c, unit in zip(LEGACY_CHANNELS, units)]
            with db:
                db.executemany("INSERT INTO sensor_channels VALUES (?, ?, ?, ?, ?)", old)
                db.execute("INSERT INTO measurements VALUES (1, ?, 20)", (self.stamp,))
                db.executemany("INSERT INTO sensor_values VALUES (?, ?, 38)",
                               [(number, self.stamp) for number in range(2, 7)])
            history = db.execute("SELECT * FROM all_measurements").fetchall()

            raw = load_config(CONFIGS / "minimal.yaml").model_dump()
            raw["storage"]["database"] = self.config.storage.database
            raw["sensors"]["aht20"]["name"] = "Dół"
            raw["sensors"]["drugi"] = {**raw["sensors"]["aht20"], "bus": 3}
            profile = Config.model_validate(raw)
            for _ in range(2):
                upgrade(db, profile)
            existing = channels(db, "pizerow")
            self.assertEqual(existing["aht20", "humidity"].number, 3)
            self.assertGreater(existing["drugi", "temperature"].number, 6)
            self.assertEqual(db.execute("SELECT * FROM all_measurements").fetchall(), history)
            self.assertEqual(db.execute("SELECT * FROM sensor_channels WHERE id<=6 ORDER BY id").fetchall(), old)

            raw["device"]["id"] = "inne-urzadzenie"
            new_profile = Config.model_validate(raw)
            upgrade(db, new_profile)
            save(db, channels(db, new_profile.device.id), self.stamp, {"aht20": {"temperature": 30}})
            self.assertCountEqual(db.execute("SELECT * FROM all_measurements WHERE device_id='pizerow'").fetchall(), history)
            self.assertEqual(db.execute("SELECT sensor,value FROM all_measurements WHERE device_id='inne-urzadzenie'").fetchall(),
                             [("aht20", 30.0)])

    def test_atomic_save_and_channel_repair(self):
        """Check that migration repairs a missing channel and that failed writes roll back the cycle."""
        with closing(connect(self.config, "rwc")) as db:
            upgrade(db, self.config)
            with db:
                db.execute("DELETE FROM sensor_channels WHERE id=6")
            upgrade(db, self.config)
            registered = channels(db, "pizerow")
            self.assertEqual(registered["bh1750", "illuminance"].number, 6)
            stamp = iso_seconds(1000)
            save(db, registered, stamp, {"lm75a": {"temperature": 22}, "aht20": {"temperature": 23}})
            with self.assertRaises(sqlite3.IntegrityError):
                save(db, registered, stamp, {"lm75a": {"temperature": 99}, "aht20": {"temperature": 99}})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM all_measurements").fetchone(), (2,))

    def test_missing_database_is_required(self):
        """Check that the API and existing-database migration do not create a missing database."""
        with patch("schema.load_config", return_value=self.config), patch("sys.argv", ["schema.py", "--existing"]):
            with self.assertRaises(sqlite3.OperationalError):
                cli()
        with self.assertRaises(sqlite3.OperationalError):
            connect(self.config)
        self.assertFalse(self.config.storage.path.exists())

    def test_check_detects_pending_schema_and_channel_changes(self):
        """Check that the deployment probe detects pending work without writing to SQLite."""
        with closing(connect(self.config, "rwc")) as db:
            self.assertTrue(needs_upgrade(db, self.config))
            upgrade(db, self.config)
        with closing(connect(self.config)) as db:
            self.assertFalse(needs_upgrade(db, self.config))
            with patch("schema.SCHEMA_VERSION", 1):
                self.assertTrue(needs_upgrade(db, self.config))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
        with closing(connect(self.config, "rw")) as db, db:
            db.execute("DELETE FROM sensor_channels WHERE id=6")
        with closing(connect(self.config)) as db:
            self.assertTrue(needs_upgrade(db, self.config))
            self.assertNotIn(("bh1750", "illuminance"), channels(db, self.config.device.id))
