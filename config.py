import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = Path("/var/lib/iot-sensors/temperature.db")


def db_path():
    """Zwróć ścieżkę bazy SQLite skonfigurowaną dla stacji."""
    override = os.environ.get("IOT_DB_PATH")
    path = Path(override) if override is not None else DEFAULT_DB_PATH
    if override is not None and not path.is_absolute():
        raise ValueError("IOT_DB_PATH musi być ścieżką bezwzględną")
    path = path.resolve()
    if path.is_relative_to(APP_DIR):
        raise ValueError("Baza SQLite musi znajdować się poza katalogiem aplikacji")
    return path
