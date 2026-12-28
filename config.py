"""Shared service configuration and validation without hardware or database access."""
import logging
import os
from argparse import ArgumentParser
from ipaddress import ip_address
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from yaml.constructor import ConstructorError

from sensors.registry import DRIVERS, UNITS

APP_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = Path("/etc/iot-sensors/config.yaml")
DEFAULT_DB = "/var/lib/iot-sensors/temperature.db"
Identifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Label = Annotated[str, Field(min_length=1, max_length=128)]
Seconds = Annotated[int, Field(ge=1, le=86400)]
Bus = Annotated[int, Field(ge=0, le=65535)]
Address = Annotated[int, Field(ge=0x08, le=0x77)]
Hours = Annotated[int, Field(ge=1, le=168)]


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        """Reject duplicate YAML keys before constructing a mapping."""
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ConstructorError(None, None, "Klucz YAML musi być tekstem", key_node.start_mark)
            if key in keys:
                raise ConstructorError(None, None, f"Powtórzony klucz YAML: {key}", key_node.start_mark)
            keys.add(key)
        return super().construct_mapping(node, deep=deep)


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True, str_strip_whitespace=True)


class Device(Section):
    id: Identifier
    name: Label
    location: Label
    timezone: str = "Europe/Warsaw"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        """Check that the configured IANA time zone is available."""
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise ValueError("nieznana strefa czasowa IANA") from error
        return value


class Storage(Section):
    database: str = DEFAULT_DB

    @field_validator("database")
    @classmethod
    def valid_path(cls, value):
        """Validate an absolute SQLite file path outside the checkout."""
        path = Path(value)
        if not (path.is_absolute() or PurePosixPath(value).is_absolute()) or "\x00" in value:
            raise ValueError("baza SQLite wymaga ścieżki bezwzględnej")
        resolved = path.resolve()
        if (value.endswith(("/", os.sep)) or path.name in ("", ".", "..")
                or resolved.is_relative_to(APP_DIR) or resolved.is_dir()):
            raise ValueError("wskaż plik bazy SQLite poza katalogiem aplikacji")
        return value

    @property
    def path(self):
        """Return the resolved SQLite file path."""
        return Path(self.database).resolve()


class Measurement(Section):
    interval_seconds: Seconds = 10
    stale_after_seconds: Seconds = 90

    @model_validator(mode="after")
    def check_staleness(self):
        """Require the freshness limit to exceed the sampling interval."""
        if self.stale_after_seconds <= self.interval_seconds:
            raise ValueError("stale_after_seconds musi być większe od interval_seconds")
        return self


class SensorConfig(Section):
    enabled: bool = True
    type: str
    name: Label
    bus: Bus
    address: Address

    @field_validator("type")
    @classmethod
    def supported_driver(cls, value):
        """Check that the sensor type has a registered driver."""
        if value not in DRIVERS:
            raise ValueError(f"nieznany sterownik: {value}")
        return value


class Api(Section):
    enabled: bool = True
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def valid_host(cls, value):
        """Validate and normalize the API bind address."""
        if "%" in value:
            raise ValueError("użyj adresu IP bez identyfikatora strefy")
        return str(ip_address(value))

    @property
    def local_url(self):
        """Build a local URL, using loopback for wildcard bind addresses."""
        address = ip_address(self.host)
        host = {4: "127.0.0.1", 6: "::1"}[address.version] if address.is_unspecified else self.host
        return f"http://{host if address.version == 4 else '[' + host + ']'}:{self.port}"


class History(Section):
    hours: Hours
    window_minutes: int = Field(ge=1, le=60)


def default_history():
    """Build the default dashboard ranges and smoothing windows."""
    return [History(hours=h, window_minutes=w) for h, w in
            ((1, 1), (6, 1), (12, 1), (24, 5), (48, 5), (168, 30))]


class Dashboard(Section):
    enabled: bool = True
    refresh_seconds: Seconds = 30
    history: list[History] = Field(default_factory=default_history, min_length=1)

    @field_validator("history")
    @classmethod
    def distinct_ranges(cls, value):
        """Reject repeated history ranges."""
        if len({item.hours for item in value}) != len(value):
            raise ValueError("powtórzony zakres godzin")
        return value


class Calculation(Section):
    enabled: bool = False


class PressureTrend(Calculation):
    window_hours: Hours = 6


class DewPointMargin(Section):
    warning_below_c: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    alarm_below_c: float = Field(default=2.0, ge=0, allow_inf_nan=False)
    hysteresis_c: float = Field(default=0.5, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_thresholds(self):
        """Require the alarm threshold to be lower than the warning threshold."""
        if self.alarm_below_c >= self.warning_below_c:
            raise ValueError("alarm_below_c musi być mniejsze od warning_below_c")
        return self


class Calculations(Section):
    dew_point: Calculation = Field(default_factory=Calculation)
    dew_point_margin: DewPointMargin = Field(default_factory=DewPointMargin)
    absolute_humidity: Calculation = Field(default_factory=Calculation)
    pressure_trend: PressureTrend = Field(default_factory=PressureTrend)


class Display(Section):
    enabled: bool = False
    driver: Literal["ssd1306"] = "ssd1306"
    bus: Bus = 3
    address: Address = 0x3C
    width: int = Field(default=128, ge=128, le=128)
    height: int = Field(default=64, ge=64, le=64)
    refresh_seconds: Seconds = 10


class Logging(Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


class Config(Section):
    config_version: int = Field(ge=1, le=1)
    device: Device
    storage: Storage = Field(default_factory=Storage)
    measurement: Measurement = Field(default_factory=Measurement)
    sensors: dict[Identifier, SensorConfig] = Field(default_factory=dict)
    sources: dict[str, Identifier] = Field(default_factory=dict)
    api: Api = Field(default_factory=Api)
    dashboard: Dashboard = Field(default_factory=Dashboard)
    calculations: Calculations = Field(default_factory=Calculations)
    display: Display = Field(default_factory=Display)
    logging: Logging = Field(default_factory=Logging)

    @field_validator("sensors", "sources", mode="before")
    @classmethod
    def exact_keys(cls, value):
        """Reject mapping keys with leading or trailing whitespace."""
        if isinstance(value, dict) and any(not isinstance(key, str) or key != key.strip() for key in value):
            raise ValueError("klucze muszą być tekstem bez początkowych i końcowych spacji")
        return value

    @property
    def active_sensors(self):
        """Return only the sensor instances enabled for sampling."""
        return {key: sensor for key, sensor in self.sensors.items() if sensor.enabled}

    def enabled_services(self):
        """Map systemd unit names to their enabled states."""
        return {
            "temperature.service": bool(self.active_sensors),
            "temperature-api.service": self.api.enabled,
            "temperature-display.service": self.display.enabled,
        }

    @model_validator(mode="after")
    def check_dependencies(self):
        """Check I²C address conflicts, measurement sources and component dependencies."""
        active = self.active_sensors
        addresses = {}
        devices = list(active.items())
        if self.display.enabled:
            devices.append(("display (OLED)", self.display))
        for key, device in devices:
            address = (device.bus, device.address)
            if address in addresses:
                raise ValueError(f"konflikt I²C {device.bus}/0x{device.address:02x}: {addresses[address]} i {key}")
            addresses[address] = key

        for metric, key in self.sources.items():
            if metric not in UNITS or key not in active or metric not in DRIVERS[active[key].type].metrics:
                raise ValueError(f"niepoprawne źródło {metric}: {key}")
        if (self.dashboard.enabled or self.display.enabled) and not self.api.enabled:
            raise ValueError("dashboard i OLED wymagają aktywnego API")
        if (self.calculations.dew_point.enabled or self.calculations.absolute_humidity.enabled):
            if not {"temperature", "humidity"} <= self.sources.keys():
                raise ValueError("obliczenia wilgotności wymagają źródeł temperatury i wilgotności")
        if self.calculations.pressure_trend.enabled and "pressure" not in self.sources:
            raise ValueError("trend ciśnienia wymaga źródła ciśnienia")
        return self


def load_config(path=None):
    """Load and validate YAML from an explicit path, the environment or the default location."""
    if path is None:
        path = os.environ.get("IOT_CONFIG_PATH", DEFAULT_CONFIG_PATH)
    with Path(path).open(encoding="utf-8-sig") as file:
        return Config.model_validate(yaml.load(file, Loader=UniqueKeyLoader))


def db_path():
    """Return the configured database path for callers such as legacy API routes."""
    return load_config().storage.path


def setup_logging(config):
    """Apply the configured Python log level and format."""
    logging.basicConfig(level=config.logging.level, format="%(levelname)s %(name)s: %(message)s")


def cli():
    """Validate the configuration or report which systemd units should run."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--validate", action="store_true")
    actions.add_argument("--enabled-services", action="store_true")
    actions.add_argument("--service-enabled", choices=(
        "temperature.service", "temperature-api.service", "temperature-display.service"))
    args = parser.parse_args()
    try:
        config = load_config(args.config)
    except (OSError, ValueError, yaml.YAMLError) as error:
        parser.exit(255, f"Błędna konfiguracja: {error}\n")
    services = config.enabled_services()
    if args.service_enabled:
        return 0 if services[args.service_enabled] else 1
    if args.enabled_services:
        for unit, enabled in services.items():
            if enabled:
                print(unit)
    else:
        print(f"Konfiguracja poprawna: {config.device.id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
