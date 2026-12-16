#!/usr/bin/env bash
# Gives (or removes) admin rights. Can only be run on the server - not through the website.
#   ./scripts/make_admin.sh <username>          -> make admin
#   ./scripts/make_admin.sh <username> --remove -> back to normal user
set -euo pipefail
cd "$(dirname "$0")/.."
source .env
USER_NAME="${1:-}"
if [[ ! "$USER_NAME" =~ ^[A-Za-z0-9]{3,50}$ ]]; then
  echo "Usage: $0 <username> [--remove]"; exit 1
fi
VALUE=true; [ "${2:-}" = "--remove" ] && VALUE=false
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q \
  -c "UPDATE \"user\" SET is_admin=$VALUE WHERE username='$USER_NAME';" \
  -c "SELECT username, is_admin FROM \"user\" WHERE username='$USER_NAME';"
