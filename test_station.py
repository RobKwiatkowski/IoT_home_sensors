import os
import sqlite3
import time
import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
from contextlib import closing

from fastapi.testclient import TestClient
import api
import config
import main
import schema


class Station(unittest.TestCase):
    def test_light(self):
        """Sprawdź polecenie wysyłane do BH1750 i przeliczenie wyniku na luksy."""
        light = Mock()
        light.read.return_value = bytes.fromhex("00 52")
        self.assertAlmostEqual(main.read_light(light), 82/1.2)
        light.write.assert_called_once_with(b'\x20')

    def test_climate(self):
        """Sprawdź obliczenia punktu rosy i wilgotności bezwzględnej, także dla 0% RH."""
        dew, absolute = api.derived(22.5, 48.3)
        self.assertEqual((round(dew,1),round(absolute,1)),(11,9.6))
        self.assertEqual(api.derived(20,0),(None,0))

    def test_storage(self):
        """Sprawdź ponawianie migracji, zapis pomiarów i odpowiedzi API."""
        with TemporaryDirectory() as temp, patch.dict(os.environ, IOT_DB_PATH=str(Path(temp) / 'test.db')):
            now=int(time.time())//60*60
            with patch('sys.argv', ['schema.py']):
                schema.cli()
            with closing(sqlite3.connect(config.db_path())) as db:
                db.execute("DELETE FROM sensor_channels WHERE id=6")
                main.save(db,api.iso_seconds(now-120),{1:21,2:22.5,3:48.3})
                schema.upgrade(db)
                schema.upgrade(db)
                self.assertEqual(db.execute('SELECT count(*) FROM all_measurements').fetchone()[0],3)
                self.assertIsNone(api.trend(db,now))
                for i in range(361):
                    main.save(db,api.iso_seconds(now-i*60),{5:1000-i/150,6:68})
            with TestClient(api.app) as client:
                page = client.get('/')
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.content, (config.APP_DIR / 'index.html').read_bytes())
                data=client.get('/station/summary').json()
                self.assertAlmostEqual(data['slope'],.4)
                self.assertEqual(data['rows'][5][1],68)
                self.assertEqual(len(client.get('/dashboard-minutes').json()['rows']),1)
                self.assertEqual(client.get('/station/history?channel=6').json()['rows'][-1][1],68)
                self.assertEqual(client.get('/station/history?channel=7').status_code,422)

    def test_database_path(self):
        """Sprawdź domyślną ścieżkę i odrzuć konfigurację wewnątrz repozytorium."""
        with patch.dict(os.environ):
            os.environ.pop('IOT_DB_PATH', None)
            self.assertEqual(config.db_path(), Path('/var/lib/iot-sensors/temperature.db').resolve())
        for path in ('relative.db', str(config.APP_DIR / 'temperature.db')):
            with self.subTest(path=path), patch.dict(os.environ, IOT_DB_PATH=path):
                with self.assertRaises(ValueError):
                    config.db_path()

    def test_backup_and_migrate(self):
        """Sprawdź kopię bazy z WAL i odczyt starych pomiarów po migracji."""
        with TemporaryDirectory() as temp:
            source = Path(temp) / 'old.db'
            target = Path(temp) / 'data with spaces.db'
            backup = Path(temp) / 'backup.db'
            stamp = '2026-01-01T00:00:00+00:00'
            with closing(sqlite3.connect(source)) as db:
                self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
                db.execute('CREATE TABLE measurements(id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, temperature REAL NOT NULL)')
                db.execute('INSERT INTO measurements VALUES (1, ?, 19.5)', (stamp,))
                db.commit()
                with patch.dict(os.environ, IOT_DB_PATH=str(target)):
                    with patch('sys.argv', ['schema.py', '--import-from', str(source)]):
                        schema.cli()
                        with self.assertRaises(FileExistsError):
                            schema.cli()
                    with patch('sys.argv', ['schema.py', '--existing']):
                        schema.cli()
                    with patch('sys.argv', ['schema.py', '--backup', str(backup)]):
                        schema.cli()
                    with closing(api.get_connection()) as current:
                        self.assertEqual(current.execute('SELECT * FROM measurements').fetchall(), [(1, stamp, 19.5)])
                self.assertEqual(db.execute('SELECT * FROM measurements').fetchall(), [(1, stamp, 19.5)])
            with closing(sqlite3.connect(backup)) as snapshot:
                self.assertEqual(snapshot.execute('SELECT COUNT(*) FROM sensor_channels').fetchone(), (6,))
                self.assertEqual(snapshot.execute('SELECT * FROM measurements').fetchall(), [(1, stamp, 19.5)])

    def test_existing_database_is_required(self):
        """Sprawdź, że aktualizacja i API nie utworzą przypadkiem pustej bazy."""
        with TemporaryDirectory() as temp:
            missing = Path(temp) / 'missing.db'
            with patch.dict(os.environ, IOT_DB_PATH=str(missing)):
                with patch('sys.argv', ['schema.py', '--existing']):
                    with self.assertRaises(sqlite3.OperationalError):
                        schema.cli()
                with self.assertRaises(sqlite3.OperationalError):
                    api.get_connection()
                self.assertFalse(missing.exists())
