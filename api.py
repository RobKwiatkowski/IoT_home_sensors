"""HTTP API and optional dashboard for a single station."""
import logging
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from calculations import calculate, condensation_status
from config import APP_DIR, Config, load_config
from database import (
    LEGACY_CHANNELS, channel_catalog, channels, configured_metrics, connect, is_fresh, latest, minute_rows,
    raw_rows, timestamp,
)
from sensors.registry import DRIVERS

log = logging.getLogger(__name__)
router = APIRouter()


def get_config(request: Request):
    """Return the settings loaded at application startup."""
    return request.app.state.config


Settings = Annotated[Config, Depends(get_config)]


def device_metadata(config):
    """Select the configuration fields the API exposes to clients."""
    metadata = config.device.model_dump()
    metadata["sensors"] = [
        {"id": key, "type": sensor.type, "name": sensor.name, "enabled": sensor.enabled,
         "metrics": list(DRIVERS[sensor.type].metrics)}
        for key, sensor in config.sensors.items()
    ]
    metadata["sources"] = config.sources
    metadata["stale_after_seconds"] = config.measurement.stale_after_seconds
    metadata["dashboard"] = {
        "refresh_seconds": config.dashboard.refresh_seconds,
        "history": [item.model_dump() for item in config.dashboard.history],
    }
    metadata["calculations"] = config.calculations.model_dump()
    return metadata


def read_measurements(config, db, registered):
    """Collect the latest reading per active sensor, keeping metrics from the same cycle."""
    result = {}
    for key, sensor in config.active_sensors.items():
        rows = {}
        for metric in DRIVERS[sensor.type].metrics:
            row = latest(db, registered.get((key, metric)))
            if row is not None:
                rows[metric] = row
        if rows:
            stamp = max((row[0] for row in rows.values()), key=timestamp)
            result[key] = {"timestamp": stamp, **{m: r[1] for m, r in rows.items() if r[0] == stamp}}
        else:
            result[key] = {"timestamp": None}
    return result


@router.get("/", include_in_schema=False)
def dashboard(config: Settings):
    """Serve the dashboard when it is enabled in the configuration."""
    if not config.dashboard.enabled:
        raise HTTPException(404, "Dashboard jest wyłączony")
    return FileResponse(APP_DIR / "dashboard" / "index.html", headers={"Cache-Control": "no-store"})


@router.get("/api/v1/device")
def device(config: Settings):
    """Return device metadata and dashboard settings."""
    return device_metadata(config)


@router.get("/api/v1/channels")
def device_channels(config: Settings) -> dict:
    """Return the raw channel catalog with stable IDs, including disabled channels."""
    try:
        with closing(connect(config)) as db:
            catalog = channel_catalog(db, config)
        registered = {(row["sensor_id"], row["metric"]) for row in catalog}
        if not set(configured_metrics(config, include_disabled=True)) <= registered:
            raise HTTPException(503, "Brak zarejestrowanych kanałów. Wykonaj migrację SQLite.")
    except sqlite3.Error as error:
        log.exception("Błąd odczytu katalogu kanałów")
        raise HTTPException(503, "Baza jest niedostępna") from error
    return {"device_id": config.device.id, "channels": catalog}


@router.get("/api/v1/measurements/latest")
def measurements_latest(request: Request, config: Settings):
    """Read current measurements and derived values in one database snapshot."""
    state = request.app.state
    # Read and classify in order so overlapping requests cannot rewind the hysteresis state.
    with state.dew_margin_lock:
        with closing(connect(config)) as db:
            db.execute("BEGIN")
            registered = channels(db, config.device.id)
            measurements = read_measurements(config, db, registered)
            calculated = calculate(config, db, registered, measurements, time.time())
        status = condensation_status(calculated["dew_point_margin"], state.condensation_status,
                                     config.calculations.dew_point_margin)
        if status is not None:
            state.condensation_status = status
        calculated["dew_point_margin_status"] = status
    return dict(device_id=config.device.id, measurements=measurements, calculated=calculated)


def history(db, channel, hours, since, margin=0):
    """Return minute statistics for the requested range or incremental cursor."""
    end = int(time.time()) // 60
    start = max(end - 60 * hours - margin, min(since, end))
    return dict(start=start, end=end, rows=minute_rows(db, channel, start * 60, end * 60))


@router.get("/api/v1/measurements/history")
def measurements_history(config: Settings, sensor: str, metric: str,
                         hours: int = Query(1, ge=1, le=168), since: int = Query(0, ge=0)):
    """Look up one sensor metric and return its completed minutes."""
    with closing(connect(config)) as db:
        channel = channels(db, config.device.id).get((sensor, metric))
        configured = config.sensors.get(sensor)
        if channel is None and (configured is None or metric not in DRIVERS[configured.type].metrics):
            raise HTTPException(404, "Nieznany kanał")
        return {
            "device_id": config.device.id, "sensor": sensor, "metric": metric,
            **history(db, channel, hours, since),
        }


@router.get("/api/v1/measurements/raw")
def measurements_raw(
    config: Settings,
    after_timestamp: str = Query(
        ..., pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|\+00:00)$",
    ),
    after_channel_id: int = Query(0, ge=0, le=2_147_483_647),
    limit: int = Query(1000, ge=1, le=1000),
) -> dict:
    """Read raw samples after a UTC timestamp and channel cursor."""
    try:
        stamp = datetime.fromisoformat(after_timestamp.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError as error:
        raise HTTPException(422, "Niepoprawny czas kursora UTC") from error
    try:
        with closing(connect(config)) as db:
            rows = raw_rows(db, config.device.id, stamp, after_channel_id, limit + 1)
    except sqlite3.Error as error:
        log.exception("Błąd odczytu surowych pomiarów")
        raise HTTPException(503, "Baza jest niedostępna") from error
    return {
        "device_id": config.device.id,
        "has_more": len(rows) > limit,
        "measurements": [
            {"channel_id": channel, "timestamp": sampled_at, "value": value, "unit": unit}
            for channel, sampled_at, value, unit in rows[:limit]
        ],
    }


@router.get("/api/v1/health")
def health(config: Settings):
    """Report sensor freshness and return HTTP 503 when storage is unusable."""
    try:
        with closing(connect(config)) as db:
            db.execute("BEGIN")
            db.execute("SELECT timestamp, device_id, sensor, metric, value, unit FROM all_measurements LIMIT 0")
            registered = channels(db, config.device.id)
            if not set(configured_metrics(config)) <= registered.keys():
                raise ValueError("Brak kanałów dla aktywnych czujników. Wykonaj migrację SQLite.")
            measurements = read_measurements(config, db, registered)
    except (sqlite3.Error, ValueError):
        log.exception("Błąd odczytu bazy przy sprawdzaniu stanu")
        return JSONResponse(status_code=503, content={"status": "critical"})

    now = time.time()
    statuses = {}
    for key, sensor in config.sensors.items():
        if not sensor.enabled:
            statuses[key] = "disabled"
            continue
        row = measurements[key]
        fresh = is_fresh(row["timestamp"], now, config.measurement.stale_after_seconds)
        if not fresh:
            statuses[key] = "unavailable"
        elif not all(metric in row for metric in DRIVERS[sensor.type].metrics):
            statuses[key] = "partial"
        else:
            statuses[key] = "ok"

    active = [status for status in statuses.values() if status != "disabled"]
    if active and all(status == "ok" for status in active):
        status = "ok"
    elif any(status in ("ok", "partial") for status in active):
        status = "partial"
    else:
        status = "no_data"
    return dict(status=status, sensors=statuses)


def legacy_rows(db, registered):
    """Read the standard channels in the order expected by legacy clients."""
    return [
        latest(db, registered.get((channel.sensor_id, channel.metric)))
        for channel in LEGACY_CHANNELS
    ]


@router.get("/station/latest")
def station_latest(config: Settings):
    """Return the current readings in the legacy six-slot format."""
    with closing(connect(config)) as db:
        db.execute("BEGIN")
        return legacy_rows(db, channels(db, config.device.id))


def legacy_history(config, legacy, hours, since, margin=0):
    """Translate a legacy channel into the current device's database channel."""
    with closing(connect(config)) as db:
        registered = channels(db, config.device.id)
        channel = registered.get((legacy.sensor_id, legacy.metric))
        return history(db, channel, hours, since, margin)


@router.get("/station/history")
def station_history(config: Settings, channel: int = Query(..., ge=2, le=6),
                    hours: int = Query(1, ge=1, le=168), since: int = Query(0, ge=0)):
    """Return completed minutes for legacy channels 2 through 6."""
    return legacy_history(config, LEGACY_CHANNELS[channel - 1], hours, since, margin=4)


@router.get("/dashboard-minutes")
def minutes(config: Settings, hours: int = Query(1, ge=1, le=168), since: int = Query(0, ge=0)):
    """Return the legacy LM75A temperature history."""
    return legacy_history(config, LEGACY_CHANNELS[0], hours, since)


@router.get("/station/summary")
def summary(config: Settings):
    """Return legacy readings together with the configured derived values."""
    with closing(connect(config)) as db:
        db.execute("BEGIN")
        registered = channels(db, config.device.id)
        rows = legacy_rows(db, registered)
        measurements = read_measurements(config, db, registered)
        values = calculate(config, db, registered, measurements, time.time())
    return dict(rows=rows, dew=values["dew_point"], absolute=values["absolute_humidity"], slope=values["pressure_trend"])


def create_app(config=None):
    """Build the FastAPI application and attach its routes."""

    @asynccontextmanager
    async def lifespan(app):
        """Load the settings once at startup and reject a disabled API."""
        settings = config if config is not None else load_config()
        if not settings.api.enabled:
            raise RuntimeError("API jest wyłączone w konfiguracji")
        app.state.config = settings
        app.state.dew_margin_lock = Lock()
        app.state.condensation_status = None
        yield

    app = FastAPI(title="IoT Home Sensors", version="4.0", lifespan=lifespan)
    app.include_router(router)

    if (APP_DIR / "legacy_v3.py").is_file():
        from legacy_v3 import app as previous

        paths = {route.path for route in app.routes}
        app.router.routes.extend(route for route in previous.routes if route.path not in paths)
    return app


def main():
    """Start one Uvicorn worker using the configured bind address and port."""
    config = load_config()
    if config.api.enabled:
        import uvicorn

        uvicorn.run(create_app(config), host=config.api.host, port=config.api.port,
                    workers=1, log_level=config.logging.level.lower())


if __name__ == "__main__":
    main()
else:
    app = create_app()
