# DeckGen RPG

A single-player narrative card game where you submit a theme prompt and the AI generates a unique 24–30 card deck. Play through 3 chapters with 3 AI companions, rolling dice and playing cards to accumulate 50 Story Points and win.

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) (for local orchestration)
- [uv](https://github.com/astral-sh/uv) (Python package manager)
- [pnpm](https://pnpm.io/) (Node package manager)
- A [Resend](https://resend.com/) account (magic-link email)
- An LLM API key (OpenAI by default)

## Quick Start

```bash
git clone <repo>
cp .env.example .env   # then edit with real keys
make dev               # spins up backend + frontend + postgres + redis
```

The frontend runs at `http://localhost:5173` and the API at `http://localhost:8000`.

## Architecture

See [`docs/architecture/04_architecture.md`](docs/architecture/04_architecture.md) for the full system diagram and component responsibilities.

## Common Workflows

**Run tests:**
```bash
make test           # both backend and frontend
make test-backend   # pytest unit tests only
make test-frontend  # vitest only
```

**Write a migration:**
```bash
make migration name="add_foo_column"
make migrate
```

**Edit a prompt template:**
Prompt templates are in `backend/prompts/*.j2`. In development (`ENV=development`), changes are hot-reloaded — no server restart needed.

**Lint and format:**
```bash
make lint
make format
```

## Deployment

See [`docs/operations/14_deployment_and_ops.md`](docs/operations/14_deployment_and_ops.md).
