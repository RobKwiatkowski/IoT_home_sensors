"""SQLite operations shared by the recorder and API."""
from dataclasses import dataclass
from datetime import datetime, timezone
import sqlite3

from sensors.registry import DRIVERS


@dataclass(frozen=True)
class LegacyChannel:
    number: int
    sensor: str
    metric: str

    @property
    def sensor_id(self):
        """Return the configuration key corresponding to a legacy sensor label."""
        return self.sensor.lower()


LEGACY_DEVICE = "pizerow"
LEGACY_CHANNELS = (
    LegacyChannel(1, "LM75A", "temperature"),
    LegacyChannel(2, "AHT20", "temperature"),
    LegacyChannel(3, "AHT20", "humidity"),
    LegacyChannel(4, "BMP280", "temperature"),
    LegacyChannel(5, "BMP280", "pressure"),
    LegacyChannel(6, "BH1750", "illuminance"),
)


def storage_sensor(device_id, sensor_id, metric):
    """Translate standard legacy keys into the sensor names stored in SQLite."""
    if device_id == LEGACY_DEVICE:
        for legacy in LEGACY_CHANNELS:
            if sensor_id == legacy.sensor_id and metric == legacy.metric:
                return legacy.sensor
    return sensor_id


def connect(config, mode="ro"):
    """Open SQLite in the requested access mode and enable foreign key checks."""
    db = sqlite3.connect(config.storage.path.as_uri() + f"?mode={mode}", uri=True, timeout=10)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def configured_metrics(config):
    """Yield every metric belonging to an enabled sensor instance."""
    for sensor_id, sensor in config.active_sensors.items():
        for metric in DRIVERS[sensor.type].metrics:
            yield sensor_id, metric


def channels(db, device_id):
    """Map the current device's sensor and metric pairs to database channels."""
    return {
        (sensor.lower(), metric): number
        for number, sensor, metric in db.execute(
            "SELECT id, sensor, metric FROM sensor_channels WHERE device_id=?", (device_id,)
        )
    }


def save(db, registered, stamp, readings):
    """Write all valid readings from one cycle in a single transaction."""
    values = [
        (registered[sensor_id, metric], stamp, value)
        for sensor_id, measurement in readings.items()
        for metric, value in measurement.items()
    ]
    with db:
        db.executemany("INSERT INTO sensor_values(channel_id, timestamp, value) VALUES (?, ?, ?)", values)


def iso_seconds(seconds):
    """Format Unix seconds as an ISO 8601 timestamp in UTC."""
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def latest(db, channel):
    """Fetch the most recent stored reading for a channel, if it exists."""
    if channel is None:
        return None
    return db.execute(
        "SELECT timestamp, value FROM sensor_values WHERE channel_id=? ORDER BY timestamp DESC LIMIT 1",
        (channel,),
    ).fetchone()


def raw_rows(
    db: sqlite3.Connection, device_id: str, after_timestamp: str, after_channel_id: int, limit: int,
) -> list[tuple[int, str, float, str]]:
    """Read a stable page ordered by timestamp and the channel within that timestamp."""
    return db.execute(
        """SELECT v.channel_id, v.timestamp, v.value, c.unit
           FROM sensor_channels c JOIN sensor_values v ON v.channel_id = c.id
           WHERE c.device_id = ? AND v.timestamp >= ?
                 AND (v.timestamp > ? OR v.channel_id > ?)
           ORDER BY v.timestamp, v.channel_id LIMIT ?""",
        (device_id, after_timestamp, after_timestamp, after_channel_id, limit),
    ).fetchall()


def minute_rows(db, channel, first_second, end_second, *, inclusive=False):
    """Aggregate raw readings into minute averages, counts, minima and maxima."""
    if channel is None:
        return []
    end_operator = "<=" if inclusive else "<"
    bounds = (iso_seconds(first_second), iso_seconds(end_second))
    sql = f"""SELECT unixepoch(timestamp)/60 AS m, avg(value), count(*), min(value), max(value)
              FROM sensor_values WHERE channel_id=? AND timestamp>=? AND timestamp{end_operator}?
              GROUP BY m ORDER BY m"""
    return db.execute(sql, (channel, *bounds)).fetchall()


def timestamp(value):
    """Convert a stored ISO timestamp to Unix seconds, treating naive timestamps as UTC."""
    dt = datetime.fromisoformat(value)
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def is_fresh(stamp, now, max_age):
    """Check a timestamp against the freshness limit with five seconds of clock tolerance."""
    try:
        return -5 <= now - timestamp(stamp) < max_age
    except (TypeError, ValueError, OverflowError):
        return False
