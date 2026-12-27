from argparse import ArgumentParser
from contextlib import closing
import os
from pathlib import Path
import sqlite3

from config import db_path

CHANNELS = [(1, 'pizerow', 'LM75A', 'temperature', '°C'), (2, 'pizerow', 'AHT20', 'temperature', '°C'), (3, 'pizerow', 'AHT20', 'humidity', '%'), (4, 'pizerow', 'BMP280', 'temperature', '°C'), (5, 'pizerow', 'BMP280', 'pressure', 'hPa'), (6, 'pizerow', 'BH1750', 'illuminance', 'lx')]

def upgrade(db):
    """Utwórz lub uzupełnij schemat bazy i sprawdź konfigurację kanałów."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS measurements(id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, temperature REAL NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_measurements_timestamp ON measurements(timestamp)")
        db.execute("""CREATE TABLE IF NOT EXISTS sensor_channels(
          id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, sensor TEXT NOT NULL,
          metric TEXT NOT NULL, unit TEXT NOT NULL, UNIQUE(device_id,sensor,metric))""")
        db.executemany('INSERT OR IGNORE INTO sensor_channels VALUES(?,?,?,?,?)',CHANNELS)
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

        if db.execute("SELECT id,device_id,sensor,metric,unit FROM sensor_channels WHERE id<=6 ORDER BY id").fetchall() != CHANNELS:
            raise RuntimeError("Niezgodna numeracja kanałów")
        db.execute("SELECT timestamp, sensor, metric, value, unit FROM all_measurements LIMIT 0")

def copy_database(source, destination):
    """Zapisz sprawdzoną kopię SQLite bez nadpisywania istniejącego pliku."""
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
    """Zainicjuj lub zmigruj bazę, wykonaj backup albo zaimportuj starą bazę."""
    parser = ArgumentParser()
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--backup", type=Path, metavar="PLIK")
    action.add_argument("--import-from", type=Path, metavar="PLIK")
    action.add_argument("--existing", action="store_true", help="Wymagaj istniejącej bazy")
    args = parser.parse_args()
    path = db_path()
    if args.backup is not None:
        copy_database(path, args.backup)
    elif args.import_from is not None:
        copy_database(args.import_from, path)
    else:
        mode = "rw" if args.existing else "rwc"
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db:
            upgrade(db)


if __name__ == "__main__":
    cli()
