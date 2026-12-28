from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from config import Config, load_config
from database import LEGACY_CHANNELS, channels, connect, iso_seconds, latest, minute_rows, save
from schema import cli, has_old_measurements, needs_upgrade, upgrade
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
        """Verify a WAL-aware import and require a verified backup before migration."""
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
                    with self.assertRaises(SystemExit) as missing_backup:
                        cli()
                    self.assertEqual(missing_backup.exception.code, 1)
                with patch("sys.argv", ["schema.py", "--backup", str(backup)]):
                    cli()
                with patch("sys.argv", ["schema.py", "--existing", "--migration-backup", str(backup)]):
                    cli()
            self.assertEqual(db.execute("SELECT * FROM measurements").fetchall(), [(1, self.stamp, 19.5)])
        with closing(sqlite3.connect(backup)) as snapshot:
            self.assertEqual(snapshot.execute("SELECT * FROM measurements").fetchall(), [(1, self.stamp, 19.5)])
        with closing(connect(self.config)) as migrated:
            self.assertFalse(has_old_measurements(migrated))
            self.assertEqual(latest(migrated, 1), (self.stamp, 19.5))
            self.assertEqual(migrated.execute("PRAGMA user_version").fetchone(), (1,))
        later = "2026-01-01T00:00:10+00:00"
        with closing(connect(self.config, "rw")) as migrated:
            save(migrated, channels(migrated, "pizerow"), later,
                 {"lm75a": {"temperature": 20}, "aht20": {"temperature": 21}})
        with patch("schema.load_config", return_value=self.config), \
                patch("sys.argv", ["schema.py", "--rollback-from", str(backup)]):
            cli()
        with closing(connect(self.config)) as reverted:
            self.assertEqual(reverted.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertEqual(reverted.execute("SELECT timestamp,temperature FROM measurements ORDER BY id").fetchall(),
                             [(self.stamp, 19.5), (later, 20.0)])
            self.assertEqual(reverted.execute("SELECT * FROM sensor_values").fetchall(), [(2, later, 21.0)])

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
                db.execute("INSERT INTO measurements VALUES (2, ?, 19)", (self.stamp,))
                earlier = "2025-12-31T23:59:00+00:00"
                db.executemany("INSERT INTO measurements VALUES (?, ?, ?)", [(3, earlier, 18), (4, earlier, 17)])
                db.executemany("INSERT INTO sensor_values VALUES (?, ?, 38)",
                               [(number, self.stamp) for number in range(2, 7)])
                db.execute("INSERT INTO sensor_values VALUES (1, ?, 21)", (self.stamp,))
            history = [(self.stamp, device, sensor, metric, 38.0, unit)
                       for _, device, sensor, metric, unit in old[1:]]
            history.extend([(self.stamp, "pizerow", "LM75A", "temperature", 21.0, "°C"),
                            (earlier, "pizerow", "LM75A", "temperature", 17.0, "°C")])

            raw = load_config(CONFIGS / "minimal.yaml").model_dump()
            raw["storage"]["database"] = self.config.storage.database
            raw["sensors"]["aht20"]["name"] = "Dół"
            raw["sensors"]["drugi"] = {**raw["sensors"]["aht20"], "bus": 3}
            profile = Config.model_validate(raw)
            for _ in range(2):
                upgrade(db, profile)
            existing = channels(db, "pizerow")
            self.assertEqual(existing["aht20", "humidity"], 3)
            self.assertGreater(existing["drugi", "temperature"], 6)
            self.assertFalse(has_old_measurements(db))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertCountEqual(db.execute("SELECT * FROM all_measurements").fetchall(), history)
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
            self.assertEqual(registered["bh1750", "illuminance"], 6)
            stamp = iso_seconds(960)
            save(db, registered, stamp, {"lm75a": {"temperature": 22}, "aht20": {"temperature": 23}})
            self.assertEqual(db.execute("SELECT * FROM sensor_values ORDER BY channel_id").fetchall(),
                             [(1, stamp, 22.0), (2, stamp, 23.0)])
            for channel, temperature in ((1, 22), (2, 23)):
                self.assertEqual(latest(db, channel), (stamp, temperature))
                self.assertEqual(minute_rows(db, channel, 960, 1020), [(16, temperature, 1, temperature, temperature)])
            later = iso_seconds(970)
            save(db, registered, later, {"aht20": {"temperature": 23}})
            with self.assertRaises(sqlite3.IntegrityError):
                save(db, registered, later, {"lm75a": {"temperature": 99}, "aht20": {"temperature": 99}})
            self.assertEqual(latest(db, 1), (stamp, 22))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM all_measurements").fetchone(), (3,))

    def test_failed_migration_preserves_old_table_and_version(self):
        """Check that an invalid legacy row aborts the entire schema migration."""
        with closing(connect(self.config, "rwc")) as db, db:
            db.execute("CREATE TABLE measurements(id INTEGER PRIMARY KEY, timestamp TEXT, temperature REAL)")
            db.execute("INSERT INTO measurements VALUES (1, ?, NULL)", (self.stamp,))
        with closing(connect(self.config, "rw")) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                upgrade(db, self.config)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT * FROM measurements").fetchall(), [(1, self.stamp, None)])
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name='sensor_values'").fetchall(), [])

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
            with patch("schema.SCHEMA_VERSION", 2):
                self.assertTrue(needs_upgrade(db, self.config))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
        with closing(connect(self.config, "rw")) as db, db:
            db.execute("DELETE FROM sensor_channels WHERE id=6")
        with closing(connect(self.config)) as db:
            self.assertTrue(needs_upgrade(db, self.config))
            self.assertNotIn(("bh1750", "illuminance"), channels(db, self.config.device.id))
