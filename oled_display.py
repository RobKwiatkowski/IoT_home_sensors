"""OLED 128x64, wariant B. Uruchom przez python3 oled_display.py."""
import json
import math
import signal
import time
from datetime import datetime
from functools import lru_cache
from threading import Event
from urllib.request import urlopen
from PIL import Image, ImageDraw, ImageFont

URL = 'http://127.0.0.1:8000/station/summary'


def readings():
    with urlopen(URL, timeout=5) as response:
        rows = json.load(response)['rows']
    now = time.time()

    def value(index, low, high):
        try:
            stamp, v = rows[index]
            age = now - datetime.fromisoformat(stamp).timestamp()
            if -5 <= age < 90 and math.isfinite(v) and low <= v <= high:
                return v
        except (ValueError, TypeError, IndexError, KeyError, OverflowError):
            pass
        return None

    return value(1, -50, 125), value(2, 0, 100), value(4, 300, 1100)


@lru_cache(maxsize=24)
def font(size):
    return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', size)


def frame(temp, humidity, pressure):
    image = Image.new('1', (128, 64))
    draw = ImageDraw.Draw(image)

    def label(box, text, size):
        x, y, w, h = box
        for n in range(size, 5, -1):
            face = font(n)
            a, b, c, e = draw.textbbox((0, 0), text, font=face)
            if c-a <= w and e-b <= h:
                pos = (x+(w-c+a)//2-a, y+(h-e+b)//2-b)
                draw.text(pos, text, font=face, fill=1)
                return
        raise ValueError(text)

    t = '--,-' if temp is None else f'{temp:.1f}'.replace('.', ',')
    rh = '--' if humidity is None else f'{humidity:.0f}'
    p = '----' if pressure is None else f'{pressure:.0f}'
    label((1, 0, 126, 33), t+'°C', 33)
    draw.line((1, 34, 126, 34), 1)
    draw.polygon([(9,40),(3,50),(3,54),(6,57),(12,57),(15,54),(15,50)], 1)
    draw.line((6,51,6,53,8,55), 0)
    label((18, 36, 45, 26), rh+'%', 16)
    draw.line((65, 40, 65, 58), 1)
    label((67, 36, 60, 16), p, 17)
    label((67, 52, 60, 11), 'hPa', 9)
    return image


def main():
    """Wyświetlaj pomiary i wygaszaj ekran przy zatrzymaniu usługi."""
    from luma.core.interface.serial import i2c
    from luma.oled.device import ssd1306

    stopped = Event()

    def stop(signum, frame):
        """Poproś pętlę o zakończenie po SIGTERM."""
        stopped.set()

    signal.signal(signal.SIGTERM, stop)
    device = ssd1306(i2c(port=3, address=0x3C), width=128, height=64)
    last = None
    try:
        while not stopped.is_set():
            try:
                values = readings()
            except (OSError, ValueError, KeyError, TypeError) as error:
                print('API:', error, flush=True)
                values = (None, None, None)
            if stopped.is_set():
                break
            image = frame(*values)
            if image.tobytes() != last:
                device.display(image)
                last = image.tobytes()
            stopped.wait(10)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            device.clear()
        finally:
            device.hide()


if __name__ == '__main__':
    main()
