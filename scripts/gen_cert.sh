#!/usr/bin/env bash
# Generates a self-signed TLS certificate for the server's Host-only IP.
set -euo pipefail
cd "$(dirname "$0")/.."
IP="${1:-192.168.232.10}"
mkdir -p nginx/certs
openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
  -keyout nginx/certs/clouddocs.key -out nginx/certs/clouddocs.crt \
  -subj "/C=AZ/O=CloudDocs/CN=$IP" \
  -addext "subjectAltName=IP:$IP"
chmod 600 nginx/certs/clouddocs.key
chmod 644 nginx/certs/clouddocs.crt
echo "Certificate created for $IP (valid 365 days)."
