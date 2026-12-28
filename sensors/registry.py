from dataclasses import dataclass

from .aht20 import AHT20
from .base import Sensor
from .bh1750 import BH1750
from .bmp280 import BMP280
from .lm75a import LM75A


@dataclass(frozen=True)
class Driver:
    sensor_class: type[Sensor]
    metrics: tuple[str, ...]


DRIVERS = {
    "lm75a": Driver(LM75A, ("temperature",)),
    "aht20": Driver(AHT20, ("temperature", "humidity")),
    "bmp280": Driver(BMP280, ("temperature", "pressure")),
    "bh1750": Driver(BH1750, ("illuminance",)),
}

UNITS = {"temperature": "°C", "humidity": "%", "pressure": "hPa", "illuminance": "lx"}
