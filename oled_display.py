"""Optional SSD1306 OLED display with the 128 × 64 layout B."""
import json
import logging
import math
import signal
import time
from functools import lru_cache
from threading import Event
from urllib.request import ProxyHandler, build_opener

from config import load_config, setup_logging
from database import is_fresh

log = logging.getLogger(__name__)


def readings(config, opener, now=None):
    """Read fresh temperature, humidity and pressure from the configured API sources."""
    with opener.open(config.api.local_url + "/api/v1/measurements/latest", timeout=5) as response:
        measurements = json.load(response)["measurements"]
    now = time.time() if now is None else now

    def value(metric, low, high):
        """Return a reading only when it is fresh, finite and within the display range."""
        row = measurements.get(config.sources.get(metric), {})
        reading = row.get(metric)
        if (isinstance(reading, (int, float)) and math.isfinite(reading) and low <= reading <= high
                and is_fresh(row.get("timestamp"), now, config.measurement.stale_after_seconds)):
            return reading
        return None

    return value("temperature", -50, 125), value("humidity", 0, 100), value("pressure", 300, 1100)


@lru_cache(maxsize=24)
def font(size):
    """Load and cache the display font at the requested size."""
    from PIL import ImageFont

    return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', size)


def frame(temp, humidity, pressure):
    """Render the 128 × 64 monochrome frame, using dashes for missing values."""
    from PIL import Image, ImageDraw

    image = Image.new('1', (128, 64))
    draw = ImageDraw.Draw(image)

    def label(box, text, size):
        """Center a label in its box and reduce its font size until it fits."""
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
    """Refresh the enabled OLED and clear it before exiting."""
    config = load_config()
    setup_logging(config)
    display = config.display
    if not display.enabled:
        return

    from luma.core.interface.serial import i2c
    from luma.oled.device import ssd1306

    stopped = Event()

    def stop(signum, frame):
        """Wake the display loop so it can clear the screen and stop."""
        stopped.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    opener = build_opener(ProxyHandler({}))
    device = ssd1306(i2c(port=display.bus, address=display.address),
                     width=display.width, height=display.height)
    last = None
    last_error = -math.inf
    try:
        while not stopped.is_set():
            try:
                values = readings(config, opener)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                now = time.monotonic()
                if now - last_error >= 60:
                    log.warning("API: %s", error)
                    last_error = now
                values = (None, None, None)
            if stopped.is_set():
                break
            image = frame(*values)
            pixels = image.tobytes()
            if pixels != last:
                device.display(image)
                last = pixels
            stopped.wait(display.refresh_seconds)
    finally:
        try:
            device.clear()
        finally:
            device.hide()


if __name__ == "__main__":
    main()
