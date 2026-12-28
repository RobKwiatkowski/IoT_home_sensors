import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pydantic import ValidationError
from yaml.constructor import ConstructorError

from config import APP_DIR, Config, db_path, load_config

CONFIGS = APP_DIR / "configs"


class ConfigTests(unittest.TestCase):
    def test_examples(self):
        """Check the enabled sensors and services in every example profile."""
        for profile, active in {
            "development": {"lm75a", "aht20", "bmp280", "bh1750"},
            "config.example": {"lm75a", "aht20", "bmp280", "bh1750"},
            "attic": {"lm75a", "aht20", "bmp280"},
            "minimal": {"aht20"},
        }.items():
            with self.subTest(profile=profile):
                cfg = load_config(CONFIGS / f"{profile}.yaml")
                self.assertEqual(cfg.active_sensors.keys(), active)
                self.assertTrue(cfg.display.enabled == ("bmp280" in active))
                self.assertTrue(cfg.api.enabled and cfg.dashboard.enabled)

    def test_default_path_and_environment(self):
        """Check configuration path precedence and the default database location."""
        with patch.dict(os.environ, IOT_CONFIG_PATH=str(CONFIGS / "minimal.yaml")):
            self.assertEqual(db_path(), Path("/var/lib/iot-sensors/temperature.db").resolve())
            self.assertEqual(load_config().active_sensors.keys(), {"aht20"})
            self.assertIn("bh1750", load_config(CONFIGS / "development.yaml").active_sensors)

    def test_paths_rejected(self):
        """Reject relative paths, directories and database files inside the checkout."""
        for path in ("relative.db", str(APP_DIR / "temperature.db"), str(APP_DIR.parent)):
            raw = load_config(CONFIGS / "minimal.yaml").model_dump()
            raw["storage"]["database"] = path
            with self.subTest(path=path), self.assertRaises(ValidationError):
                Config.model_validate(raw)

    def test_yaml_duplicates_and_safe_loader(self):
        """Reject duplicate YAML keys and unsafe object tags."""
        with TemporaryDirectory() as temp:
            path = Path(temp) / "config.yaml"
            for contents in (
                "sensors:\n  aht20: {}\n  aht20: {}",
                "device: !!python/object/apply:os.system ['whoami']",
                "sources:\n  temperature: aht20\n  temperature: lm75a",
            ):
                path.write_text(contents, encoding="utf-8")
                with self.subTest(contents=contents), self.assertRaises(ConstructorError):
                    load_config(path)

    def test_strict_validation(self):
        """Check strict types, allowed values and component dependencies."""
        def wrong(section, key, value):
            """Assert that replacing one field with an invalid value fails validation."""
            raw = load_config(CONFIGS / "development.yaml").model_dump()
            raw[section][key] = value
            with self.subTest(section=section, key=key), self.assertRaises(ValidationError):
                Config.model_validate(raw)

        wrong("device", "timezone", "Europa/Warszawa")
        wrong("device", "time_zone", "Europe/Warsaw")
        wrong("measurement", "interval_seconds", 0)
        wrong("measurement", "interval_seconds", "10")
        wrong("measurement", "stale_after_seconds", 10)
        wrong("api", "enabled", "true")
        wrong("api", "enabled", False)
        wrong("api", "port", 65536)
        wrong("sources", "temperature", "bh1750")
        wrong("sources", "humidity", "unknown")
        wrong("sources", "temperatur", "aht20")
        wrong("display", "width", 64)
        wrong("display", "width", 128.0)
        wrong("dashboard", "history", [{"hours": 1, "window_minutes": 1}] * 2)
        wrong("calculations", "dew_point_margin", {"warning_below_c": 2, "alarm_below_c": 3})
        wrong("calculations", "dew_point_margin", {"hysteresis_c": -0.5})

    def test_two_instances_and_address_conflicts(self):
        """Allow two instances on different buses and reject address collisions on one bus."""
        raw = load_config(CONFIGS / "development.yaml").model_dump()
        raw["sensors"]["backup_aht"] = {**raw["sensors"]["aht20"], "bus": 2}
        cfg = Config.model_validate(raw)
        self.assertIn("backup_aht", cfg.active_sensors)
        raw["sensors"]["backup_aht"]["bus"] = 1
        with self.assertRaisesRegex(ValidationError, "konflikt"):
            Config.model_validate(raw)
        raw["sensors"]["backup_aht"]["enabled"] = False
        Config.model_validate(raw)
        raw["display"].update(bus=1, address=0x38)
        with self.assertRaisesRegex(ValidationError, "konflikt"):
            Config.model_validate(raw)

    def test_invalid_sensor(self):
        """Reject unsupported drivers, invalid bus settings and disabled sources."""
        raw = load_config(CONFIGS / "minimal.yaml").model_dump()
        for bad in ({"type": "am2302"}, {"address": 0x78}, {"bus": -1}, {"address": True},
                    {"enabled": False}):
            candidate = {**raw, "sensors": {"aht20": {**raw["sensors"]["aht20"], **bad}}}
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                Config.model_validate(candidate)
