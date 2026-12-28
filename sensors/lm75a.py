from .base import Sensor


def lm_temperature(data):
    """Przelicz surowy odczyt LM75A na temperaturę w °C."""
    return (int.from_bytes(data, "big", signed=True) >> 5) * 0.125


class LM75A(Sensor):
    def initialize(self):
        self.device = self.open_bus()

    def read(self):
        data = self.device.read_i2c_block_data(self.address, 0, 2)
        if len(data) != 2:
            raise OSError("LM75A: niepełny odczyt")
        return {"temperature": lm_temperature(data)}
