#!/usr/bin/env bash
# Creates .env with random secrets (run once). The .env file is never submitted.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  echo ".env already exists - not overwriting."; exit 0
fi
cat > .env <<ENV
HOST_IP=192.168.232.10
POSTGRES_DB=clouddocs
POSTGRES_USER=clouddocs
POSTGRES_PASSWORD=$(openssl rand -hex 24)
SECRET_KEY=$(openssl rand -hex 32)
MAX_UPLOAD_MB=10
ENV
chmod 600 .env
echo ".env created with random secrets (permissions 600)."
