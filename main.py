import math
import struct
import time
from contextlib import closing
from datetime import datetime

LM75A, AHT20, BMP280 = 0x48, 0x38, 0x77
I2C_SLAVE = 0x0703


def lm_temperature(data):
    """Przelicz surowy odczyt LM75A na temperaturę w °C."""
    return (int.from_bytes(data, "big", signed=True) >> 5) * 0.125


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


def calibration(data):
    """Odczytaj współczynniki kalibracyjne BMP280 z 24 bajtów."""
    if len(data) != 24 or not any(data) or all(b == 255 for b in data):
        raise ValueError("BMP280: błędne dane kalibracji")
    return struct.unpack("<HhhHhhhhhhhh", bytes(data))


def decode_bmp(data, coefficients):
    # Algorytm zmiennoprzecinkowy z dokumentacji Bosch BMP280.
    """Przelicz odczyt BMP280 na temperaturę w °C i ciśnienie w hPa przy użyciu kalibracji."""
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


import os
import sqlite3
from pathlib import Path
from datetime import timezone

INTERVAL = 10
DB = Path(__file__).with_name('temperature.db')


def read_light(light):
    """Wykonaj odczyt BH1750 i zwróć natężenie oświetlenia w luksach."""
    light.write(b'\x20')
    time.sleep(.2)
    raw = light.read(2)
    if len(raw) != 2:
        raise OSError("Niepełny odczyt BH1750")
    return int.from_bytes(raw, 'big') / 1.2


def sample(bus, aht, state, light):
    """Pobierz pomiary z czujników i zwróć poprawne odczyty według numeru kanału."""
    values = {}
    try:
        if not state.get("aht"):
            if not bus.read_byte(AHT20) & 8:
                aht.write(bytes.fromhex("BE 08 00"))
                time.sleep(.05)
            state["aht"] = True
        aht.write(bytes.fromhex("AC 33 00"))
        ta = True
    except OSError as e:
        print("AHT20:", e)
        state["aht"] = ta = False
    try:
        if "coeff" not in state:
            if bus.read_byte_data(BMP280, 0xD0) != 0x58:
                raise ValueError("ID różne od 0x58")
            state["coeff"] = calibration(bus.read_i2c_block_data(BMP280, 0x88, 24))
        bus.write_byte_data(BMP280, 0xF4, 0x25)
    except (OSError, ValueError) as e:
        print("BMP280:", e)
        state.pop("coeff", None)
    time.sleep(.1)
    if ta:
        try:
            t, rh = decode_aht(aht.read(7))
            values[2], values[3] = t, rh
        except (OSError, ValueError) as e:
            print("AHT20:", e)
            state["aht"] = False
    if "coeff" in state:
        try:
            if bus.read_byte_data(BMP280, 0xF3) & 8:
                raise TimeoutError("pomiar w toku")
            raw = bus.read_i2c_block_data(BMP280, 0xF7, 6)
            values[4], values[5] = decode_bmp(raw, state["coeff"])
        except (OSError, ValueError) as e:
            print("BMP280:", e)
            state.pop("coeff", None)
    try:
        raw = bus.read_i2c_block_data(LM75A, 0, 2)
        if len(raw) != 2:
            raise ValueError("brak danych")
        values[1] = lm_temperature(raw)
    except (OSError, ValueError) as e:
        print("LM75A:", e)
    try:
        values[6] = read_light(light)
    except OSError as e:
        print("BH1750:", e)
    return values


def save(db, stamp, values):
    """Zapisz dostępne odczyty z jednego cyklu w jednej transakcji."""
    with db:
        if 1 in values:
            db.execute("INSERT INTO measurements(timestamp,temperature) VALUES (?,?)",
                       (stamp,values[1]))
        db.executemany("INSERT INTO sensor_values(channel_id,timestamp,value) VALUES (?,?,?)",
                       [(k,stamp,v) for k,v in values.items() if k != 1])


def run(probe=False):
    """Sprawdź odczyty I²C w trybie próbnym lub zapisuj pomiary co 10 sekund."""
    import fcntl
    from smbus import SMBus
    with closing(SMBus(1)) as bus, open('/dev/i2c-1','r+b',buffering=0) as aht, \
            open('/dev/i2c-1','r+b',buffering=0) as light:
        fcntl.ioctl(light,I2C_SLAVE,0x23)
        fcntl.ioctl(aht,I2C_SLAVE,AHT20)
        time.sleep(.05)
        state = {}
        if probe:
            for _ in range(3):
                v = sample(bus,aht,state,light)
                if len(v)==6:
                    print('Test I²C OK:',v)
                    return
                time.sleep(2)
            raise RuntimeError("Brak kompletu pomiarów")
        with closing(sqlite3.connect(DB.as_uri()+'?mode=rw',uri=True,timeout=10)) as db:
            db.execute('PRAGMA foreign_keys=ON')
            while True:
                start = time.monotonic()
                stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
                values = sample(bus,aht,state,light)
                save(db,stamp,values)
                if len(values)!=6:
                    print(stamp,'Niepełny cykl:',values)
                time.sleep(max(0,INTERVAL-time.monotonic()+start))


if __name__ == '__main__':
    import sys
    run("--probe" in sys.argv)
