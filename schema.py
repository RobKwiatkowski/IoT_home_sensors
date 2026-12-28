from argparse import ArgumentParser
from contextlib import closing
import os
from pathlib import Path
import sqlite3

from config import load_config
from database import LEGACY_CHANNELS, LEGACY_DEVICE, configured_metrics, connect, storage_sensor
from sensors.registry import UNITS


def upgrade(db, config):
    """Create missing schema objects and register active channels in a single transaction."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS measurements(
            id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, temperature REAL NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_measurements_timestamp ON measurements(timestamp)")
        db.execute("""CREATE TABLE IF NOT EXISTS sensor_channels(
            id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, sensor TEXT NOT NULL,
            metric TEXT NOT NULL, unit TEXT NOT NULL, UNIQUE(device_id,sensor,metric))""")
        db.execute("""CREATE TABLE IF NOT EXISTS sensor_values(
            channel_id INTEGER NOT NULL REFERENCES sensor_channels(id),
            timestamp TEXT NOT NULL, value REAL NOT NULL,
            PRIMARY KEY(channel_id,timestamp)) WITHOUT ROWID""")
        db.execute("""CREATE VIEW IF NOT EXISTS all_measurements AS
            SELECT timestamp, 'pizerow' AS device_id, 'LM75A' AS sensor,
                   'temperature' AS metric, temperature AS value, '°C' AS unit
            FROM measurements UNION ALL
            SELECT v.timestamp,c.device_id,c.sensor,c.metric,v.value,c.unit
            FROM sensor_values v JOIN sensor_channels c ON c.id=v.channel_id""")

        wanted = set(configured_metrics(config))
        for legacy in LEGACY_CHANNELS:
            row = (legacy.number, LEGACY_DEVICE, legacy.sensor, legacy.metric, UNITS[legacy.metric])
            existing = db.execute(
                "SELECT * FROM sensor_channels WHERE id=? OR (device_id=? AND sensor=? AND metric=?)",
                row[:4],
            ).fetchall()
            if existing and existing != [row]:
                raise RuntimeError(f"Niezgodny historyczny kanał SQLite: {legacy.number}")
            active_legacy = config.device.id == LEGACY_DEVICE and (legacy.sensor_id, legacy.metric) in wanted
            old_lm75a = legacy.sensor == "LM75A" and db.execute("SELECT 1 FROM measurements LIMIT 1").fetchone()
            if not existing and (active_legacy or old_lm75a):
                db.execute("INSERT INTO sensor_channels VALUES (?, ?, ?, ?, ?)", row)

        reserved = max(channel.number for channel in LEGACY_CHANNELS)
        for sensor, metric in sorted(wanted):
            device_id = config.device.id
            key = (device_id, storage_sensor(device_id, sensor, metric), metric)
            db.execute("""INSERT INTO sensor_channels(id, device_id, sensor, metric, unit)
                SELECT (SELECT max(coalesce(max(id), 0), ?) + 1 FROM sensor_channels), ?, ?, ?, ?
                WHERE NOT EXISTS (
                    SELECT 1 FROM sensor_channels WHERE device_id=? AND sensor=? AND metric=?
                )""", (reserved, *key, UNITS[metric], *key))
        db.execute("SELECT timestamp, device_id, sensor, metric, value, unit FROM all_measurements LIMIT 0")


def copy_database(source, destination):
    """Create and verify a SQLite backup without overwriting the destination."""
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.close(fd)
            with closing(sqlite3.connect(destination)) as out:
                db.backup(out)
                if out.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Uszkodzona kopia SQLite")
        except BaseException:
            destination.unlink()
            raise


def cli():
    """Run a migration, back up the database or import an existing SQLite file."""
    parser = ArgumentParser(description="Tworzy, migruje i kopiuje bazę pomiarów")
    parser.add_argument("--config", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--backup", type=Path, metavar="PLIK")
    action.add_argument("--import-from", type=Path, metavar="PLIK")
    action.add_argument("--existing", action="store_true", help="Wymagaj istniejącej bazy")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.backup is not None:
        copy_database(config.storage.path, args.backup)
    elif args.import_from is not None:
        copy_database(args.import_from, config.storage.path)
    else:
        with closing(connect(config, "rw" if args.existing else "rwc")) as db:
            upgrade(db, config)


if __name__ == "__main__":
    cli()
