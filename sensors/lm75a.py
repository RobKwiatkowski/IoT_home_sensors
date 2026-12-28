from .i2c import open_bus


def lm_temperature(data):
    """Convert the signed LM75A register value to degrees Celsius."""
    return (int.from_bytes(data, "big", signed=True) >> 5) * 0.125


class LM75A:
    def __init__(self, bus: int, address: int):
        """Store the bus and address for this LM75A without opening I²C."""
        self.bus = bus
        self.address = address
        self.device = None

    def initialize(self):
        """Open the SMBus connection used for LM75A register reads."""
        self.device = open_bus(self.bus)

    def read(self):
        """Read and decode the two-byte temperature register."""
        data = self.device.read_i2c_block_data(self.address, 0, 2)
        if len(data) != 2:
            raise OSError("LM75A: niepełny odczyt")
        return {"temperature": lm_temperature(data)}

    def close(self):
        """Close the I²C handle if it is open and allow the sensor to be initialized again."""
        if self.device is not None:
            device, self.device = self.device, None
            device.close()
