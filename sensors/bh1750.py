import time

from .i2c import open_raw


def read_light(light):
    """Trigger a high-resolution BH1750 measurement and convert the result to lux."""
    light.write(b'\x20')
    time.sleep(.2)
    raw = light.read(2)
    if len(raw) != 2:
        raise OSError("Niepełny odczyt BH1750")
    return int.from_bytes(raw, 'big') / 1.2


class BH1750:
    def __init__(self, bus: int, address: int):
        """Store the bus and address for this BH1750 without opening I²C."""
        self.bus = bus
        self.address = address
        self.device = None

    def initialize(self):
        """Open the raw I²C connection to the BH1750."""
        self.device = open_raw(self.bus, self.address)

    def read(self):
        """Measure illuminance and return it in lux."""
        return {"illuminance": read_light(self.device)}

    def close(self):
        """Close the I²C handle if it is open and allow the sensor to be initialized again."""
        if self.device is not None:
            device, self.device = self.device, None
            device.close()
