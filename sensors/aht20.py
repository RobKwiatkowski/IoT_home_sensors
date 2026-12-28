import time

from .base import Sensor


def crc8(data):
    """Oblicz sumę kontrolną CRC-8 używaną przez AHT20."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x31 if crc & 0x80 else 0)) & 0xFF
    return crc


def decode_aht(data):
    """Sprawdź ramkę AHT20 i zwróć temperaturę w °C oraz wilgotność względną w procentach."""
    if len(data) != 7 or crc8(data[:6]) != data[6]:
        raise ValueError("AHT20: niepełna ramka lub błąd CRC")
    if data[0] & 0x80 or not data[0] & 0x08:
        raise ValueError("AHT20: zajęty lub brak kalibracji")
    humidity = int.from_bytes(data[1:4], "big") >> 4
    temperature = int.from_bytes(data[3:6], "big") & 0xFFFFF
    return temperature * 200 / 2**20 - 50, humidity * 100 / 2**20


class AHT20(Sensor):
    def initialize(self):
        self.device = self.open_raw()
        time.sleep(0.05)
        status = self.device.read(1)
        if len(status) != 1:
            raise OSError("AHT20: brak statusu")
        if not status[0] & 8:
            self.device.write(bytes.fromhex("BE 08 00"))
            time.sleep(0.05)

    def read(self):
        self.device.write(bytes.fromhex("AC 33 00"))
        time.sleep(0.1)
        temperature, humidity = decode_aht(self.device.read(7))
        return {"temperature": temperature, "humidity": humidity}
