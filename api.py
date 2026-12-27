from contextlib import closing
from datetime import datetime, timezone
from math import log, exp
from statistics import linear_regression
import sqlite3

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from config import APP_DIR, db_path

app = FastAPI(title="pizerow", version="4.0")


def get_connection():
    """Otwórz połączenie z bazą SQLite w trybie tylko do odczytu."""
    return sqlite3.connect(db_path().as_uri() + "?mode=ro", uri=True, timeout=10)


@app.get("/", include_in_schema=False)
def dashboard():
    """Zwróć stronę główną stacji bez zapisywania jej w pamięci podręcznej."""
    return FileResponse(APP_DIR / "index.html", headers={"Cache-Control":"no-store"})



# UI 4.0
from fastapi.responses import JSONResponse

@app.get('/station/latest')
def station_latest():
    """Zwróć ostatni odczyt każdego z sześciu kanałów lub None przy braku danych."""
    with closing(get_connection()) as db:
        db.execute('BEGIN')
        result = []
        for i in range(1,7):
            row = (db.execute('SELECT timestamp,temperature FROM measurements ORDER BY id DESC LIMIT 1')
                   if i==1 else db.execute('SELECT timestamp,value FROM sensor_values WHERE channel_id=? ORDER BY timestamp DESC LIMIT 1',(i,))).fetchone()
            result.append(list(row) if row else None)
        return result


@app.get('/station/history')
def station_history(channel:int=Query(...,ge=2,le=6),hours:int=Query(1,ge=1,le=168),since:int=Query(0,ge=0)):
    """Zwróć statystyki z pełnych minut dla wybranego kanału od 2 do 6."""
    end=int(datetime.now(timezone.utc).timestamp())//60
    start=max(end-60*hours-4,min(since,end))
    def iso(t):
        """Zamień minuty Unix na znacznik czasu ISO 8601 w UTC."""
        return datetime.fromtimestamp(t*60,timezone.utc).isoformat(timespec='seconds')
    with closing(get_connection()) as db:
        rows=db.execute("""SELECT unixepoch(timestamp)/60 AS m,avg(value),count(*),min(value),max(value)
          FROM sensor_values WHERE channel_id=? AND timestamp>=? AND timestamp<?
          GROUP BY m ORDER BY m""",(channel,iso(start),iso(end)))
        return JSONResponse(dict(start=start,end=end,rows=[list(r) for r in rows]))

@app.get("/dashboard-minutes")
def minutes(hours:int=Query(1,ge=1,le=168), since:int=Query(0,ge=0)):
    """Zwróć statystyki temperatury LM75A z pełnych minut."""
    end=int(datetime.now(timezone.utc).timestamp())//60
    start=max(end-60*hours,min(since,end))
    with closing(get_connection()) as db:
        rows=db.execute("""SELECT unixepoch(timestamp)/60 AS m,avg(temperature),count(*),
            min(temperature),max(temperature) FROM measurements
            WHERE timestamp>=? AND timestamp<? GROUP BY m ORDER BY m""",
            (iso_seconds(start*60),iso_seconds(end*60)))
        return JSONResponse(dict(start=start,end=end,rows=[list(r) for r in rows]))


def iso_seconds(t):
    """Zamień sekundy Unix na znacznik czasu ISO 8601 w UTC."""
    return datetime.fromtimestamp(t,timezone.utc).isoformat(timespec="seconds")


def derived(t, rh):
    """Oblicz punkt rosy w °C i wilgotność bezwzględną w g/m³."""
    if not 0 <= rh <= 100:
        return None, None
    if rh == 0:
        return None, 0
    g = log(rh/100) + 17.62*t/(243.12+t)
    return 243.12*g/(17.62-g), 216.7*6.112*exp(g)/(273.15+t)


def trend(db, now):
    """Oszacuj zmianę ciśnienia w hPa/h na podstawie ostatnich 6 godzin."""
    rows = db.execute("""SELECT unixepoch(timestamp)/60 AS m, avg(value)
        FROM sensor_values WHERE channel_id=5 AND timestamp BETWEEN ? AND ?
        GROUP BY m ORDER BY m""", (iso_seconds(now-21600),iso_seconds(now))).fetchall()
    if len(rows)<324 or rows[-1][0]-rows[0][0]<354:
        return None
    return linear_regression([(m-rows[0][0])/60 for m,_ in rows],
                             [v for _,v in rows]).slope


@app.get("/station/summary")
def summary():
    """Zwróć najnowsze odczyty, punkt rosy, wilgotność bezwzględną i trend ciśnienia."""
    rows = station_latest()
    dew = absolute = None
    a,b = rows[1:3]
    if a and b and a[0]==b[0]:
        dew, absolute = derived(a[1],b[1])
    with closing(get_connection()) as db:
        slope = trend(db, int(datetime.now(timezone.utc).timestamp()))
    return dict(rows=rows,dew=dew,absolute=absolute,slope=slope)


# Zachowaj pozostałe trasy z lokalnej instalacji v3.
if (APP_DIR / "legacy_v3.py").is_file():
    from legacy_v3 import app as previous
    paths = {r.path for r in app.routes}
    app.router.routes.extend(r for r in previous.routes if r.path not in paths)
