#!/bin/bash
# Update the tracked branch and deploy it using the local YAML.
set -euo pipefail

source "$(dirname -- "$0")/deploy-common.sh"
prepare_deploy
if [[ -n "$(git status --porcelain --untracked-files=all)" ]]; then
  echo "Najpierw uporządkuj lokalne zmiany w checkoutcie." >&2
  exit 1
fi
git symbolic-ref --quiet HEAD >/dev/null
git rev-parse --verify '@{upstream}' >/dev/null

# Take a recoverable snapshot before pulling code.
begin_changes
backup_database --existing
# Require a fast-forward so the deployment never creates a merge commit.
git pull --ff-only --no-rebase --no-autostash
# Validate the same YAML against the new code before changing the database.
as_service /usr/bin/python3 config.py --validate
as_service /usr/bin/python3 schema.py --existing
apply_services
finish_deploy
