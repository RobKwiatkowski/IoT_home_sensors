#!/bin/bash
set -euo pipefail

source "$(dirname -- "$0")/deploy-common.sh"
mode=${1:---existing}
if [[ $# -gt 1 || ( "$mode" != --existing && "$mode" != --init ) ]]; then
  echo "Użycie: bash apply-config.sh [--existing|--init]" >&2
  exit 2
fi
prepare_deploy
begin_changes
backup_database "$mode"
if [[ "$mode" == --init ]]; then
  as_service /usr/bin/python3 schema.py
else
  as_service /usr/bin/python3 schema.py --existing
fi
apply_services
finish_deploy
