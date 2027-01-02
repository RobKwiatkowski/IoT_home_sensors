from argparse import ArgumentParser
from contextlib import closing
import os
from pathlib import Path
import sqlite3

from config import load_config
from database import LEGACY_CHANNELS, LEGACY_DEVICE, channels, configured_metrics, connect, storage_sensor
from sensors.registry import UNITS

SCHEMA_VERSION = 1
LM75A = LEGACY_CHANNELS[0]
VALUES_QUERY = """SELECT v.timestamp,c.device_id,c.sensor,c.metric,v.value,c.unit
    FROM sensor_values v JOIN sensor_channels c ON c.id=v.channel_id"""


def has_old_measurements(db):
    """Check whether the old LM75A table still exists."""
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='measurements'"
    ).fetchone() is not None


def needs_upgrade(db, config):
    """Check for a pending migration or missing configured channels without writing to SQLite."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"Baza ma nowszą wersję schematu: {version}")
    if version < SCHEMA_VERSION or has_old_measurements(db):
        return True

    required = {
        ("table", "sensor_channels"), ("table", "sensor_values"), ("view", "all_measurements"),
    }
    if not required <= set(db.execute("SELECT type, name FROM sqlite_master")):
        return True

    return not set(configured_metrics(config, include_disabled=True)) <= channels(db, config.device.id).keys()


def move_old_measurements(db):
    """Move the last old row per timestamp, preserving any value already in sensor_values."""
    db.execute("""INSERT INTO sensor_values(channel_id, timestamp, value)
        SELECT ?, timestamp, temperature FROM measurements WHERE true ORDER BY id DESC
        ON CONFLICT(channel_id, timestamp) DO NOTHING""", (LM75A.number,))
    db.execute("DROP TABLE measurements")


def upgrade(db, config):
    """Create missing schema objects and register active channels in a single transaction."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
            raise RuntimeError("Baza ma nowszą wersję schematu")
        old_table = has_old_measurements(db)
        old_values = old_table and db.execute("SELECT 1 FROM measurements LIMIT 1").fetchone() is not None
        db.execute("""CREATE TABLE IF NOT EXISTS sensor_channels(
            id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, sensor TEXT NOT NULL,
            metric TEXT NOT NULL, unit TEXT NOT NULL, UNIQUE(device_id,sensor,metric))""")
        db.execute("""CREATE TABLE IF NOT EXISTS sensor_values(
            channel_id INTEGER NOT NULL REFERENCES sensor_channels(id),
            timestamp TEXT NOT NULL, value REAL NOT NULL,
            PRIMARY KEY(channel_id,timestamp)) WITHOUT ROWID""")
        wanted = set(configured_metrics(config, include_disabled=True))
        for legacy in LEGACY_CHANNELS:
            row = (legacy.number, LEGACY_DEVICE, legacy.sensor, legacy.metric, UNITS[legacy.metric])
            existing = db.execute(
                "SELECT * FROM sensor_channels WHERE id=? OR (device_id=? AND sensor=? AND metric=?)",
                row[:4],
            ).fetchall()
            if existing and existing != [row]:
                raise RuntimeError(f"Niezgodny historyczny kanał SQLite: {legacy.number}")
            configured_legacy = config.device.id == LEGACY_DEVICE and (legacy.sensor_id, legacy.metric) in wanted
            if not existing and (configured_legacy or (legacy == LM75A and old_values)):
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
        if old_table:
            db.execute("DROP VIEW IF EXISTS all_measurements")
            move_old_measurements(db)
        db.execute(f"CREATE VIEW IF NOT EXISTS all_measurements AS {VALUES_QUERY}")
        db.execute("SELECT timestamp, device_id, sensor, metric, value, unit FROM all_measurements LIMIT 0")
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def backup_has_old_schema(path):
    """Check the schema version of an existing deployment backup."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return has_old_measurements(db) and db.execute("PRAGMA user_version").fetchone()[0] == 0


def roll_back_to_v0(db):
    """Restore the old layout after a failed deployment, including new LM75A samples."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            return
        if version != 1:
            raise RuntimeError(f"Nieobsługiwana wersja schematu przy rollbacku: {version}")
        db.execute("""CREATE TABLE measurements(
            id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, temperature REAL NOT NULL)""")
        db.execute("CREATE INDEX idx_measurements_timestamp ON measurements(timestamp)")
        db.execute("""INSERT INTO measurements(timestamp, temperature)
            SELECT timestamp, value FROM sensor_values WHERE channel_id=? ORDER BY timestamp""", (LM75A.number,))
        db.execute("DELETE FROM sensor_values WHERE channel_id=?", (LM75A.number,))
        db.execute("DROP VIEW all_measurements")
        db.execute(f"""CREATE VIEW all_measurements AS
            SELECT timestamp, 'pizerow' AS device_id, 'LM75A' AS sensor,
                   'temperature' AS metric, temperature AS value, '°C' AS unit
            FROM measurements UNION ALL {VALUES_QUERY}""")
        db.execute("PRAGMA user_version = 0")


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
    parser.add_argument("--migration-backup", type=Path, help="Kopia SQLite sprzed migracji do schematu 1")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--backup", type=Path, metavar="PLIK")
    action.add_argument("--import-from", type=Path, metavar="PLIK")
    action.add_argument("--existing", action="store_true", help="Wymagaj istniejącej bazy")
    action.add_argument("--needs-upgrade", action="store_true", help="Sprawdź, czy baza wymaga migracji")
    action.add_argument("--rollback-from", type=Path, metavar="KOPIA")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.needs_upgrade:
        with closing(connect(config)) as db:
            print("yes" if needs_upgrade(db, config) else "no")
    elif args.backup is not None:
        copy_database(config.storage.path, args.backup)
    elif args.import_from is not None:
        copy_database(args.import_from, config.storage.path)
    elif args.rollback_from is not None:
        if backup_has_old_schema(args.rollback_from):
            with closing(connect(config, "rw")) as db:
                roll_back_to_v0(db)
    else:
        with closing(connect(config, "rw" if args.existing else "rwc")) as db:
            if has_old_measurements(db):
                backup = args.migration_backup
                if backup is None or backup.resolve() == config.storage.path or not backup_has_old_schema(backup):
                    parser.exit(1, "Migracja wymaga kopii bazy sprzed wdrożenia. Podaj --migration-backup.\n")
            upgrade(db, config)


if __name__ == "__main__":
    cli()
