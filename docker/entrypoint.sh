#!/bin/sh
set -eu

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

python manage.py collectstatic --noinput

exec gunicorn \
    --bind 0.0.0.0:8000 \
    --workers "${TRUSTGRID_GUNICORN_WORKERS:-3}" \
    --timeout "${TRUSTGRID_GUNICORN_TIMEOUT:-60}" \
    --access-logfile - \
    --error-logfile - \
    config.wsgi:application
