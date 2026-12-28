import time

from .i2c import open_raw


def crc8(data):
    """Calculate the CRC-8 checksum for an AHT20 data frame."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x31 if crc & 0x80 else 0)) & 0xFF
    return crc


def decode_aht(data):
    """Validate the AHT20 frame and return temperature in °C and relative humidity as a percentage."""
    if len(data) != 7 or crc8(data[:6]) != data[6]:
        raise ValueError("AHT20: niepełna ramka lub błąd CRC")
    if data[0] & 0x80 or not data[0] & 0x08:
        raise ValueError("AHT20: zajęty lub brak kalibracji")
    humidity = int.from_bytes(data[1:4], "big") >> 4
    temperature = int.from_bytes(data[3:6], "big") & 0xFFFFF
    return temperature * 200 / 2**20 - 50, humidity * 100 / 2**20


class AHT20:
    def __init__(self, bus: int, address: int):
        """Store the bus and address for this AHT20 without opening I²C."""
        self.bus = bus
        self.address = address
        self.device = None

    def initialize(self):
        """Open the AHT20 and issue its initialization command if it reports no calibration."""
        self.device = open_raw(self.bus, self.address)
        time.sleep(0.05)
        status = self.device.read(1)
        if len(status) != 1:
            raise OSError("AHT20: brak statusu")
        if not status[0] & 8:
            self.device.write(bytes.fromhex("BE 08 00"))
            time.sleep(0.05)

    def read(self):
        """Trigger a measurement, wait for conversion and decode the returned frame."""
        self.device.write(bytes.fromhex("AC 33 00"))
        time.sleep(0.1)
        temperature, humidity = decode_aht(self.device.read(7))
        return {"temperature": temperature, "humidity": humidity}

    def close(self):
        """Close the I²C handle if it is open and allow the sensor to be initialized again."""
        if self.device is not None:
            device, self.device = self.device, None
            device.close()
