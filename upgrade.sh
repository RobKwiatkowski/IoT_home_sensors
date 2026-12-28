#!/bin/bash
# Update the tracked branch and deploy it using the local YAML.
set -euo pipefail

source "$(dirname -- "$0")/deploy-common.sh"
report_stages=true
upgrade_started=$SECONDS
stage_start "Przygotowanie wdrożenia i kontrola checkoutu"
prepare_deploy
if [[ -n "$(git status --porcelain --untracked-files=all)" ]]; then
  echo "Najpierw uporządkuj lokalne zmiany w checkoutcie." >&2
  exit 1
fi
git symbolic-ref --quiet HEAD >/dev/null
git rev-parse --verify '@{upstream}' >/dev/null
stage_done

# Take a recoverable snapshot before pulling code.
begin_changes
# Require a fast-forward so the deployment never creates a merge commit.
stage_start "Pobranie kodu z Git (fast-forward)"
git pull --ff-only --no-rebase --no-autostash
stage_done
# Validate the same YAML against the new code before changing the database.
stage_start "Walidacja YAML po aktualizacji kodu"
as_service /usr/bin/python3 config.py --validate
stage_done
# Back up the database only if the new code needs to change it.
stage_start "Sprawdzenie, czy SQLite wymaga migracji"
migration=$(as_service /usr/bin/python3 schema.py --needs-upgrade)
stage_done
case "$migration" in
  yes)
    stage_start "Backup SQLite"
    backup_database --existing
    stage_done
    stage_start "Migracja SQLite"
    migration_backup="$backup_dir/temperature.db"
    as_service /usr/bin/python3 schema.py --existing --migration-backup "$migration_backup"
    stage_done
    ;;
  no)
    echo "Baza jest aktualna. Pomijam backup SQLite i migrację."
    ;;
  *)
    echo "Nieoczekiwany wynik sprawdzania migracji SQLite: $migration" >&2
    exit 1
    ;;
esac
apply_services
printf 'Łączny czas wdrożenia: %d s\n' "$((SECONDS - upgrade_started))"
finish_deploy
