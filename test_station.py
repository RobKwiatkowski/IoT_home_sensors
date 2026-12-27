import sqlite3
import time
import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
from pathlib import Path
from contextlib import closing

from fastapi.testclient import TestClient
import api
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
        with TemporaryDirectory() as temp, patch.object(api,'DB',Path(temp)/'test.db'):
            now=int(time.time())//60*60
            with closing(sqlite3.connect(api.DB)) as db:
                schema.upgrade(db)
                db.execute("DELETE FROM sensor_channels WHERE id=6")
                main.save(db,api.iso_seconds(now-120),{1:21,2:22.5,3:48.3})
                schema.upgrade(db)
                schema.upgrade(db)
                self.assertEqual(db.execute('SELECT count(*) FROM all_measurements').fetchone()[0],3)
                self.assertIsNone(api.trend(db,now))
                for i in range(361):
                    main.save(db,api.iso_seconds(now-i*60),{5:1000-i/150,6:68})
            with TestClient(api.app) as client:
                data=client.get('/station/summary').json()
                self.assertAlmostEqual(data['slope'],.4)
                self.assertEqual(data['rows'][5][1],68)
                self.assertEqual(len(client.get('/dashboard-minutes').json()['rows']),1)
                self.assertEqual(client.get('/station/history?channel=6').json()['rows'][-1][1],68)
                self.assertEqual(client.get('/station/history?channel=7').status_code,422)
