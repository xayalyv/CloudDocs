#!/usr/bin/env bash
# Server-side report for the administrator: users, their documents and the latest activity.
#   ./scripts/admin_report.sh        -> last 20 events
#   ./scripts/admin_report.sh 50     -> last 50 events
set -euo pipefail
cd "$(dirname "$0")/.."
source .env
N="${1:-20}"; [[ "$N" =~ ^[0-9]+$ ]] || N=20
PSQL="docker compose exec -T db psql -U $POSTGRES_USER -d $POSTGRES_DB -q"
echo "=== USERS ==="
$PSQL -c "SELECT u.username, CASE WHEN u.is_admin THEN 'admin' ELSE 'user' END AS role,
                 COUNT(d.id) AS documents, pg_size_pretty(COALESCE(SUM(d.size_bytes),0)) AS storage
          FROM \"user\" u LEFT JOIN document d ON d.owner_id = u.id
          GROUP BY u.id ORDER BY u.username;"
echo "=== DOCUMENTS ==="
$PSQL -c "SELECT d.id, u.username AS owner, d.title, d.category, d.original_name, d.version
          FROM document d JOIN \"user\" u ON u.id = d.owner_id ORDER BY u.username, d.id;"
echo "=== LAST $N EVENTS ==="
$PSQL -c "SELECT to_char(created_at, 'YYYY-MM-DD HH24:MI:SS') AS time_utc, username, action, ip, left(detail, 50) AS detail
          FROM audit_log ORDER BY id DESC LIMIT $N;"
