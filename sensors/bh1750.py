import time

from .base import Sensor


def read_light(light):
    """Wykonaj odczyt BH1750 i zwróć natężenie oświetlenia w luksach."""
    light.write(b'\x20')
    time.sleep(.2)
    raw = light.read(2)
    if len(raw) != 2:
        raise OSError("Niepełny odczyt BH1750")
    return int.from_bytes(raw, 'big') / 1.2


class BH1750(Sensor):
    def initialize(self):
        self.device = self.open_raw()

    def read(self):
        return {"illuminance": read_light(self.device)}
