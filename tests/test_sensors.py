import builtins
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from database import connect
from main import Recorder, run
from oled_display import main as display_main
from schema import upgrade
from sensors.aht20 import AHT20, crc8, decode_aht
from sensors.bh1750 import read_light
from sensors.bmp280 import calibration, decode_bmp
from sensors.lm75a import lm_temperature
from tests.test_config import CONFIGS
from config import Config, load_config


class SensorTests(unittest.TestCase):
    @patch("sensors.bh1750.time.sleep")
    def test_light(self, _sleep):
        """Check the BH1750 measurement command, lux conversion and incomplete reads."""
        light = Mock()
        light.read.return_value = bytes.fromhex("00 52")
        self.assertAlmostEqual(read_light(light), 82 / 1.2)
        light.write.assert_called_once_with(b'\x20')
        light.read.return_value = b'\x00'
        with self.assertRaises(OSError):
            read_light(light)

    def test_temperature_and_humidity_decoding(self):
        """Check LM75A and AHT20 decoding with known bytes and an invalid checksum."""
        self.assertEqual(lm_temperature(bytes.fromhex("19 00")), 25)
        self.assertEqual(lm_temperature(bytes.fromhex("ff e0")), -0.125)
        data = bytes.fromhex("08 80 00 06 00 00")
        self.assertEqual(crc8(data), 0xA6)
        self.assertEqual(decode_aht(data + b'\xa6'), (25, 50))
        with self.assertRaisesRegex(ValueError, "CRC"):
            decode_aht(data + b'\x00')

    def test_bosch_example(self):
        """Check BMP280 compensation against the Bosch example values."""
        import struct

        numbers = (27504, 26435, -1000, 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000)
        coefficients = calibration(struct.pack("<HhhHhhhhhhhh", *numbers))
        raw = (415148 << 4).to_bytes(3, "big") + (519888 << 4).to_bytes(3, "big")
        temperature, pressure = decode_bmp(raw, coefficients)
        self.assertAlmostEqual(temperature, 25.08, places=2)
        self.assertAlmostEqual(pressure, 1006.53, places=2)

    @patch("sensors.aht20.time.sleep")
    @patch("sensors.aht20.open_raw")
    def test_aht_command_and_read(self, raw, _sleep):
        """Check the AHT20 command sequence and decoded output using a fake bus."""
        device = raw.return_value
        device.read.side_effect = [b'\x00', bytes.fromhex("08 80 00 06 00 00 a6")]
        sensor = AHT20(2, 0x39)
        sensor.initialize()
        raw.assert_called_once_with(2, 0x39)
        self.assertEqual(sensor.read(), {"temperature": 25, "humidity": 50})
        self.assertEqual([call.args[0] for call in device.write.call_args_list],
                         [bytes.fromhex("BE 08 00"), bytes.fromhex("AC 33 00")])
        sensor.close()
        device.close.assert_called_once()

    def test_recorder_isolates_failures_and_retries(self):
        """Verify that one sensor can fail and recover while the other continues recording."""
        raw = load_config(CONFIGS / "minimal.yaml").model_dump()
        raw["sensors"]["backup_aht"] = {**raw["sensors"]["aht20"], "bus": 2, "address": 0x39}
        cfg = Config.model_validate(raw)
        first = Mock()
        first.initialize.side_effect = [FileNotFoundError("/dev/i2c-1"), None, None]
        first.read.side_effect = [OSError("I²C"), {"temperature": 21}]
        second = Mock()
        second.read.return_value = {"temperature": 23, "humidity": 50}
        factory = Mock(side_effect=[first, second])
        with patch.dict("main.DRIVERS", aht20=SimpleNamespace(sensor_class=factory)), \
                self.assertLogs("main", level="WARNING") as logs:
            recorder = Recorder(cfg, clock=lambda: 0)
            try:
                self.assertEqual(recorder.sample().keys(), {"backup_aht"})
                self.assertEqual(recorder.sample().keys(), {"backup_aht"})
                self.assertEqual(recorder.sample().keys(), {"aht20", "backup_aht"})
            finally:
                recorder.close()
        self.assertEqual([call.args for call in factory.call_args_list], [(1, 0x38), (2, 0x39)])
        self.assertEqual(first.initialize.call_count, 3)
        self.assertEqual(second.initialize.call_count, 1)
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(first.close.call_count, 3)
        second.close.assert_called_once()

    def test_disabled_oled_and_sensors_import_no_hardware_libraries(self):
        """Verify that disabled hardware is not imported or initialized."""
        cfg = load_config(CONFIGS / "minimal.yaml")
        real_import = builtins.__import__

        def reject_hardware(name, *args, **kwargs):
            """Fail the test if code tries to import an optional hardware library."""
            if name.split(".")[0] in {"PIL", "luma", "smbus", "fcntl"}:
                self.fail(f"Import biblioteki sprzętowej: {name}")
            return real_import(name, *args, **kwargs)

        with patch("oled_display.load_config", return_value=cfg), patch("builtins.__import__", reject_hardware):
            display_main()
            recorder = Recorder(cfg)
            self.assertEqual(recorder.sensors.keys(), {"aht20"})
            recorder.close()

    def test_one_cycle_in_each_profile(self):
        """Run one mocked recording cycle in each device profile and inspect the saved readings."""
        readings = {
            "lm75a": {"temperature": 22.25},
            "aht20": {"temperature": 22.5, "humidity": 48.3},
            "bmp280": {"temperature": 22.75, "pressure": 1003.4},
            "bh1750": {"illuminance": 81.7},
        }
        from sensors.registry import DRIVERS

        for profile in ("development", "attic", "minimal"):
            with self.subTest(profile=profile), TemporaryDirectory() as temp:
                cfg = load_config(CONFIGS / f"{profile}.yaml")
                cfg.storage.database = str(Path(temp) / "measurements.db")
                with closing(connect(cfg, "rwc")) as db:
                    upgrade(db, cfg)
                factories = {}
                for name, driver in DRIVERS.items():
                    instance = Mock()
                    instance.read.return_value = readings[name]
                    factories[name] = SimpleNamespace(sensor_class=Mock(return_value=instance), metrics=driver.metrics)
                stopped = Mock()
                stopped.is_set.side_effect = [False, True]
                with patch.dict("main.DRIVERS", factories):
                    run(cfg, stopped)
                expected = []
                for name, sensor in cfg.sensors.items():
                    factory = factories[sensor.type].sensor_class
                    if sensor.enabled:
                        factory.assert_called_once_with(sensor.bus, sensor.address)
                        expected.extend((name, metric, value) for metric, value in readings[sensor.type].items())
                    else:
                        factory.assert_not_called()
                with closing(connect(cfg)) as db:
                    self.assertCountEqual(
                        db.execute("SELECT lower(sensor), metric, value FROM all_measurements").fetchall(),
                        expected,
                    )
                    self.assertEqual(db.execute("SELECT count(DISTINCT timestamp) FROM all_measurements").fetchone(), (1,))
