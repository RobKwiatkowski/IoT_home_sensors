from abc import ABC, abstractmethod


class Sensor(ABC):
    """Sterownik jednej instancji czujnika I²C."""

    def __init__(self, bus: int, address: int):
        self.bus = bus
        self.address = address
        self.device = None

    @abstractmethod
    def initialize(self) -> None:
        ...

    @abstractmethod
    def read(self) -> dict[str, float]:
        ...

    def close(self) -> None:
        if self.device is not None:
            device, self.device = self.device, None
            device.close()

    def open_bus(self):
        from smbus import SMBus

        return SMBus(self.bus)

    def open_raw(self):
        import fcntl

        device = open(f"/dev/i2c-{self.bus}", "r+b", buffering=0)
        try:
            fcntl.ioctl(device, 0x0703, self.address)  # I2C_SLAVE
        except BaseException:
            device.close()
            raise
        return device
