#!/bin/bash
# Apply the current YAML without fetching or changing Git revisions.
set -euo pipefail

source "$(dirname -- "$0")/deploy-common.sh"
# Require an existing database unless the operator explicitly requests a fresh setup.
mode=${1:---existing}
if [[ $# -gt 1 || ( "$mode" != --existing && "$mode" != --init ) ]]; then
  echo "Użycie: bash apply-config.sh [--existing|--init]" >&2
  exit 2
fi
prepare_deploy
# Capture the previous service state before stopping units and migrating.
begin_changes
backup_database "$mode"
if [[ "$mode" == --init ]]; then
  as_service /usr/bin/python3 schema.py --migration-backup "$backup_dir/temperature.db"
else
  as_service /usr/bin/python3 schema.py --existing --migration-backup "$backup_dir/temperature.db"
fi
apply_services
finish_deploy
