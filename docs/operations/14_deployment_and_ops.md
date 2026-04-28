# 14. Deployment & Operations

> [!note] **Section 14 of 17** · [↑ Index](00_README.md) · [← 13. Frontend](13_frontend.md) · [15. Acceptance Criteria & Test Plan →](15_acceptance_and_tests.md)

---

## 14.1 Philosophy

DeckGen RPG v1 deploys as two container images: a Python backend and an nginx-fronted React static bundle. Behind them: Postgres for durability, Redis for ephemeral state. That's it. No message queues, no workers, no sidecars.

Local development runs the whole stack via `docker-compose`, with Caddy handling local HTTPS so cookies behave exactly as they do in production. Three documented production recipes — single-VPS self-hosting, AWS Fargate, and Fly.io — cover the three points of the "control vs. managed" triangle. A solo dev picks the recipe that matches their comfort level and cost tolerance, then operates one of them.

Observability in v1 is deliberately minimal: structured JSON logs to stdout, Sentry for errors, and platform-native health checks. No Prometheus, no Grafana, no tracing backend. Logs are the single source of truth; once v2 needs aggregate metrics, a sink is added without changing emission points.

## 14.2 Local development setup

**Prerequisites** — one-time install on the solo dev's machine:

- Docker Desktop (or Docker Engine + Compose plugin on Linux)
- [mkcert](https://github.com/FiloSottile/mkcert) for locally-trusted TLS certs
- `uv` for backend tooling outside containers (optional but nicer DX)
- `pnpm` for frontend tooling outside containers (optional but nicer DX)

**First-boot sequence:**

```bash
git clone <repo>
cd deckgen-rpg
cp .env.example .env
# edit .env with at least: LLM_API_KEY, RESEND_API_KEY

# Generate local TLS certs (one-time — mkcert trusts them in your OS keychain)
mkcert -install
mkcert -cert-file certs/local-cert.pem -key-file certs/local-key.pem \
  "*.localhost" localhost 127.0.0.1 ::1

# Boot everything
make dev
```

After `make dev`:
- `https://app.localhost` — frontend
- `https://api.localhost` — backend
- `postgres` and `redis` reachable only inside the compose network

**Subsequent boots:**

```bash
make dev            # foreground logs
make dev-down       # stop everything
make migrate        # apply any new migrations
```

**Why Caddy over an ad-hoc Vite proxy.** Caddy terminating TLS on two subdomains models production topology exactly. Cookies with `SameSite=None; Secure` behave identically in dev and prod; cross-origin CORS is exercised; bugs from "it worked in dev" don't survive.

## 14.3 Backend Dockerfile

Multi-stage build. Builder installs dependencies with `uv`; runtime image is slim and runs as non-root.

```dockerfile
# backend/Dockerfile
# --- Stage 1: builder ---
FROM python:3.12-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# Build-time system deps for any packages that need them (asyncpg wheel usually does not)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.5.4 /uv /uvx /usr/local/bin/

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY . .
RUN uv sync --frozen --no-dev

# --- Stage 2: runtime ---
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# Runtime system deps only (none needed for pure Python wheels)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Non-root user
RUN groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --create-home app

WORKDIR /app
COPY --from=builder --chown=app:app /app /app
USER app

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

EXPOSE 8000
CMD ["uvicorn", "deckgen.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
```

**`--proxy-headers` matters** — tells uvicorn to trust `X-Forwarded-For` / `X-Forwarded-Proto` from the reverse proxy (Caddy locally, ALB on AWS, Fly's edge). Required for correct IP logging and cookie `Secure` inference.

**Image size:** ~180MB. The uv-installed venv is ~120MB of dependencies; Python slim base is ~50MB.

## 14.4 Frontend Dockerfile

Multi-stage: node builds the static bundle; nginx:alpine serves it.

```dockerfile
# frontend/Dockerfile
# --- Stage 1: builder ---
FROM node:20-alpine AS builder

WORKDIR /app

# Install pnpm via corepack (bundled with Node 20)
RUN corepack enable && corepack prepare pnpm@9 --activate

COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY . .
# VITE_API_BASE_URL is baked into the bundle at build time; supplied as build arg
ARG VITE_API_BASE_URL
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN pnpm build

# --- Stage 2: runtime ---
FROM nginx:alpine AS runtime

# Non-root nginx (official image supports this as of 1.25)
RUN addgroup -g 1000 app && adduser -u 1000 -G app -D app

# Custom minimal nginx config
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=builder --chown=app:app /app/dist /usr/share/nginx/html

# nginx needs these writable when running non-root
RUN touch /var/run/nginx.pid \
    && chown -R app:app /var/run/nginx.pid /var/cache/nginx /var/log/nginx /usr/share/nginx/html

USER app

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget --quiet --tries=1 --spider http://localhost:8080/ || exit 1

EXPOSE 8080
CMD ["nginx", "-g", "daemon off;"]
```

**`frontend/nginx.conf`:**

```nginx
worker_processes auto;
error_log /var/log/nginx/error.log warn;
pid /var/run/nginx.pid;

events { worker_connections 1024; }

http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;
    sendfile on;
    keepalive_timeout 65;
    gzip on;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml application/xml+rss text/javascript image/svg+xml;

    server {
        listen 8080;
        server_name _;

        root /usr/share/nginx/html;
        index index.html;

        # Aggressive cache for hashed assets
        location ~* \.(js|css|woff2|png|svg|ico)$ {
            expires 1y;
            add_header Cache-Control "public, immutable";
        }

        # No cache for index.html
        location = /index.html {
            add_header Cache-Control "no-store";
        }

        # SPA routing fallback — unknown routes resolve to index.html
        location / {
            try_files $uri $uri/ /index.html;
        }
    }
}
```

**Image size:** ~35MB (nginx:alpine is ~25MB; our bundle ~8MB).

**Build-time env var.** `VITE_API_BASE_URL` is baked into the JS bundle at build time — Vite replaces `import.meta.env.VITE_API_BASE_URL` with the literal string. This means one built image per deployment environment (dev build points at `https://api.localhost`, prod build points at `https://api.yourdomain.com`). Alternative is runtime config via a config.js file; simpler to rebuild per env for v1.

## 14.5 `docker-compose.yml` for local dev

```yaml
# docker-compose.yml
services:
  caddy:
    image: caddy:2-alpine
    ports:
      - "443:443"
      - "80:80"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - ./certs:/etc/caddy/certs:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on:
      backend:
        condition: service_healthy
      frontend:
        condition: service_healthy
    networks: [default]

  backend:
    build:
      context: ./backend
      dockerfile: Dockerfile
    environment:
      ENV: development
      DATABASE_URL: postgresql+asyncpg://deckgen:deckgen@postgres:5432/deckgen
      REDIS_URL: redis://redis:6379/0
      ALLOWED_ORIGINS: https://app.localhost
      LOG_LEVEL: DEBUG
    env_file:
      - .env   # LLM_API_KEY, RESEND_API_KEY, SESSION_SECRET, etc.
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
    networks: [default]
    expose:
      - "8000"

  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile
      args:
        VITE_API_BASE_URL: https://api.localhost
    networks: [default]
    expose:
      - "8080"

  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: deckgen
      POSTGRES_PASSWORD: deckgen
      POSTGRES_DB: deckgen
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U deckgen"]
      interval: 5s
      timeout: 3s
      retries: 10
    networks: [default]
    expose:
      - "5432"

  redis:
    image: redis:7-alpine
    command: ["redis-server", "--save", "60", "1", "--appendonly", "yes"]
    volumes:
      - redis_data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 10
    networks: [default]
    expose:
      - "6379"

volumes:
  postgres_data:
  redis_data:
  caddy_data:
  caddy_config:

networks:
  default:
    name: deckgen-network
```

**Notes:**
- Postgres/Redis are `expose`d (not `ports`) — reachable only on the compose network. Good security default, also prevents host-port collisions.
- Caddy is the only service on host ports (80/443). Backend and frontend reached through it.
- Named volumes persist Postgres and Redis data across `docker-compose down`. To reset: `docker-compose down -v`.

## 14.6 `Caddyfile`

Local TLS termination, routing two subdomains.

```caddyfile
# Caddyfile
{
    local_certs
}

api.localhost {
    tls /etc/caddy/certs/local-cert.pem /etc/caddy/certs/local-key.pem
    reverse_proxy backend:8000
    encode gzip
}

app.localhost {
    tls /etc/caddy/certs/local-cert.pem /etc/caddy/certs/local-key.pem
    reverse_proxy frontend:8080
    encode gzip
}
```

**In production**, this file changes in exactly one way: subdomain names and the `tls` directive. Caddy handles Let's Encrypt automatically in prod; the `tls` line is removed entirely and replaced by Caddy's default auto-TLS.

```caddyfile
# Caddyfile — production
api.deckgen.example {
    reverse_proxy backend:8000
    encode gzip
}

app.deckgen.example {
    reverse_proxy frontend:8080
    encode gzip
}
```

## 14.7 Env-var reference (consolidated)

Every env var any part of the system reads. Grouped by concern. Example values shown; secrets replaced with placeholders.

```bash
# ========== Environment ==========
ENV=development                             # development | staging | production
LOG_LEVEL=INFO                              # DEBUG in dev, INFO in prod

# ========== Database ==========
DATABASE_URL=postgresql+asyncpg://deckgen:deckgen@localhost:5432/deckgen
DATABASE_POOL_SIZE=5
DATABASE_MAX_OVERFLOW=10

# ========== Redis ==========
REDIS_URL=redis://localhost:6379/0

# ========== Auth ==========
SESSION_SECRET=<32-byte-hex-or-base64>      # random, generate once per env
SESSION_COOKIE_NAME=deckgen_session
SESSION_TTL_DAYS=30
GUEST_SESSION_TTL_DAYS=90

# ========== CORS ==========
ALLOWED_ORIGINS=https://app.localhost       # comma-separated in prod

# ========== LLM ==========
LLM_MODEL_HEAVY=openai/gpt-4o               # LiteLLM format
LLM_MODEL_LIGHT=openai/gpt-4o-mini
OPENAI_API_KEY=<redacted>                   # Or ANTHROPIC_API_KEY if Anthropic models
LLM_MAX_RETRIES=2
LLM_TIMEOUT_DECK_S=45
LLM_TIMEOUT_COMPANION_S=20
LLM_TIMEOUT_NARRATIVE_S=15
LLM_TIMEOUT_VICTORY_S=20
DAILY_LLM_BUDGET_USD=10
LLM_CACHE_TTL_DAYS=30
LLM_CACHE_BYPASS=0                          # set to 1 in prompt-tuning sessions

# ========== Rate limits ==========
RL_DECKS_PER_USER_PER_DAY=10
RL_NARRATIVES_PER_USER_PER_DAY=500

# ========== Email (Resend) ==========
RESEND_API_KEY=<redacted>
MAGIC_LINK_FROM_EMAIL=noreply@deckgen.example
MAGIC_LINK_BASE_URL=https://app.deckgen.example/auth/verify

# ========== Observability ==========
SENTRY_DSN=                                 # empty disables Sentry
SENTRY_ENVIRONMENT=development              # dev | staging | prod; tags events

# ========== Frontend (build-time, via --build-arg) ==========
VITE_API_BASE_URL=https://api.deckgen.example
VITE_SENTRY_DSN=                            # separate from backend DSN
```

**Source of truth:** `.env.example` in the repo root. When a new env var is added anywhere in the code, the solo dev updates `.env.example` in the same PR — this is enforced by a code-review checklist, not a linter (too easy to game).

**Secrets handling per deployment target:** §14.12 / §14.13 / §14.14 each cover how their platform receives these.

## 14.8 Structured logging setup

```python
# backend/src/deckgen/logging_setup.py
import logging
import sys
import structlog
from deckgen.config import settings

def configure_logging() -> None:
    """Called once at app startup via the lifespan hook."""
    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]

    if settings.ENV == "development":
        # Human-friendly colored output
        processors = shared_processors + [
            structlog.processors.format_exc_info,
            structlog.dev.ConsoleRenderer(colors=True),
        ]
    else:
        # JSON lines for machine ingestion
        processors = shared_processors + [
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ]

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}[settings.LOG_LEVEL]
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )

    # Redirect stdlib logging to structlog (uvicorn, sqlalchemy, etc.)
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=settings.LOG_LEVEL)

logger = structlog.get_logger()
```

**Invocation in `main.py` lifespan:**

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    # ... (rest of startup from §12.6)
```

**Log event examples** (prod JSON form):

```json
{"timestamp": "2026-04-24T14:32:01Z", "level": "info", "event": "http.request.start", "request_id": "req_01hzy9v2", "method": "POST", "path": "/api/games", "user_id": "018f3a2b..."}
{"timestamp": "2026-04-24T14:32:15Z", "level": "info", "event": "llm.call", "call_type": "deck_generation", "model": "openai/gpt-4o", "input_tokens": 850, "output_tokens": 4200, "cost_usd": 0.024, "duration_ms": 14320, "request_id": "req_01hzy9v2", "user_id": "018f3a2b..."}
{"timestamp": "2026-04-24T14:32:16Z", "level": "info", "event": "http.request.end", "request_id": "req_01hzy9v2", "status": 202, "duration_ms": 14850}
```

Every event carries `request_id` and (when authenticated) `user_id` via `structlog.contextvars` bound in the request-ID middleware (§12.9). Filtering production logs to "everything for request X" or "everything user Y did today" is one `grep`.

**Log volume at v1 scale:** <100 MB/day per service at peak. No log-rotation concerns for v1; platform handles retention.

## 14.9 Sentry integration

Env-var gated — if `SENTRY_DSN` is empty, no init happens and no network traffic to Sentry occurs.

**Backend init** (add to `main.py` lifespan, before logging config):

```python
# backend/src/deckgen/sentry_setup.py
import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.integrations.asyncio import AsyncioIntegration
from deckgen.config import settings


def configure_sentry() -> None:
    if not settings.SENTRY_DSN:
        return
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.SENTRY_ENVIRONMENT or settings.ENV,
        release=settings.RELEASE_VERSION,
        integrations=[
            FastApiIntegration(),
            SqlalchemyIntegration(),
            AsyncioIntegration(),
        ],
        traces_sample_rate=0.1,                 # 10% perf traces
        profiles_sample_rate=0.0,               # disable profiling in v1
        send_default_pii=False,                 # we never send raw IPs or emails
        before_send=_scrub,
    )


def _scrub(event, hint):
    """Strip any fields that might carry PII before upload."""
    # Remove request body entirely — can contain prompts that are user-authored
    if "request" in event and isinstance(event["request"], dict):
        event["request"].pop("data", None)
    # Remove cookies (session tokens)
    if "request" in event and isinstance(event["request"], dict):
        event["request"].pop("cookies", None)
    return event
```

**Frontend init** (add to `src/main.tsx`, before React render):

```typescript
import * as Sentry from "@sentry/react";
import { env } from "./env";

if (env.VITE_SENTRY_DSN) {
  Sentry.init({
    dsn: env.VITE_SENTRY_DSN,
    environment: env.VITE_SENTRY_ENVIRONMENT ?? "development",
    integrations: [Sentry.browserTracingIntegration()],
    tracesSampleRate: 0.1,
    beforeSend: (event) => {
      // Strip any request body or URL params that might contain prompts
      if (event.request?.data) delete event.request.data;
      return event;
    },
  });
}
```

**Cost.** Sentry's free tier (5K events/mo) is enough for v1 at expected traffic. If volume outgrows free, scale-out to Team plan at ~$30/mo.

**What we do NOT send to Sentry:** user prompts (could contain personal content), email addresses, raw IPs, session cookies. Configured via `send_default_pii=False` + `before_send` scrubber.

## 14.10 Health check wiring

Three layers of health checking, each for a different consumer.

**Layer 1 — Dockerfile `HEALTHCHECK`.** Docker engine uses this to mark a container as `healthy` / `unhealthy` / `starting`. Shown in `docker ps`. Backend uses `curl /health`; frontend uses `wget /`.

**Layer 2 — `docker-compose.yml` `healthcheck`.** Used by `depends_on: condition: service_healthy` — ensures Postgres is actually ready before backend starts, backend is ready before Caddy starts, etc. Covered in §14.5.

**Layer 3 — Application-level `/health` and `/ready`.** Used by orchestrators (AWS ALB, Fly.io, Kubernetes) to decide whether to route traffic. `/health` = process alive; `/ready` = process alive + dependencies reachable. Covered in §12.4.1 and §12.4.2.

**Recommendation for each platform:**

| Platform | Liveness probe | Readiness probe |
|---|---|---|
| Docker / Compose | Dockerfile HEALTHCHECK | `depends_on: condition: service_healthy` |
| AWS ALB + Fargate | `/health` (return 200) | `/ready` (return 200 or 503) |
| Fly.io | `/health` under `[checks.alive]` in `fly.toml` | `/ready` under `[checks.ready]` |
| Self-hosted (Caddy) | Caddy's `health_uri` directive → `/health` | manual — check `/ready` in your monitoring |

## 14.11 Database backup pattern

Not automated by v1 code — documented as a cron pattern the solo dev sets up once on their deployment target.

**Daily backup script** (`scripts/backup_postgres.sh`):

```bash
#!/usr/bin/env bash
set -euo pipefail

TIMESTAMP=$(date -u +"%Y%m%dT%H%M%SZ")
BACKUP_DIR="/var/backups/postgres"
FILENAME="deckgen_${TIMESTAMP}.sql.gz"

mkdir -p "$BACKUP_DIR"

# Dump from the containerized Postgres
docker exec deckgen-rpg_postgres_1 \
    pg_dump -U deckgen -d deckgen --format=plain --no-owner \
    | gzip -9 > "${BACKUP_DIR}/${FILENAME}"

# Optional: upload to S3 / B2 / similar
if [ -n "${BACKUP_S3_BUCKET:-}" ]; then
    aws s3 cp "${BACKUP_DIR}/${FILENAME}" "s3://${BACKUP_S3_BUCKET}/postgres/"
fi

# Retain last 30 days locally
find "$BACKUP_DIR" -name "deckgen_*.sql.gz" -mtime +30 -delete

echo "Backup complete: ${FILENAME}"
```

**Crontab entry** (run as the VPS operator):

```
# nightly at 03:00 UTC
0 3 * * * /opt/deckgen-rpg/scripts/backup_postgres.sh >> /var/log/deckgen-backup.log 2>&1
```

**Restore procedure:**

```bash
# Restore from a specific backup file
gunzip -c /var/backups/postgres/deckgen_20260424T030000Z.sql.gz \
    | docker exec -i deckgen-rpg_postgres_1 psql -U deckgen -d deckgen
```

**For AWS RDS:** automated backups are built in (7-day point-in-time recovery by default). This script is unnecessary; leave RDS backups on.

**For Fly.io Postgres:** managed snapshots happen automatically; configurable via `fly postgres backup` commands. This script is unnecessary.

## 14.12 Recipe 1: Self-hosting on a single VPS

**Target:** one Linux VPS (Ubuntu 22.04 or similar), 2 vCPU / 4 GB RAM / 40 GB SSD.

**Estimated cost:** $12–24/mo for the VPS (Hetzner CX22 ~€4.50/mo, DigitalOcean 2vCPU $18/mo). Plus domain (~$12/yr). Plus LLM API costs (variable). **~$15–30/mo all-in at v1 scale.**

**Prerequisites** — one-time on a fresh VPS:

```bash
# Install Docker Engine + Compose plugin (Ubuntu)
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

# Tooling
sudo apt update && sudo apt install -y git make ufw

# Firewall
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
```

**Deploy sequence:**

```bash
# DNS — point two A records at the VPS IP:
#   api.deckgen.example  →  VPS_IP
#   app.deckgen.example  →  VPS_IP

# On the VPS:
git clone <repo> /opt/deckgen-rpg
cd /opt/deckgen-rpg
cp .env.example .env
nano .env   # fill in real prod values — esp. SESSION_SECRET, LLM_API_KEY, RESEND_API_KEY

# Swap dev Caddyfile for prod (automatic Let's Encrypt)
cp Caddyfile.prod Caddyfile

# Boot
docker compose up -d
docker compose logs -f   # watch startup
```

**On first boot**, Caddy issues Let's Encrypt certs for both subdomains (takes ~30s). After that, `https://api.deckgen.example` and `https://app.deckgen.example` are live.

**Migrations on deploy:**

```bash
# After pulling new code:
docker compose pull
docker compose run --rm backend alembic upgrade head
docker compose up -d
```

**Operational tasks:**
- Nightly `pg_dump` backup via §14.11 cron
- Monthly: `apt update && apt upgrade` on the host; `docker system prune -af` to reclaim disk
- Monitor: `docker compose logs --tail=100 backend` for any `ERROR` lines; Sentry for production errors

**Upsides:** full control, cheap, no vendor lock-in, easy to reason about.
**Downsides:** you are the ops team. VPS down → app down. Requires basic Linux comfort.

## 14.13 Recipe 2: AWS (Fargate + RDS + ElastiCache)

**Target:** ECS Fargate for both services, RDS Postgres, ElastiCache Redis, ALB for routing, ECR for images, Secrets Manager for secrets.

**Estimated cost at v1 scale:**
- 2× Fargate tasks (0.5 vCPU / 1 GB each): ~$25/mo
- RDS Postgres `db.t4g.micro` (20 GB): ~$15/mo
- ElastiCache Redis `cache.t4g.micro`: ~$12/mo
- ALB: ~$17/mo
- Route53 + ACM: ~$1/mo
- Data transfer: ~$5/mo
- **Total: ~$75/mo** (plus LLM costs)

**One-time setup (infra):**

1. **VPC & networking** — create a VPC with 2 public subnets (ALB) and 2 private subnets (Fargate, RDS, ElastiCache) across 2 AZs. Default NACL + security groups that allow ALB→Fargate on :8000 and :8080, Fargate→RDS on :5432, Fargate→ElastiCache on :6379.
2. **RDS** — Postgres 16, `db.t4g.micro`, 20 GB gp3, Multi-AZ off in v1 (save $15/mo). Automated backups 7-day retention (default). Store the master password in Secrets Manager.
3. **ElastiCache** — Redis 7, `cache.t4g.micro`, single-node.
4. **ECR** — two repositories: `deckgen-backend` and `deckgen-frontend`.
5. **Secrets Manager** — create one secret per env var that's truly sensitive: `SESSION_SECRET`, `OPENAI_API_KEY`, `RESEND_API_KEY`, `SENTRY_DSN`, `DATABASE_URL` (templatized from RDS output), `REDIS_URL` (from ElastiCache output). ARNs referenced in task definitions.
6. **Route53 + ACM** — register or import the domain, create hosted zone, request an ACM cert for `*.deckgen.example` (DNS-validated), attach to ALB listener on 443.

**Image build & push (one-time per release):**

```bash
# From repo root
aws ecr get-login-password | docker login --username AWS --password-stdin <account>.dkr.ecr.<region>.amazonaws.com

docker build -t deckgen-backend:latest ./backend
docker tag deckgen-backend:latest <account>.dkr.ecr.<region>.amazonaws.com/deckgen-backend:latest
docker push <account>.dkr.ecr.<region>.amazonaws.com/deckgen-backend:latest

docker build --build-arg VITE_API_BASE_URL=https://api.deckgen.example \
    -t deckgen-frontend:latest ./frontend
docker tag deckgen-frontend:latest <account>.dkr.ecr.<region>.amazonaws.com/deckgen-frontend:latest
docker push <account>.dkr.ecr.<region>.amazonaws.com/deckgen-frontend:latest
```

**Task definitions** — two Fargate task defs, each with one container:

- **backend-td.json** — image=ECR backend, CPU=512, memory=1024, port mapping 8000, env-from-secrets for all sensitive vars, command `["alembic", "upgrade", "head", "&&", "uvicorn", ...]` as a pre-start via a wrapper script, health check `curl /health`.
- **frontend-td.json** — image=ECR frontend, CPU=256, memory=512, port 8080, no secrets, health check `wget /`.

**Services:**
- `deckgen-backend-svc` — 1 task, ALB target group on port 8000, health check `/health`.
- `deckgen-frontend-svc` — 1 task, ALB target group on port 8080, health check `/`.

**ALB listener rules:**
- `Host: api.deckgen.example` → backend target group
- `Host: app.deckgen.example` → frontend target group
- Default: 404

**Deploy flow (subsequent releases):**

```bash
# Build + push new images (same as above)
# Force new deployment
aws ecs update-service --cluster deckgen --service deckgen-backend-svc --force-new-deployment
aws ecs update-service --cluster deckgen --service deckgen-frontend-svc --force-new-deployment
```

**Migrations** run automatically as part of backend task startup (the wrapper script).

**Upsides:** production-grade, auto-scales, managed backups, vendor-native monitoring via CloudWatch.
**Downsides:** most expensive option. Genuinely complex to set up first time. Solo dev can get stuck on IAM / VPC.

## 14.14 Recipe 3: Fly.io (PaaS)

**Target:** Fly.io for both services, Fly Postgres, Upstash Redis (Fly doesn't yet ship a managed Redis — Upstash is the standard pairing).

**Estimated cost at v1 scale:**
- 2× shared-cpu-1x VMs with 256 MB each: ~$4/mo each = ~$8/mo
- Fly Postgres `shared-cpu-1x` (1 GB RAM, 10 GB disk): ~$5/mo
- Upstash Redis free tier (sufficient for v1): $0
- Domain/TLS: included
- **Total: ~$13/mo** (plus LLM costs)

This is the cheapest production-grade option and the fastest to stand up.

**One-time setup:**

```bash
# Install flyctl
curl -L https://fly.io/install.sh | sh
fly auth signup   # or `fly auth login`

# Create backend app
cd backend
fly launch --no-deploy   # generates fly.toml, interactive

# Create Postgres
fly postgres create --name deckgen-db --region iad --vm-size shared-cpu-1x --volume-size 10
fly postgres attach deckgen-db --app deckgen-backend

# Create Upstash Redis (Fly integration)
fly redis create   # interactive, produces REDIS_URL automatically set as secret

# Set remaining secrets
fly secrets set --app deckgen-backend \
    SESSION_SECRET="$(openssl rand -hex 32)" \
    OPENAI_API_KEY="sk-..." \
    RESEND_API_KEY="re_..." \
    SENTRY_DSN="https://..." \
    ALLOWED_ORIGINS="https://app.deckgen.example" \
    MAGIC_LINK_FROM_EMAIL="noreply@deckgen.example" \
    MAGIC_LINK_BASE_URL="https://app.deckgen.example/auth/verify"

# Create frontend app
cd ../frontend
fly launch --no-deploy
fly secrets set --app deckgen-frontend VITE_SENTRY_DSN="..."  # if using
```

**`backend/fly.toml`:**

```toml
app = "deckgen-backend"
primary_region = "iad"

[build]
  dockerfile = "Dockerfile"

[env]
  ENV = "production"
  LOG_LEVEL = "INFO"

[http_service]
  internal_port = 8000
  force_https = true
  auto_stop_machines = "stop"
  auto_start_machines = true
  min_machines_running = 1

[[vm]]
  size = "shared-cpu-1x"
  memory = "256mb"

[checks.alive]
  type = "http"
  grace_period = "10s"
  interval = "30s"
  method = "GET"
  path = "/health"
  timeout = "5s"

[checks.ready]
  type = "http"
  grace_period = "15s"
  interval = "30s"
  method = "GET"
  path = "/ready"
  timeout = "10s"

[deploy]
  release_command = "alembic upgrade head"
```

**`frontend/fly.toml`:**

```toml
app = "deckgen-frontend"
primary_region = "iad"

[build]
  dockerfile = "Dockerfile"
  [build.args]
    VITE_API_BASE_URL = "https://api.deckgen.example"

[http_service]
  internal_port = 8080
  force_https = true
  auto_stop_machines = "stop"
  auto_start_machines = true
  min_machines_running = 1

[[vm]]
  size = "shared-cpu-1x"
  memory = "256mb"
```

**Custom domains:**

```bash
# Frontend
fly certs add app.deckgen.example --app deckgen-frontend
# Backend
fly certs add api.deckgen.example --app deckgen-backend

# Then point DNS AAAA/A records as shown by `fly certs show`.
```

**Deploy flow:**

```bash
cd backend && fly deploy      # builds image, pushes, releases (runs alembic upgrade head first)
cd ../frontend && fly deploy
```

**Upsides:** fastest to stand up, cheapest production-grade, great DX, automatic TLS, no ops.
**Downsides:** vendor lock-in (mitigated by everything being standard Docker + Postgres + Redis). Smaller ecosystem than AWS. Limited region selection.

## 14.15 CI — GitHub Actions

Two workflows, both run on PRs and pushes to `main`. Kept intentionally simple.

**`.github/workflows/backend-ci.yml`:**

```yaml
name: backend-ci

on:
  pull_request:
    paths: ["backend/**", ".github/workflows/backend-ci.yml"]
  push:
    branches: [main]
    paths: ["backend/**", ".github/workflows/backend-ci.yml"]

jobs:
  test:
    runs-on: ubuntu-latest
    defaults: { run: { working-directory: backend } }

    services:
      postgres:
        image: postgres:16-alpine
        env:
          POSTGRES_USER: deckgen
          POSTGRES_PASSWORD: deckgen
          POSTGRES_DB: deckgen_test
        ports: ["5432:5432"]
        options: >-
          --health-cmd pg_isready
          --health-interval 5s
          --health-timeout 3s
          --health-retries 10
      redis:
        image: redis:7-alpine
        ports: ["6379:6379"]
        options: >-
          --health-cmd "redis-cli ping"
          --health-interval 5s
          --health-timeout 3s
          --health-retries 10

    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v4
        with:
          version: "0.5.4"
      - name: Install
        run: uv sync --frozen
      - name: Lint
        run: uv run ruff check .
      - name: Format check
        run: uv run ruff format --check .
      - name: Migrations
        env:
          DATABASE_URL: postgresql+asyncpg://deckgen:deckgen@localhost:5432/deckgen_test
        run: uv run alembic upgrade head
      - name: Tests
        env:
          DATABASE_URL: postgresql+asyncpg://deckgen:deckgen@localhost:5432/deckgen_test
          REDIS_URL: redis://localhost:6379/0
          LLM_MODEL_HEAVY: mock/heavy
          LLM_MODEL_LIGHT: mock/light
          SESSION_SECRET: ci-not-real
          RESEND_API_KEY: re_ci_fake
          MAGIC_LINK_FROM_EMAIL: ci@example.test
          MAGIC_LINK_BASE_URL: http://ci.test/verify
        run: uv run pytest -q
```

**`.github/workflows/frontend-ci.yml`:**

```yaml
name: frontend-ci

on:
  pull_request:
    paths: ["frontend/**", ".github/workflows/frontend-ci.yml"]
  push:
    branches: [main]
    paths: ["frontend/**", ".github/workflows/frontend-ci.yml"]

jobs:
  test:
    runs-on: ubuntu-latest
    defaults: { run: { working-directory: frontend } }
    steps:
      - uses: actions/checkout@v4
      - uses: pnpm/action-setup@v4
        with:
          version: "9"
      - uses: actions/setup-node@v4
        with:
          node-version: "20"
          cache: "pnpm"
          cache-dependency-path: frontend/pnpm-lock.yaml
      - name: Install
        run: pnpm install --frozen-lockfile
      - name: Lint
        run: pnpm lint
      - name: Type check
        run: pnpm tsc --noEmit
      - name: Tests
        run: pnpm test --run
      - name: Build
        env:
          VITE_API_BASE_URL: https://api.test
        run: pnpm build
```

**Deliberate non-inclusions:**
- No build-and-push-image step in v1. Solo dev builds locally and pushes manually during deploy. Automating image builds pulls in registry auth, tag management, and a release-branch flow that's premature for v1.
- No deployment on merge. Pushing to `main` does not auto-deploy. Keeps production changes deliberate.

**v2 additions:** Sentry source-map upload, ECR/Fly auto-deploy on release tags, E2E test workflow.

## 14.16 Operational checklist

Pre-launch gate — every box ticked before v1 goes live.

**DNS & TLS:**
- [ ] `api.<yourdomain>` A/AAAA record points at the right target
- [ ] `app.<yourdomain>` A/AAAA record points at the right target
- [ ] TLS certs issued (Let's Encrypt / ACM / Fly-managed) and auto-renewing
- [ ] HTTPS redirect from HTTP is active

**Secrets:**
- [ ] `SESSION_SECRET` set to a fresh 32-byte random value (not the `.env.example` placeholder)
- [ ] `OPENAI_API_KEY` (or equivalent) set and validated with a test call
- [ ] `RESEND_API_KEY` set; sent a test magic-link email end-to-end
- [ ] `SENTRY_DSN` set (backend + frontend) and a test error appeared in Sentry
- [ ] No `.env` file committed; `.gitignore` verified

**Configuration:**
- [ ] `ENV=production`
- [ ] `LOG_LEVEL=INFO` (not DEBUG)
- [ ] `ALLOWED_ORIGINS` contains only the real frontend origin(s)
- [ ] `DAILY_LLM_BUDGET_USD` set to a realistic ceiling
- [ ] Rate limits reviewed (`RL_DECKS_PER_USER_PER_DAY`, etc.)
- [ ] `MAGIC_LINK_BASE_URL` points at the production frontend, not localhost

**Database:**
- [ ] All migrations applied (`alembic current` shows the latest rev)
- [ ] Automated backups configured (RDS / Fly Postgres) or cron backup tested (self-host)
- [ ] Tested a restore from backup at least once before launch

**Smoke tests (manual, in production):**
- [ ] Sign up with a real email, verify link works
- [ ] Create a default-theme game (empty prompt) — completes in <10s
- [ ] Create a custom-theme game — deck streams, companions appear, game playable
- [ ] Roll dice and commit a turn — narrative generated
- [ ] Refresh mid-game — state resumes correctly
- [ ] Log out, log back in — session re-issued, active game still visible

**Monitoring setup:**
- [ ] Sentry project created, alert rules configured for `error_code=internal_error`
- [ ] Log retention at platform set (default platform retention OK for v1)
- [ ] Health check endpoints verified externally (`curl https://api.deckgen.example/health`)

**Operational readiness:**
- [ ] Solo dev has credentials to: hosting platform, DNS registrar, Resend, LLM provider, Sentry
- [ ] Rotation plan exists for at least `SESSION_SECRET` and LLM API keys (documented in a private note)
- [ ] 10-minute "what do I do if the site is down" runbook written

**Post-launch, first week:**
- [ ] Check Sentry daily for new error types
- [ ] Check `counter:llm:spend:{YYYY-MM-DD}` against `DAILY_LLM_BUDGET_USD` — tune if the ceiling is being hit
- [ ] Review first 10 users' prompts to spot prompt-quality issues not caught by validators


