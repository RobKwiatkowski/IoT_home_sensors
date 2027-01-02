from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import app, create_app
from config import APP_DIR, Config, load_config
from database import channels, connect, iso_seconds, save
from deployment_check import check
from oled_display import readings
from schema import upgrade
from tests.test_config import CONFIGS


class APITests(unittest.TestCase):
    def setUp(self):
        """Create an isolated database path and a reference minute."""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = str(Path(temp.name) / "test.db")
        self.now = int(time.time()) // 60 * 60

    def profile(self, name):
        """Load a profile with storage redirected to the test database."""
        raw = load_config(CONFIGS / f"{name}.yaml").model_dump()
        raw["storage"]["database"] = self.path
        return raw

    def prepare(self, config, readings_by_offset):
        """Migrate the test database and write readings at offsets from the reference minute."""
        with closing(connect(config, "rwc")) as db:
            upgrade(db, config)
            registered = channels(db, config.device.id)
            for offset, readings in readings_by_offset:
                save(db, registered, iso_seconds(self.now - offset), readings)

    @patch("api.time.time", return_value=86400)
    def test_development_legacy_and_dynamic_endpoints(self, clock):
        """Check legacy responses and their dynamic equivalents against recorded data."""
        self.now = int(clock.return_value)
        cfg = Config.model_validate(self.profile("development"))
        self.prepare(cfg, [
            (0, {"aht20": {"temperature": 22.5, "humidity": 48.3}, "bmp280": {"temperature": 22, "pressure": 1000}}),
            (120, {"lm75a": {"temperature": 21}}),
            *[(i * 60, {"bmp280": {"pressure": 1000 - i / 150}, "bh1750": {"illuminance": 68}})
              for i in range(1, 361)],
        ])
        with patch("api.load_config", return_value=cfg), TestClient(app) as client:
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.content, (APP_DIR / "dashboard" / "index.html").read_bytes())
            self.assertEqual(client.get("/api/v1/device").json()["sources"]["temperature"], "aht20")
            self.assertNotIn(self.path, client.get("/api/v1/device").text)

            old = client.get("/station/summary").json()
            self.assertAlmostEqual(old["slope"], 0.4)
            self.assertEqual(old["rows"][5][1], 68)
            self.assertEqual(client.get("/station/latest").json(), old["rows"])
            self.assertEqual(len(client.get("/dashboard-minutes").json()["rows"]), 1)
            self.assertEqual(client.get("/station/history?channel=6").json()["rows"][-1][1], 68)
            self.assertEqual(client.get("/station/history?channel=7").status_code, 422)

            new = client.get("/api/v1/measurements/latest").json()
            self.assertEqual(new["measurements"]["aht20"]["temperature"], 22.5)
            self.assertEqual(new["measurements"]["lm75a"]["temperature"], 21)
            lm75a = client.get("/api/v1/measurements/history?sensor=lm75a&metric=temperature").json()
            self.assertEqual(lm75a["rows"], client.get("/dashboard-minutes").json()["rows"])
            self.assertAlmostEqual(new["calculated"]["dew_point"], 11.02, places=1)
            self.assertAlmostEqual(new["calculated"]["dew_point_margin"], 22.5 - new["calculated"]["dew_point"])
            self.assertEqual(new["calculated"]["dew_point_margin_status"], "normal")
            self.assertAlmostEqual(new["calculated"]["pressure_trend"], 0.4)
            self.assertEqual(client.get("/api/v1/health").json()["status"], "partial")
            path = "/api/v1/measurements/history?sensor=bh1750&metric=illuminance"
            since = self.now // 60 - 2
            history = client.get(path + f"&since={since}").json()
            self.assertEqual(history["rows"], [[since, 68, 1, 68, 68], [since + 1, 68, 1, 68, 68]])
            self.assertEqual(client.get("/api/v1/measurements/history?sensor=bh1750&metric=humidity").status_code, 404)

    def test_minimal_health_and_disabled_dashboard(self):
        """Check health transitions and the disabled dashboard route."""
        raw = self.profile("minimal")
        raw["dashboard"]["enabled"] = False
        cfg = Config.model_validate(raw)
        with TestClient(create_app(cfg)) as client:
            with self.assertLogs("api", level="ERROR"):
                critical = client.get("/api/v1/health")
            self.assertEqual(critical.status_code, 503)
            self.assertEqual(critical.json(), {"status": "critical"})
            self.prepare(cfg, [])
            self.assertEqual(client.get("/api/v1/health").json()["status"], "no_data")
            self.prepare(cfg, [(0, {"aht20": {"temperature": 20, "humidity": 50}})])
            health = client.get("/api/v1/health").json()
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["sensors"]["bh1750"], "disabled")
            self.assertEqual(client.get("/").status_code, 404)
            self.assertIsNone(client.get("/api/v1/measurements/latest").json()["calculated"]["pressure_trend"])

    def test_raw_measurements_page_splits_channels_at_the_same_time(self):
        cfg = Config.model_validate(self.profile("attic"))
        start = iso_seconds(self.now - 10)
        self.prepare(cfg, [
            (20, {"aht20": {"temperature": 19}}),
            (10, {"aht20": {"temperature": 20, "humidity": 50}}),
            (0, {"bmp280": {"pressure": 1014}}),
        ])
        with closing(connect(cfg, "rw")) as db, db:
            db.execute("INSERT INTO sensor_channels VALUES (70, 'other', 'aht20', 'temperature', '°C')")
            db.execute("INSERT INTO sensor_values VALUES (70, ?, 99)", (start,))
        endpoint = "/api/v1/measurements/raw"
        with TestClient(create_app(cfg)) as client:
            first = client.get(endpoint, params={"after_timestamp": start, "limit": 1})
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json(), {
                "device_id": "pizerow", "has_more": True,
                "measurements": [{"channel_id": 2, "timestamp": start, "value": 20, "unit": "°C"}],
            })
            second = client.get(endpoint, params={"after_timestamp": start, "after_channel_id": 2})
            self.assertEqual(second.json(), {
                "device_id": "pizerow", "has_more": False,
                "measurements": [
                    {"channel_id": 3, "timestamp": start, "value": 50, "unit": "%"},
                    {"channel_id": 5, "timestamp": iso_seconds(self.now), "value": 1014, "unit": "hPa"},
                ],
            })
            self.assertEqual(client.get(endpoint, params={
                "after_timestamp": iso_seconds(self.now).replace("+00:00", "Z"), "after_channel_id": 5,
            }).json()["measurements"], [])
            self.assertEqual(client.get(endpoint, params={"after_timestamp": "2027-13-01T10:00:00Z"}).status_code, 422)
            self.assertEqual(client.get(endpoint, params={"after_timestamp": start, "limit": 1001}).status_code, 422)

    def test_channel_catalog_contains_registered_ids_and_disabled_sensor(self):
        cfg = Config.model_validate(self.profile("attic"))
        self.prepare(cfg, [])
        with TestClient(create_app(cfg)) as client:
            response = client.get("/api/v1/channels")
            self.assertEqual(response.status_code, 200)
            catalog = response.json()
            self.assertEqual(catalog["device_id"], "pizerow")
            rows = {row["channel_id"]: row for row in catalog["channels"]}
            self.assertEqual(rows[2], {
                "channel_id": 2, "sensor_id": "aht20", "sensor_type": "aht20", "sensor_name": "AHT20",
                "metric": "temperature", "unit": "°C", "enabled": True,
            })
            self.assertEqual(rows[6], {
                "channel_id": 6, "sensor_id": "bh1750", "sensor_type": "bh1750", "sensor_name": "BH1750",
                "metric": "illuminance", "unit": "lx", "enabled": False,
            })
            self.assertEqual(client.get("/api/v1/measurements/history?sensor=bh1750&metric=illuminance").json()["rows"], [])

    def test_attic_dynamic_sources_and_staleness(self):
        """Verify that the attic profile uses its configured sources and ignores stale readings."""
        raw = self.profile("attic")
        raw["sources"]["temperature"] = "lm75a"
        cfg = Config.model_validate(raw)
        self.prepare(cfg, [(0, {"lm75a": {"temperature": 10}, "aht20": {"temperature": 21, "humidity": 50}})])
        with TestClient(create_app(cfg)) as client, patch("api.time.time", return_value=self.now):
            res = client.get("/api/v1/measurements/latest").json()
            self.assertAlmostEqual(res["calculated"]["dew_point"], 0.04, places=1)
            self.assertNotIn("bh1750", res["measurements"])
            self.assertEqual(client.get("/api/v1/health").json()["sensors"]["bmp280"], "unavailable")
            with patch("api.time.time", return_value=self.now + 100):
                self.assertEqual(client.get("/api/v1/health").json()["status"], "no_data")
                stale = client.get("/api/v1/measurements/latest").json()["calculated"]
                self.assertIsNone(stale["dew_point"])
                self.assertIsNone(stale["dew_point_margin"])
                self.assertIsNone(stale["dew_point_margin_status"])

        opener = Mock()
        url_result = BytesIO(json.dumps(res).encode())
        opener.open.return_value = url_result
        self.assertEqual(readings(cfg, opener, self.now + 1), (10, 50, None))
        opener.open.assert_called_once_with("http://127.0.0.1:8000/api/v1/measurements/latest", timeout=5)

    def test_latest_retains_condensation_alarm_across_requests(self):
        """Verify server-side hysteresis with successive fresh readings."""
        cfg = Config.model_validate(self.profile("minimal"))
        with patch("api.time.time", return_value=self.now), TestClient(create_app(cfg)) as client:
            for offset, humidity, expected in ((10, 98, "alarm"), (5, 88, "alarm"), (0, 80, "warning")):
                self.prepare(cfg, [(offset, {"aht20": {"temperature": 22.5, "humidity": humidity}})])
                current = client.get("/api/v1/measurements/latest").json()["calculated"]
                self.assertEqual(current["dew_point_margin_status"], expected)

    def test_works_without_api(self):
        """Verify that deployment checks succeed without making HTTP requests when the API is off."""
        raw = self.profile("minimal")
        raw["api"]["enabled"] = False
        raw["dashboard"]["enabled"] = False
        cfg = Config.model_validate(raw)
        self.prepare(cfg, [(0, {"aht20": {"temperature": 20, "humidity": 50}})])
        opener = Mock()
        check(cfg, self.now, opener)
        opener.open.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Brak nowego pomiaru"):
            check(cfg, self.now + 1, opener)
        with self.assertRaisesRegex(RuntimeError, "API jest wyłączone"), TestClient(create_app(cfg)):
            pass

    def test_device_change_keeps_old_history_separate_on_both_apis(self):
        """Verify that changing the device ID keeps both old and new API responses scoped to the current device."""
        raw = self.profile("minimal")
        previous = Config.model_validate(raw)
        self.prepare(previous, [(0, {"aht20": {"temperature": 18, "humidity": 50}})])
        raw["device"]["id"] = "pokoj"
        current = Config.model_validate(raw)
        self.prepare(current, [(0, {"aht20": {"temperature": 24, "humidity": 40}})])
        with TestClient(create_app(current)) as client:
            self.assertEqual(client.get("/station/latest").json()[1][1], 24)
            self.assertEqual(client.get("/api/v1/measurements/latest").json()["measurements"]["aht20"]["temperature"], 24)
        with TestClient(create_app(previous)) as client:
            self.assertEqual(client.get("/station/latest").json()[1][1], 18)
