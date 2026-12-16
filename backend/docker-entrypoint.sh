#!/bin/sh
# Apply database migrations, then start the server.
#
# Set RUN_MIGRATIONS=false when migrations are run as a separate release step.
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    echo "[entrypoint] applying database migrations"
    alembic upgrade head
fi

exec "$@"
