#!/usr/bin/env bash
# Usage: ./scripts/build_prompt.sh <round_number>
# Prints the exact prompt to paste into Claude Code for that build round.
# Example: ./scripts/build_prompt.sh 5

ROUND=${1:-""}

if [ -z "$ROUND" ]; then
  echo "Usage: ./scripts/build_prompt.sh <1-13>"
  exit 1
fi

case $ROUND in
1)
cat <<'EOF'
Read docs/architecture/05_project_layout.md.
Create the full directory structure it describes under the current folder.
Create empty __init__.py files where needed.
Create the Makefile, .gitignore, .env.example, and README.md exactly as specified.
Do not write any Python or TypeScript implementation yet — skeleton only.
EOF
;;
2)
cat <<'EOF'
Read docs/orientation/03_tech_stack.md and docs/data/06_data_models.md.
Implement:
- backend/pyproject.toml with all dependencies from §3.1
- backend/src/deckgen/config.py (Pydantic Settings, all env vars from .env.example)
- backend/src/deckgen/schemas/ids.py (uuid_v7 helper from §6.9)
- backend/src/deckgen/schemas/theme.py (ThemeInput, NormalizedTheme from §6.3)
- backend/src/deckgen/schemas/card.py (all card schemas and validators from §6.4)
- backend/src/deckgen/schemas/companion.py (from §6.5)
- backend/src/deckgen/schemas/game.py (from §6.6)
- backend/src/deckgen/schemas/api.py (from §6.7)
EOF
;;
3)
cat <<'EOF'
Read docs/data/07_database_schema.md.
Implement:
- backend/src/deckgen/models/base.py
- backend/src/deckgen/models/user.py
- backend/src/deckgen/models/magic_link.py
- backend/src/deckgen/models/game.py
- backend/src/deckgen/models/turn.py
- backend/src/deckgen/db.py (async engine and session factory from §7.5)
- backend/src/deckgen/redis_client.py
- backend/alembic.ini
- backend/migrations/env.py (async-aware from §7.7)
- backend/migrations/versions/0001_initial.py (full migration from §7.8)
EOF
;;
4)
cat <<'EOF'
Read docs/reference/17_prompt_templates.md.
Create the five Jinja2 templates exactly as specified (verbatim — do not paraphrase):
- backend/prompts/deck_generation.j2
- backend/prompts/companion_generation.j2
- backend/prompts/turn_narrative.j2
- backend/prompts/victory_narrative.j2
- backend/prompts/ai_round_reactions.j2
Also implement backend/src/deckgen/llm/prompts.py (the loader from §9.9).
EOF
;;
5)
cat <<'EOF'
Read docs/backend/09_llm_integration.md.
Implement:
- backend/src/deckgen/llm/errors.py (all LLM exception classes)
- backend/src/deckgen/llm/cost.py (_call_context and cost tracking from §9.7)
- backend/src/deckgen/llm/breakers.py (budget and health circuit breakers from §9.8)
- backend/src/deckgen/llm/client.py (all four public functions from §9.2 and §9.4)
- backend/src/deckgen/generation/cache.py (deck cache from §9.10)
EOF
;;
6)
cat <<'EOF'
Read docs/backend/10_generation_pipeline.md.
Implement:
- backend/src/deckgen/generation/pipeline.py (all three public functions from §10.3)
- backend/fixtures/default_deck.json (default Forgotten Realm deck fixture from §10.5)
- backend/fixtures/default_companions.json (Grimshaw, Sera, Elder Theron from §10.5)
EOF
;;
7)
cat <<'EOF'
Read docs/backend/11_game_engine.md.
Implement:
- backend/src/deckgen/engine/dice.py (from §11.4)
- backend/src/deckgen/engine/chapters.py (from §11.8)
- backend/src/deckgen/engine/narrative.py (from §11.11)
- backend/src/deckgen/engine/persistence.py (from §11.13)
- backend/src/deckgen/engine/ai_turn.py (from §11.7)
- backend/src/deckgen/engine/game.py (four public functions from §11.5 and §11.6)
EOF
;;
8)
cat <<'EOF'
Read docs/backend/08_auth_and_sessions.md.
Implement:
- backend/src/deckgen/email/resend.py
- backend/src/deckgen/auth/magic_link.py (from §8.3 and §8.4)
- backend/src/deckgen/auth/session.py (from §8.5)
- backend/src/deckgen/auth/dependencies.py (from §8.10)
EOF
;;
9)
cat <<'EOF'
Read docs/backend/12_rest_api.md.
Implement:
- backend/src/deckgen/middleware/request_id.py (from §12.9)
- backend/src/deckgen/middleware/cors.py
- backend/src/deckgen/middleware/rate_limit.py
- backend/src/deckgen/middleware/logging.py
- backend/src/deckgen/exception_handlers.py (from §12.8)
- backend/src/deckgen/routes/health.py
- backend/src/deckgen/routes/auth.py
- backend/src/deckgen/routes/stream.py (SSE endpoint from §12.10)
- backend/src/deckgen/routes/games.py
- backend/src/deckgen/main.py (wiring from §12.6)
Also implement Sentry setup from docs/operations/14_deployment_and_ops.md §14.9.
EOF
;;
10)
cat <<'EOF'
Read docs/operations/14_deployment_and_ops.md sections 14.3 through 14.6.
Implement:
- backend/Dockerfile (multi-stage from §14.3)
- frontend/Dockerfile (multi-stage from §14.4)
- frontend/nginx.conf
- docker-compose.yml (all 5 services from §14.5)
- Caddyfile (from §14.6)
EOF
;;
11)
cat <<'EOF'
Read docs/frontend/13_frontend.md — focus on sections 13.1 through 13.6.
Implement:
- frontend/package.json
- frontend/vite.config.ts
- frontend/tsconfig.json (strict mode)
- frontend/src/env.ts
- frontend/src/types/api.ts (from §13.10)
- frontend/src/api/client.ts
- frontend/src/api/auth.ts
- frontend/src/api/games.ts
- frontend/src/api/stream.ts
- frontend/src/store/auth.ts
- frontend/src/store/game.ts
- frontend/src/store/generation.ts
- frontend/src/store/index.ts
- frontend/src/hooks/useAuth.ts
- frontend/src/hooks/useGame.ts
- frontend/src/hooks/useDeckStream.ts
EOF
;;
12)
cat <<'EOF'
Read docs/frontend/13_frontend.md — focus on sections 13.7 through 13.12.
Implement:
- frontend/src/styles/tokens.css (from §13.9)
- frontend/src/styles/global.css
- frontend/src/components/ErrorBoundary.tsx
- frontend/src/components/ToastHost.tsx
- frontend/src/components/Button.tsx
- frontend/src/components/Card.tsx
- frontend/src/components/Die.tsx
- frontend/src/components/Seat.tsx
- frontend/src/components/Chronicle.tsx
- frontend/src/components/ProgressBar.tsx
- frontend/src/screens/Landing.tsx
- frontend/src/screens/Login.tsx
- frontend/src/screens/PromptEntry.tsx
- frontend/src/screens/Generating.tsx
- frontend/src/screens/Game.tsx
- frontend/src/screens/Victory.tsx
- frontend/src/App.tsx
- frontend/src/main.tsx
- frontend/index.html
EOF
;;
13)
cat <<'EOF'
Read docs/operations/15_acceptance_and_tests.md sections 15.3 and 15.4.
Implement:
- backend/tests/conftest.py (shared fixtures including testcontainers Postgres + Redis)
- backend/tests/unit/test_dice.py
- backend/tests/unit/test_engine.py
- backend/tests/unit/test_theme.py
- backend/tests/unit/test_validation.py
- backend/tests/integration/test_auth_flow.py
- backend/tests/integration/test_generation_pipeline.py
- backend/tests/integration/test_game_turn.py
- frontend/src/__tests__/store.auth.test.ts
- frontend/src/__tests__/store.game.test.ts
- frontend/src/__tests__/screens.Landing.test.tsx
- frontend/src/__tests__/screens.Game.test.tsx
EOF
;;
*)
  echo "Unknown round: $ROUND. Valid range: 1-13."
  exit 1
  ;;
esac
