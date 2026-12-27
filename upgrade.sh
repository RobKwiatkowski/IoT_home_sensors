#!/bin/bash
set -euo pipefail

repo=/opt/IoT_home_sensors
units=(temperature.service temperature-api.service)

# Uruchamia polecenie z tym samym użytkownikiem i plikiem środowiska co usługi.
as_service() {
  sudo systemd-run --quiet --wait --pipe --collect \
    --property=User=admin --property=UMask=0077 \
    --property=EnvironmentFile=-/etc/iot-sensors.env \
    --property=StateDirectory=iot-sensors --property=StateDirectoryMode=0750 \
    --working-directory="$repo" "$@"
}

# Przywraca poprzedni commit po błędzie, zachowując bieżącą bazę SQLite.
recover() {
  local status=$1
  trap - EXIT
  trap '' HUP INT TERM
  if (( status == 0 )); then
    return
  fi

  echo "Aktualizacja przerwana. Przywracam poprzednią wersję kodu." >&2
  if sudo systemctl stop "${units[@]}" &&
     [[ "$(git symbolic-ref --quiet HEAD)" == "$branch" ]] &&
     { [[ "$(git rev-parse HEAD)" == "$previous" ]] || git reset --keep "$previous"; } &&
     sudo systemctl start "${units[@]}" &&
     check_health &&
     systemctl is-active --quiet "${units[0]}" &&
     systemctl is-active --quiet "${units[1]}"; then
    echo "Usługi przywrócono na commicie $previous." >&2
  else
    echo "Rollback nie powiódł się. Sprawdź commit $previous i status obu usług." >&2
  fi
  exit "$status"
}

# Sprawdza dashboard i API, a po aktualizacji także nowy pomiar oświetlenia.
check_health() {
  /usr/bin/python3 - "$@" <<'PY'
from datetime import datetime
import json
import sys
import time
from urllib.request import urlopen

base = "http://127.0.0.1:8000"
cutoff = float(sys.argv[1]) if len(sys.argv) > 1 else None
deadline = time.monotonic() + (120 if cutoff is not None else 30)
problem = "Brak gotowej odpowiedzi API"
while time.monotonic() < deadline:
    try:
        with urlopen(base + "/station/summary", timeout=5) as response:
            rows = json.load(response)["rows"]
        if not isinstance(rows, list) or len(rows) != 6:
            raise ValueError("Nieprawidłowa liczba kanałów")
        row = rows[5]
        if cutoff is not None and (not row or datetime.fromisoformat(row[0]).timestamp() <= cutoff):
            raise ValueError("Brak świeżego pomiaru BH1750")
        with urlopen(base + "/", timeout=5) as response:
            if response.headers.get_content_type() != "text/html" or not response.read(1):
                raise ValueError("Brak strony dashboardu")
        for path in ("/dashboard-minutes", "/station/history?channel=6"):
            with urlopen(base + path, timeout=5) as response:
                history = json.load(response)
            if not isinstance(history["rows"], list):
                raise ValueError("Nieprawidłowa odpowiedź historii")
        print("Dashboard i API działają.")
        if cutoff is not None:
            print(f"Nowy pomiar BH1750: {row[1]} lx.")
        break
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        problem = str(error)
    time.sleep(2)
else:
    raise SystemExit(f"Test działania nie powiódł się: {problem}")
PY
}

# Instaluje jednostkę OLED i restartuje ją tylko wtedy, gdy jest włączona.
update_display() {
  local unit=temperature-display.service
  local target="/etc/systemd/system/$unit"
  if [[ -L "$target" ]]; then
    echo "Pomijam aktualizację OLED. $target jest dowiązaniem symbolicznym." >&2
    return 0
  fi
  if ! sudo install -m 0644 "$unit" "$target" || ! sudo systemctl daemon-reload; then
    echo "Instalacja jednostki OLED nie powiodła się. Sprawdź $unit." >&2
    return 0
  fi
  case "$(systemctl is-enabled "$unit" 2>/dev/null)" in
    enabled|enabled-runtime)
      if ! sudo systemctl restart "$unit"; then
        echo "Restart OLED nie powiódł się. Sprawdź $unit." >&2
      fi
      ;;
  esac
}

# Aktualizuje czysty checkout, migruje bazę i sprawdza działanie usług.
deploy() {
  if [[ "$(id -un)" != admin ]]; then
    echo "Uruchom skrypt z konta admin, bez sudo przed bash." >&2
    exit 1
  fi
  cd "$repo"
  local git_dir changes
  git_dir=$(git rev-parse --absolute-git-dir)
  [[ "$(git rev-parse --show-toplevel)" == "$repo" ]]
  exec 9>"$git_dir/iot-sensors-upgrade.lock"
  flock -n 9 || { echo "Trwa inna aktualizacja." >&2; exit 1; }

  changes=$(git status --porcelain --untracked-files=all)
  if [[ -n "$changes" ]]; then
    echo "Najpierw uporządkuj lokalne zmiany w checkoutcie." >&2
    exit 1
  fi
  branch=$(git symbolic-ref HEAD)
  previous=$(git rev-parse HEAD)
  git rev-parse --verify '@{upstream}' >/dev/null
  for unit in "${units[@]}"; do
    systemctl is-active --quiet "$unit" || { echo "Usługa $unit nie działa." >&2; exit 1; }
  done
  sudo -v

  # Przerwanie po zatrzymaniu usług musi je ponownie uruchomić.
  trap 'recover "$?"' EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  sudo systemctl stop "${units[@]}"

  local backup_dir cutoff
  backup_dir=$(as_service /usr/bin/mktemp -d /var/lib/iot-sensors/backup-XXXXXXXX)
  as_service /usr/bin/python3 schema.py --backup "$backup_dir/temperature.db"
  echo "Backup SQLite: $backup_dir/temperature.db (commit $previous)"

  git pull --ff-only --no-rebase --no-autostash
  as_service /usr/bin/python3 schema.py --existing

  cutoff=$(date +%s)
  sudo systemctl restart "${units[@]}"
  check_health "$cutoff"
  for unit in "${units[@]}"; do
    systemctl is-active --quiet "$unit"
  done
  trap - EXIT HUP INT TERM
  update_display
  echo "Aktualizacja zakończona. Commit: $(git rev-parse HEAD)"
}

deploy
