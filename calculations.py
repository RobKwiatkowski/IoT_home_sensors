from math import exp, isfinite, log
from statistics import linear_regression

from database import is_fresh, minute_rows


def derived(t, rh):
    """Calculate dew point in °C and absolute humidity in g/m³ with the Magnus formula."""
    if not isfinite(t) or t <= -243.12 or not 0 <= rh <= 100:
        return None, None
    if rh == 0:
        return None, 0
    g = log(rh/100) + 17.62*t/(243.12+t)
    return 243.12*g/(17.62-g), 216.7*6.112*exp(g)/(273.15+t)


def trend(db, channel, now, hours):
    """Fit a pressure slope in hPa per hour when enough minutes of data are available."""
    minutes = hours * 60
    rows = minute_rows(db, channel, int(now) - hours * 3600, int(now), inclusive=True)
    if len(rows) < minutes * 0.9 or rows[-1][0] - rows[0][0] < minutes - 6:
        return None
    first = rows[0][0]
    return linear_regression([(row[0] - first) / 60 for row in rows], [row[1] for row in rows]).slope


def condensation_status(margin, previous, settings):
    """Classify a dew point margin, adding hysteresis only when risk decreases."""
    if margin is None:
        return None
    alarm = settings.alarm_below_c
    warning = settings.warning_below_c
    if previous == "alarm":
        alarm += settings.hysteresis_c
    if previous in ("warning", "alarm"):
        warning += settings.hysteresis_c
    if margin < alarm:
        return "alarm"
    if margin < warning:
        return "warning"
    return "normal"


def calculate(config, db, registered, measurements, now):
    """Calculate enabled metrics from fresh readings at the configured sources."""
    settings = config.calculations
    result = dict(dew_point=None, dew_point_margin=None, absolute_humidity=None, pressure_trend=None)
    if settings.dew_point.enabled or settings.absolute_humidity.enabled:
        temperature = measurements.get(config.sources["temperature"], {})
        humidity = measurements.get(config.sources["humidity"], {})
        stamp = temperature.get("timestamp")
        if (stamp == humidity.get("timestamp")
                and is_fresh(stamp, now, config.measurement.stale_after_seconds)
                and "temperature" in temperature and "humidity" in humidity):
            dew, absolute = derived(temperature["temperature"], humidity["humidity"])
            if settings.dew_point.enabled:
                result["dew_point"] = dew
                if dew is not None:
                    result["dew_point_margin"] = temperature["temperature"] - dew
            if settings.absolute_humidity.enabled:
                result["absolute_humidity"] = absolute
    if settings.pressure_trend.enabled:
        sensor = config.sources["pressure"]
        pressure = measurements.get(sensor, {})
        if "pressure" in pressure and is_fresh(pressure["timestamp"], now, config.measurement.stale_after_seconds):
            result["pressure_trend"] = trend(db, registered.get((sensor, "pressure")), now,
                                             settings.pressure_trend.window_hours)
    return result
