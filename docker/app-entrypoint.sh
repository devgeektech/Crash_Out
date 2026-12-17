#!/bin/sh
# Rewrite host-oriented .env service hosts for the Docker network.
# Live network DNS uses container names (crashout-postgres / crashout-temporal).
set -e

DB_HOST="${CRASHOUT_DB_HOST:-crashout-postgres}"
TEMPORAL_DNS="${CRASHOUT_TEMPORAL_HOST:-crashout-temporal}"

rewrite_db_host() {
  url="$1"
  case "$url" in
    *@localhost:*|*@127.0.0.1:*|*@localhost/*|*@127.0.0.1/*|*@postgres:*|*@postgres/*)
      echo "$url" | sed -E "s#(@)(localhost|127\\.0\\.0\\.1|postgres)([:/])#\\1${DB_HOST}\\3#"
      ;;
    *)
      echo "$url"
      ;;
  esac
}

if [ -n "${DATABASE_URL:-}" ]; then
  export DATABASE_URL="$(rewrite_db_host "$DATABASE_URL")"
fi

case "${TEMPORAL_HOST:-}" in
  localhost:*|127.0.0.1:*|temporal:*)
    port="${TEMPORAL_HOST##*:}"
    export TEMPORAL_HOST="${TEMPORAL_DNS}:${port:-7233}"
    ;;
  localhost|127.0.0.1|temporal|"")
    export TEMPORAL_HOST="${TEMPORAL_DNS}:7233"
    ;;
esac

export FFMPEG_PATH="${FFMPEG_PATH:-/usr/local/bin/ffmpeg}"

exec "$@"
