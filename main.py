"""Read enabled sensors and save each sampling cycle as one transaction."""
import argparse
import logging
import math
import signal
import time
from contextlib import closing
from datetime import datetime, timezone
from threading import Event

from config import load_config, setup_logging
from database import channels, configured_metrics, connect, save
from sensors.registry import DRIVERS

log = logging.getLogger(__name__)


class Recorder:
    def __init__(self, config, clock=time.monotonic):
        """Construct enabled sensor drivers without opening any I²C connections."""
        self.sensors = {
            key: DRIVERS[sensor.type].sensor_class(sensor.bus, sensor.address)
            for key, sensor in config.active_sensors.items()
        }
        self.clock = clock
        self.ready = set()
        self.last_error = {}

    def close_sensor(self, key):
        """Mark a sensor for reinitialization and release its connection."""
        self.ready.discard(key)
        try:
            self.sensors[key].close()
        except OSError:
            log.debug("Błąd zamykania %s", key, exc_info=True)

    def sample(self):
        """Read each sensor independently and rate-limit repeated failure messages."""
        readings = {}
        for key, sensor in self.sensors.items():
            try:
                if key not in self.ready:
                    sensor.initialize()
                    self.ready.add(key)
                values = sensor.read()
                if not all(math.isfinite(value) for value in values.values()):
                    raise ValueError("pomiar spoza zakresu liczb skończonych")
            except (OSError, ValueError) as error:
                self.close_sensor(key)
                now = self.clock()
                if now - self.last_error.get(key, -math.inf) >= 60:
                    log.warning("%s: %s", key, error)
                    self.last_error[key] = now
                continue
            if key in self.last_error:
                del self.last_error[key]
                log.info("%s: odczyt przywrócony", key)
            readings[key] = values
        return readings

    def close(self):
        """Release the connections opened by all sensor drivers."""
        for key in self.sensors:
            self.close_sensor(key)


def run(config, stopped, probe=False):
    """Probe the sensors or save each cycle on a monotonic schedule until stopped."""
    if not config.active_sensors:
        return
    recorder = Recorder(config)
    try:
        if probe:
            for _ in range(3):
                if stopped.is_set():
                    return
                values = recorder.sample()
                if values.keys() == recorder.sensors.keys():
                    print("Test I²C OK:", values)
                    return
                stopped.wait(2)
            raise RuntimeError("Brak pomiarów z części aktywnych czujników")
        with closing(connect(config, "rw")) as db:
            registered = channels(db, config.device.id)
            if not set(configured_metrics(config)) <= registered.keys():
                raise RuntimeError("Brak kanałów dla aktywnych czujników. Wykonaj migrację SQLite.")
            while not stopped.is_set():
                started = time.monotonic()
                stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
                save(db, registered, stamp, recorder.sample())
                stopped.wait(max(0, started + config.measurement.interval_seconds - time.monotonic()))
    finally:
        recorder.close()


def main():
    """Load settings, register signal handlers and start the recorder."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    config = load_config()
    setup_logging(config)
    stopped = Event()

    def stop(signum, frame):
        """Ask the recording loop to stop after the current cycle."""
        stopped.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    run(config, stopped, args.probe)


if __name__ == "__main__":
    main()
