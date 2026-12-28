import struct
import time

from .i2c import open_bus


def calibration(data):
    """Decode the Bosch calibration coefficients from the 24-byte register block."""
    if len(data) != 24 or not any(data) or all(b == 255 for b in data):
        raise ValueError("BMP280: błędne dane kalibracji")
    return struct.unpack("<HhhHhhhhhhhh", bytes(data))


def decode_bmp(data, coefficients):
    """Compensate raw BMP280 readings to obtain temperature in °C and pressure in hPa."""
    # Use the floating-point compensation algorithm from the Bosch BMP280 datasheet.
    t1,t2,t3,p1,p2,p3,p4,p5,p6,p7,p8,p9 = coefficients
    adc_p = int.from_bytes(data[:3], "big") >> 4
    adc_t = int.from_bytes(data[3:], "big") >> 4
    if len(data) != 6 or 0x80000 in (adc_t, adc_p):
        raise ValueError("BMP280: brak pomiaru")
    fine = (adc_t / 16384 - t1 / 1024) * t2
    fine += (adc_t / 131072 - t1 / 8192)**2 * t3
    x = fine / 2 - 64000
    offset = (x*x*p6 / 32768 + x*p5*2) / 4 + p4*65536
    scale = (1 + (p3*x*x / 524288 + p2*x) / 524288 / 32768) * p1
    if scale == 0:
        raise ValueError("BMP280: zerowa czułość")
    p = (1048576 - adc_p - offset / 4096) * 6250 / scale
    p += (p9*p*p / 2147483648 + p8*p / 32768 + p7) / 16
    return fine / 5120, p / 100


class BMP280:
    def __init__(self, bus: int, address: int):
        """Store the bus and address for this BMP280 without opening I²C."""
        self.bus = bus
        self.address = address
        self.device = None

    def initialize(self):
        """Verify the chip ID and load its factory calibration coefficients."""
        self.device = open_bus(self.bus)
        if self.device.read_byte_data(self.address, 0xD0) != 0x58:
            raise ValueError("BMP280: ID różne od 0x58")
        self.coefficients = calibration(self.device.read_i2c_block_data(self.address, 0x88, 24))

    def read(self):
        """Trigger a forced measurement and compensate the temperature and pressure readings."""
        self.device.write_byte_data(self.address, 0xF4, 0x25)
        time.sleep(0.1)
        if self.device.read_byte_data(self.address, 0xF3) & 8:
            raise TimeoutError("BMP280: pomiar w toku")
        data = self.device.read_i2c_block_data(self.address, 0xF7, 6)
        temperature, pressure = decode_bmp(data, self.coefficients)
        return {"temperature": temperature, "pressure": pressure}

    def close(self):
        """Close the I²C handle if it is open and allow the sensor to be initialized again."""
        if self.device is not None:
            device, self.device = self.device, None
            device.close()
