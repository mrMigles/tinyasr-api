#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
mkdir -p secrets
chmod 700 secrets
if [ ! -s secrets/api_key ]; then
    key=$(openssl rand -hex 32)
    printf 'sk-asr-%s\n' "$key" > secrets/api_key
fi
# Compose file-backed secrets preserve host permissions. The parent directory stays private.
chmod 644 secrets/api_key
printf '%s\n' 'API key ready in secrets/api_key.'
case "${1:-}" in
    --key-only) ;;
    --build) docker compose -f compose.yaml -f compose.build.yaml up -d --build ;;
    '') docker compose pull && docker compose up -d ;;
    *) echo 'Usage: sh init.sh [--key-only|--build]' >&2; exit 2 ;;
esac
