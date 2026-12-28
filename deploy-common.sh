#!/bin/bash

repo=/opt/IoT_home_sensors
units=(temperature.service temperature-api.service temperature-display.service)
oled=temperature-display.service

# Report the start and elapsed time of each stage when the upgrade script enables it.
stage_start() {
  if [[ ${report_stages:-false} == true ]]; then
    stage_name=$1
    stage_started=$SECONDS
    printf '[Start] %s\n' "$stage_name" >&2
  fi
}

stage_done() {
  if [[ ${report_stages:-false} == true ]]; then
    printf '[%s] %s (%d s)\n' "${1:-OK}" "$stage_name" "$((SECONDS - stage_started))" >&2
  fi
}

# Run a command as the service user with the same environment and state directory.
as_service() {
  sudo systemd-run --quiet --wait --pipe --collect \
    --property=User=admin --property=UMask=0077 \
    --property=EnvironmentFile=-/etc/iot-sensors.env \
    --property=StateDirectory=iot-sensors --property=StateDirectoryMode=0750 \
    --working-directory="$repo" "$@"
}

# Lock the checkout and validate the local YAML before changing services.
prepare_deploy() {
  if [[ "$(id -un)" != admin ]]; then
    echo "Uruchom skrypt z konta admin, bez sudo przed bash." >&2
    exit 1
  fi
  cd "$repo"
  [[ "$(git rev-parse --show-toplevel)" == "$repo" ]]
  exec 9>"$(git rev-parse --absolute-git-dir)/iot-sensors-upgrade.lock"
  flock -n 9 || { echo "Trwa inne wdrożenie." >&2; exit 1; }
  previous=$(git rev-parse HEAD)
  previous_branch=$(git symbolic-ref --quiet HEAD || true)
  sudo -v
  as_service /usr/bin/python3 config.py --validate
}

# Save the current commit, unit definitions and activation state for recovery.
snapshot() {
  backup_dir=$(as_service /usr/bin/mktemp -d /var/lib/iot-sensors/backup-XXXXXXXX)
  printf '%s\n' "$previous" > "$backup_dir/commit"
  for unit in "${units[@]}"; do
    local target="/etc/systemd/system/$unit"
    systemctl is-enabled "$unit" > "$backup_dir/$unit.enabled" 2>/dev/null || true
    if systemctl is-active --quiet "$unit"; then
      touch "$backup_dir/$unit.active"
    fi
    if [[ -e "$target" || -L "$target" ]]; then
      sudo cp -a -- "$target" "$backup_dir/$unit"
    fi
  done
  echo "Kopia jednostek i commit $previous w $backup_dir"
}

# Stop installed units and report any failure to the caller.
stop_units() {
  local unit result=0
  for unit in "${units[@]}"; do
    if [[ "$(systemctl show -p LoadState --value "$unit")" != not-found ]]; then
      sudo systemctl stop "$unit" || result=1
    fi
  done
  return "$result"
}

# On failure, restore the previous checkout and service state while keeping the live database.
recover() {
  local status=$1 ok=true
  trap - EXIT
  trap '' HUP INT TERM
  (( status != 0 )) || return
  if [[ ${report_stages:-false} == true ]]; then
    printf '[Błąd] %s (%d s, kod %d)\n' "$stage_name" "$((SECONDS - stage_started))" "$status" >&2
    stage_start "Przywracanie poprzedniej wersji i usług"
  fi
  echo "Wdrożenie przerwane. Przywracam stan sprzed wdrożenia." >&2
  stop_units || ok=false
  # The previous code needs the old database layout before it can start again.
  if [[ -n "${migration_backup:-}" ]]; then
    if [[ "$ok" == false ]] ||
       ! as_service /usr/bin/python3 schema.py --rollback-from "$migration_backup"; then
      echo "Nie przywrócono schematu SQLite. Sprawdź kopię w $backup_dir przed uruchomieniem usług." >&2
      exit "$status"
    fi
  fi
  if [[ "$(git rev-parse HEAD)" != "$previous" ]]; then
    if [[ "$(git symbolic-ref --quiet HEAD || true)" == "$previous_branch" ]]; then
      git reset --keep "$previous" || ok=false
    else
      ok=false
    fi
  fi
  if [[ -f "$backup_dir/units-changed" ]]; then
    local target unit
    for unit in "${units[@]}"; do
      target="/etc/systemd/system/$unit"
      if [[ -f "$backup_dir/$unit.installed" ]]; then
        sudo systemctl disable --now "$unit" || ok=false
        sudo rm -f -- "$target" || ok=false
        if [[ -e "$backup_dir/$unit" || -L "$backup_dir/$unit" ]]; then
          sudo cp -a -- "$backup_dir/$unit" "$target" || ok=false
        fi
      fi
    done
    sudo systemctl daemon-reload || ok=false
    for unit in "${units[@]}"; do
      case "$(cat "$backup_dir/$unit.enabled")" in
        enabled) sudo systemctl enable "$unit" || ok=false ;;
        enabled-runtime) sudo systemctl --runtime enable "$unit" || ok=false ;;
      esac
    done
  fi
  for unit in "${units[@]}"; do
    if [[ -f "$backup_dir/$unit.active" ]]; then
      sudo systemctl start "$unit" || ok=false
      systemctl is-active --quiet "$unit" || ok=false
    fi
  done
  if [[ "$ok" == true ]]; then
    stage_done
    echo "Przywrócono commit $previous i poprzednie usługi." >&2
  else
    echo "Rollback niepełny. Sprawdź usługi i kopię w $backup_dir." >&2
  fi
  exit "$status"
}

# Save recovery information and arm the rollback handler before stopping services.
begin_changes() {
  stage_start "Zapis poprzedniego commita i jednostek systemd"
  snapshot
  stage_done
  trap 'recover "$?"' EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  stage_start "Zatrzymanie usług"
  stop_units
  stage_done
}

# Create a verified SQLite snapshot before migration. Allow a missing database only on a fresh install.
backup_database() {
  local mode=$1
  as_service /usr/bin/python3 -c '
from config import load_config
from pathlib import Path
from schema import copy_database
from sys import argv

source = load_config().storage.path
if source.exists() or argv[1] == "--existing":
    copy_database(source, Path(argv[2]))
    print(f"Backup SQLite: {argv[2]}")
' "$mode" "$backup_dir/temperature.db"
}

# Install unit files, apply the YAML service selection and check that the deployment is ready.
apply_services() {
  local enabled unit target cutoff
  stage_start "Instalacja jednostek i przeładowanie systemd"
  enabled=$(as_service /usr/bin/python3 config.py --enabled-services)
  for unit in "${units[@]}"; do
    target="/etc/systemd/system/$unit"
    if [[ -L "$target" && $'\n'"$enabled"$'\n' == *$'\n'"$unit"$'\n'* ]]; then
      echo "Aktywna jednostka $unit ma lokalne dowiązanie w $target." >&2
      return 1
    fi
  done
  # Record each attempted replacement so rollback can restore its original definition.
  touch "$backup_dir/units-changed"
  for unit in "${units[@]}"; do
    target="/etc/systemd/system/$unit"
    [[ ! -L "$target" ]] || continue
    touch "$backup_dir/$unit.installed"
    sudo install -m 0644 "$repo/services/$unit" "$target"
  done
  sudo systemctl daemon-reload
  stage_done
  cutoff=$(date +%s)
  for unit in "${units[@]}"; do
    if [[ $'\n'"$enabled"$'\n' == *$'\n'"$unit"$'\n'* ]]; then
      stage_start "Włączenie i uruchomienie $unit"
      # An OLED failure is reported separately from the recorder and API.
      if [[ "$unit" == "$oled" ]]; then
        if ! sudo systemctl enable --now "$unit"; then
          echo "Sprawdź start opcjonalnej usługi $unit." >&2
          stage_done "Ostrzeżenie"
          continue
        fi
      else
        sudo systemctl enable --now "$unit"
      fi
      stage_done
    elif [[ ! -L "/etc/systemd/system/$unit" ]]; then
      stage_start "Wyłączenie $unit"
      sudo systemctl disable "$unit"
      sudo systemctl --runtime disable "$unit"
      stage_done
    fi
  done
  stage_start "Test końcowy SQLite, API i stanu usług"
  as_service /usr/bin/python3 deployment_check.py --since "$cutoff"
  for unit in "${units[@]}"; do
    if [[ $'\n'"$enabled"$'\n' == *$'\n'"$unit"$'\n'* ]]; then
      if [[ "$unit" == "$oled" ]]; then
        systemctl is-active --quiet "$unit" || echo "OLED niedostępny. Sprawdź journalctl -u $unit." >&2
      else
        systemctl is-active --quiet "$unit"
      fi
    fi
  done
  stage_done
}

# Disarm rollback after the deployment checks pass.
finish_deploy() {
  trap - EXIT HUP INT TERM
  echo "Wdrożenie zakończone. Commit: $(git rev-parse HEAD)"
}
