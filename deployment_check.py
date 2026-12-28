"""Check service readiness and fresh recordings, including deployments without an API."""
from argparse import ArgumentParser
from contextlib import closing
import json
import sqlite3
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

from config import load_config
from database import channels, configured_metrics, connect, latest, timestamp


def check(config, cutoff, opener):
    """Verify the database and a new recording cycle, then check the enabled HTTP routes."""
    metrics = list(configured_metrics(config))
    with closing(connect(config)) as db:
        registered = channels(db, config.device.id)
        db.execute("SELECT timestamp, device_id, sensor, metric, value, unit FROM all_measurements LIMIT 0")
        missing = set(metrics) - registered.keys()
        if missing:
            raise ValueError(f"Niezarejestrowane kanały: {sorted(missing)}")
        rows = [latest(db, registered[key]) for key in metrics]
        if metrics and not any(row and timestamp(row[0]) >= cutoff for row in rows):
            raise ValueError("Brak nowego pomiaru z aktywnych czujników")

    if not config.api.enabled:
        return

    def get(path):
        """Fetch and decode JSON from a local API route."""
        with opener.open(config.api.local_url + path, timeout=5) as response:
            return json.load(response)

    if get("/api/v1/device")["id"] != config.device.id:
        raise ValueError("API zwraca inne urządzenie")
    if get("/api/v1/health")["status"] not in ("ok", "partial", "no_data"):
        raise ValueError("API zgłasza awarię")
    if get("/api/v1/measurements/latest")["device_id"] != config.device.id:
        raise ValueError("Nieprawidłowa odpowiedź aktualnych pomiarów")
    if metrics:
        sensor, metric = metrics[0]
        query = urlencode({"sensor": sensor, "metric": metric, "hours": 1})
        if not isinstance(get("/api/v1/measurements/history?" + query)["rows"], list):
            raise ValueError("Nieprawidłowa historia")
    if config.dashboard.enabled:
        with opener.open(config.api.local_url + "/", timeout=5) as response:
            if response.headers.get_content_type() != "text/html" or not response.read(1):
                raise ValueError("Brak strony dashboardu")


def main():
    """Retry deployment checks until they succeed or the deadline expires."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, type=int)
    args = parser.parse_args()
    config = load_config()
    opener = build_opener(ProxyHandler({}))
    timeout = max(30, min(config.measurement.interval_seconds + 15, 120))
    deadline = time.monotonic() + timeout
    while True:
        try:
            check(config, args.since, opener)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Test działania nie powiódł się: {error}") from None
            time.sleep(2)
        else:
            print("Test konfiguracji, SQLite i aktywnego API zakończony pomyślnie.")
            break


if __name__ == "__main__":
    main()
