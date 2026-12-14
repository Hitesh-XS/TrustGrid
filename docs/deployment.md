# TrustGrid Production Deployment

## 1. Scope

TrustGrid production deployment consists of Django/Gunicorn, PostgreSQL 16, Redis 7, Nginx HTTPS reverse proxy, WhiteNoise, and separately deployed worker processes.

Production Compose manifest: `docker-compose.production.yml`.

This is a single-host deployment baseline, not a highly available architecture.

## 2. Prerequisites

Prepare a Linux server with Docker Engine, Docker Compose, public DNS, inbound ports 80 and 443, valid TLS certificates, and sufficient storage.

Never expose PostgreSQL or Redis publicly.

## 3. Production environment

Copy `.env.production.example` to `.env.production`.

Configure:
- `TRUSTGRID_SECRET_KEY`: long, random secret.
- `TRUSTGRID_ALLOWED_HOSTS`: public hostname.
- `TRUSTGRID_DB_PASSWORD`: strong database password.
- `TRUSTGRID_TLS_CERT_DIR`: absolute certificate directory.
- `TRUSTGRID_HSTS_SECONDS`: keep at zero until HTTPS is verified.
- `TRUSTGRID_GUNICORN_WORKERS`: Gunicorn worker count.

Generate a secret locally:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

The TLS directory must contain `fullchain.pem` and `privkey.pem`. Never commit real production secrets.

## 4. Validate and build

```bash
docker compose --env-file .env.production -f docker-compose.production.yml config --quiet
docker compose --env-file .env.production -f docker-compose.production.yml build
```

## 5. Initialize the application

```bash
docker compose --env-file .env.production -f docker-compose.production.yml up -d db redis
docker compose --env-file .env.production -f docker-compose.production.yml ps
docker compose --env-file .env.production -f docker-compose.production.yml run --rm app python manage.py migrate --noinput
docker compose --env-file .env.production -f docker-compose.production.yml run --rm app python manage.py createsuperuser
docker compose --env-file .env.production -f docker-compose.production.yml up -d
```

## 6. Verify deployment

```bash
docker compose --env-file .env.production -f docker-compose.production.yml ps
docker compose --env-file .env.production -f docker-compose.production.yml logs --tail=100 app nginx db redis
curl --fail https://YOUR_PUBLIC_HOSTNAME/health/
docker compose --env-file .env.production -f docker-compose.production.yml run --rm app python manage.py check --deploy
```

Expected health response:

```json
{"status": "ok"}
```

Resolve applicable deployment security warnings. Increase HSTS only after HTTPS is verified.

## 7. Worker deployment

Register each worker through the authorized administrative workflow. Use a distinct API key for each worker.

Configure the worker host:

```text
TRUSTGRID_COORDINATOR_URL=https://YOUR_PUBLIC_HOSTNAME
TRUSTGRID_WORKER_API_KEY=<registered-worker-api-key>
TRUSTGRID_POLL_INTERVAL_SECONDS=2
TRUSTGRID_REQUEST_TIMEOUT_SECONDS=10
```

Start a worker:

```bash
docker run -d --name trustgrid-worker-01 --restart unless-stopped -e TRUSTGRID_COORDINATOR_URL=https://YOUR_PUBLIC_HOSTNAME -e TRUSTGRID_WORKER_API_KEY trustgrid:production python -m worker
```

Provide the API key securely through the worker host environment. Do not put real keys in shell history or documentation.

## 8. Stale-worker recovery

Schedule this command every minute with cron, systemd, or an external scheduler. Prevent overlapping executions.

```bash
docker compose --env-file /path/to/.env.production -f /path/to/docker-compose.production.yml run --rm app python manage.py mark_stale_workers
```

## 9. Backups

Create regular PostgreSQL backups and store them off-host:

```bash
mkdir -p backups
docker compose --env-file .env.production -f docker-compose.production.yml exec -T db pg_dump -U trustgrid -d trustgrid -Fc > "backups/trustgrid-$(date +%Y%m%d-%H%M%S).dump"
```

Encrypt backups, restrict access, and test restoration regularly. See [Backup and Recovery](backup-recovery.md).

## 10. Maintenance

```bash
docker compose --env-file .env.production -f docker-compose.production.yml run --rm app python manage.py migrate --noinput
docker compose --env-file .env.production -f docker-compose.production.yml up -d --build
```

Inspect service health and logs after updates. Never use `docker compose down -v` for routine maintenance.

## 11. Operational responsibilities

Operators remain responsible for TLS certificate renewal, secret rotation, firewall and host security, off-host backups, monitoring, alerting, resource limits, database maintenance, worker provisioning, and dependency updates.