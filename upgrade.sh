#!/bin/bash
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
cd "$HOME/temperature"
[[ "$src" != "$PWD" && -s temperature.db && -s main.py && -s api.py && -s index.html && $EUID != 0 ]] || { echo "Potrzebna instalacja v3 oraz osobny katalog źródeł. Uruchom bez sudo."; exit 1; }
for unit in temperature temperature-api; do systemctl is-active --quiet "$unit"; done
grep -q '/station/latest' api.py
grep -q 'sensor_values' main.py
python3 -c 'import smbus, fastapi, uvicorn'
backup=$(mktemp -d "$HOME/temperature-backup-XXXXXXXX")
echo "Kopia w $backup"
files=(api.py main.py index.html schema.py legacy_v3.py)
for f in "${files[@]}"; do if [[ -e "$f" ]]; then cp -p "$f" "$backup/"; fi; done
sudo -v
# Przywraca kopię kodu i ponownie uruchamia usługi po przerwanym wdrożeniu.
recover(){
  trap - ERR INT TERM
  echo "Aktualizacja przerwana. Przywracam kod."
  sudo systemctl stop temperature temperature-api
  for f in "${files[@]}"; do
    if [[ -f "$backup/$f" ]]; then cp -p "$backup/$f" .; else rm -f -- "$f"; fi
  done
  sudo systemctl start temperature temperature-api
  exit 1
}
trap recover ERR INT TERM
sudo systemctl stop temperature temperature-api
python3 - "$backup/temperature.db" <<'PY'
import sqlite3,sys
from contextlib import closing
with closing(sqlite3.connect("temperature.db")) as db, closing(sqlite3.connect(sys.argv[1])) as out:
    db.backup(out)
    if out.execute("PRAGMA quick_check").fetchone()!=('ok',):
        raise RuntimeError("Uszkodzona kopia SQLite")
PY
python3 "$src/main.py" --probe
if [[ ! -e legacy_v3.py ]] && ! grep -q 'legacy_v3' api.py; then cp api.py legacy_v3.py; fi
cp "$src"/{api.py,main.py,schema.py,index.html} .
python3 schema.py
python3 -c 'import api; print(api.summary())'
sudo systemctl start temperature temperature-api
python3 - <<'PY'
import time,json,urllib.request
start=time.time()-5
from datetime import datetime
for i in range(60):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/station/summary",timeout=8) as r:
            row=json.load(r)["rows"][5]
            if row and datetime.fromisoformat(row[0]).timestamp()>=start:
                print("UI 4.0, BH1750:",round(row[1],1),"lx")
                break
    except (OSError,ValueError,KeyError,IndexError):
        pass
    time.sleep(2)
else:
    raise RuntimeError("Brak nowego pomiaru BH1750")
PY
trap - ERR INT TERM
