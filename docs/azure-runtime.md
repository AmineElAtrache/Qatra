# Qatra on one Azure VM

The IP deployment publishes only the gateway on port 3000. Frontend requests
use the same origin under /api/v1. PostgreSQL, Redis, Next.js, FastAPI and
Prithvi have no host port mapping. Do not add an API port to this configuration.
Only the gateway should set forwarded headers. Keep the Docker network private.

This configuration uses HTTP. Treat it as a preview until TLS is configured.
Use a private connection for testing accounts. Never use live customer credentials
over an untrusted HTTP connection.

## Environment

On Linux use Docker Compose 2.24.4 or newer. Keep the VM's .env private.
Set the following values alongside the existing database, Gemini and Earth
Engine configuration. Replace the example origin.

```dotenv
COMPOSE_FILE=docker-compose.yml:docker-compose.prithvi.yml:docker-compose.gee.yml:docker-compose.production.yml
COMPOSE_PROFILES=prithvi,worker,telegram
QATRA_ORIGIN=http://example.org:3000
PRITHVI_ENABLED=true
PRITHVI_CPUS=2
PRITHVI_MEMORY_LIMIT=2g
```

Provide a unique random JWT_SECRET of at least 32 characters, GEE_PROJECT_ID
and GEE_EARTHENGINE_CREDENTIALS_DIR. The directory contains the OAuth
credentials file and is mounted read-only. Never commit .env, the Earth Engine
credentials, or the bot token. Use the Prithvi README to create its two external
volumes and build the CPU model image before first deployment.

The telegram profile requires TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME.
The single polling consumer only handles personal /start links. It does not
serve general questions. Do not enable a webhook or a second poller on that bot.
The daily worker runs immediately on startup, then every 24 hours after completion.
Starting it again can generate another recommendation and send opted-in notifications.
Avoid unnecessary restarts. The demo page stays available but demo accounts cannot log in.

## Release

Back up .env, the database, and persisted files before a release. Check disk space
and available memory. Retain a known working image tag for rollback.

```sh
umask 077
docker compose exec -T db pg_dump -U qatra -Fc qatra > "$HOME/qatra-$(date +%Y%m%d-%H%M%S).dump"
git pull --ff-only origin mvp
docker compose config --quiet
docker compose build api
docker compose build web
docker compose up -d --no-build --wait --wait-timeout 180
docker compose ps
node web/tests/deployment-smoke.mjs http://127.0.0.1:3000
```

The smoke check runs with Node 22+ from any machine that can reach the gateway.
Use the public origin to check ingress separately. Check the worker summary and
the polling connection in container logs. A skipped plot can reflect unsuitable
land cover. In that case inspect the reason before changing the polygon.

For rollback restore the saved Compose configuration and previous images.
Check the current Alembic revision against the expected code revision first.
Preserve database volumes. Rehearse database restores in a disposable instance.
