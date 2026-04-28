# 16. v2 Roadmap & Extension Points

> [!note] **Section 16 of 17** · [↑ Index](00_README.md) · [← 15. Acceptance Criteria & Test Plan](15_acceptance_and_tests.md) · [17. Appendix: Prompt Templates →](17_prompt_templates.md)

---

## 16.1 Philosophy

v1 was designed with v2 hooks in mind — not speculatively, but concretely. This section is a map, not a spec: it points at the seams where the five v2 themes plug into the v1 codebase, rough-sizes each, and names what's explicitly out of scope.

Nothing in v2 is committed. The premise of the v1-first approach is that we'll learn things during v1 that make some of these items more or less urgent, or that surface v2 work we haven't yet considered. This roadmap is a forward compass, not a commitment.

Each theme below is a short paragraph: what changes, where in v1 it attaches, rough solo-dev effort estimate.

## 16.2 Theme 1 — Multiplayer

**What changes:** up to four humans per match, AI fills empty seats. Turns remain sequential, synchronized in real time across connected clients.

**Attach points in v1:**
- **Database** — new `match_participants` table (§7.12 shape already sketched), one row per seat per game. `games.owner_user_id` column remains to identify the game's creator; ownership queries continue to work. Migration is ~30 lines: create table, backfill one participant row per existing game, leave `games.owner_user_id` alone. Zero data loss.
- **Real-time** — new `routes/websocket.py` module mounted on `/ws/games/{game_id}`. On turn commit, the engine publishes to a Redis pub/sub channel `game:{game_id}:events`; the WebSocket layer subscribes and fans out to all seated humans. Redis is already in the stack (§4.2).
- **Engine** — `commit_turn` stays nearly the same; the change is that `current_player_index` cycles through humans too, not just human-at-0 then three AIs. The seat-level logic (who's AI, who's human) reads from the new `match_participants` rows.
- **Rate limiting** — a third bucket `rl:match:{game_id}` on narrative calls prevents a single game from draining the global budget. Middleware from §4.10 extends trivially.
- **Lobby flow** — new screens (CreateMatch, JoinMatch, Lobby) and new endpoints (`POST /api/matches`, `POST /api/matches/{id}/join`). Frontend screen enum gains `"lobby"`.

**Rough scope:** ~2 weeks solo-dev work, dominated by the WebSocket protocol design and reconciliation logic (disconnection, reconnection, catch-up from missed events).

## 16.3 Theme 2 — Analytics & Admin

**What changes:** aggregate data on user behavior — retention, session length, prompt patterns, card-generation quality signals, deck reuse, conversion from guest to registered user. Admin UI to inspect the data.

**Attach points in v1:**
- **Event emission** — already done. v1 emits structured log events at every meaningful action: `http.request.start`, `http.request.end`, `llm.call`, `pipeline.cache_hit`, `pipeline.cache_miss`, `pipeline.failed`. Each event carries `request_id`, `user_id`, and domain-specific fields (§4.13, §9.7, §14.8). v2 adds nothing to v1 code at emission time.
- **Analytics sink** — a subscriber that receives the event stream. Options: pipe stdout JSON into a warehouse (DuckDB, ClickHouse, or hosted Axiom/Panora), or have the backend fire-and-forget a second write to a warehouse. *Recommended:* log-based, zero in-flight overhead on user requests.
- **Analytics schema** — a formal event taxonomy (`DeckGenerated`, `GameStarted`, `TurnTaken`, `GameCompleted`, `PromptSubmitted`) as a typed subset of the v1 log events. Pydantic models mirrored in the warehouse DDL.
- **Historical path queries** — optional GIN index on `turns.event_json` for JSONB path queries (§7.12). Cheap to add, enables "how often does card X appear in the cache-hit population."
- **Admin routes** — `routes/admin.py` behind `Depends(require_admin)` from §8.10. The dependency and `users.is_admin` column are already in place.
- **Admin UI** — new React screens protected by the `require_admin` dep on their corresponding API routes. Can live in the same frontend app, gated by a feature flag or separate subdomain.

**Rough scope:** ~1 week solo-dev work to stand up the sink + taxonomy + basic dashboards. The admin UI is +1 week depending on depth.

## 16.4 Theme 3 — Auth hardening

**What changes:** OAuth login (Google, GitHub, Discord), "log out all devices" flow, optional 2FA for admin accounts, anomaly detection on suspicious logins.

**Attach points in v1:**
- **OAuth providers** — new endpoints `POST /api/auth/oauth/{provider}` alongside magic-link. They issue a session via the same `session_store.issue(...)` path. No changes to the `users` table unless we support multiple providers per user, in which case a new `external_auth_identities` table.
- **Multi-device logout** — `user_sessions:{user_id}` Redis set is already maintained in v1 (§8.5). v2 adds `GET /api/me/sessions` (list) and `POST /api/me/sessions/logout-all` (iterate + DEL).
- **2FA** — optional `users.totp_secret` column; `POST /api/auth/verify` checks for a TOTP code when the column is populated. Invisible to users without 2FA enabled.
- **Anomaly detection** — `magic_links` table already records `ip_address` and `user_agent` per issuance. v2 adds a pre-verify check: if this verification comes from a geographically distant IP vs. prior sessions for the same user, require an extra "was this you?" email confirmation step.

**Rough scope:** ~1 week solo-dev work for OAuth + multi-device logout. 2FA and anomaly detection are additional days each, independently shippable.

## 16.5 Theme 4 — LLM and cost controls

**What changes:** provider-specific optimizations (Anthropic prompt caching, OpenAI strict schema mode), per-user daily USD budget caps (complementing the global breaker), multi-region provider failover, async batch generation for multiplayer at scale.

**Attach points in v1:**
- **Single chokepoint stands.** `llm/client.py` (§9.2) is still the only place LLM calls happen. Every v2 item in this theme lands inside this module.
- **Per-user USD cap** — the counter `counter:llm:spend:user:{user_id}:{date}` is already incremented per call (§9.7). v2 adds a check at the top of LLM functions alongside `check_breakers()`: if the per-user counter exceeds a per-user cap from settings, raise `UserBudgetExceededError`. Error surface mirrors `LLMBudgetExceededError`.
- **Provider-specific caching** — Anthropic's prompt caching can save significant cost on repeated system prompts (the deck-gen prompt is ~800 tokens identical across users). v1's portable-only constraint deferred this; v2 adds a model-string-keyed branch in `llm/client.py` that opts in when the string matches `anthropic/*`.
- **Multi-region failover** — LiteLLM supports `fallbacks` config. v2 adds a small ordered list: primary model, then a secondary in a different region/provider, on transport failures. Circuit breakers unchanged.
- **Async batch generation** — when multiplayer is live, a popular deck could be requested by many players near-simultaneously. A batch-request layer in front of the pipeline deduplicates in-flight cache misses for the same prompt hash so only one LLM call fires. Scope: ~50 lines in `generation/pipeline.py`.

**Rough scope:** ~1 week total, but each item is independently scope-able. Per-user cap is a half-day; prompt caching is a day; failover is a day; batch is a day or two.

## 16.6 Theme 5 — Content safety and operational maturity

**What changes:** content moderation on user prompts before they reach the LLM, auto-deploy from CI, Playwright E2E, Sentry source maps, Prometheus metrics.

**Attach points in v1:**
- **Content moderation** — a new check in `generation/pipeline.py` between theme normalization and cache check. Runs the user's prompt through a moderation API (OpenAI moderation endpoint, Google Perspective, Anthropic's classification models, or a small local classifier). On reject: raise a new `ContentRejectedError` → `SanityCheckFailed` path → user sees "We can't generate a game for that prompt. Please try a different one." Full redaction from logs and Sentry.
- **CI auto-deploy on release tag** — the v1 GitHub Actions workflows (§14.15) are deliberately split and paused before deploy. v2 adds a deploy job triggered on `v*` tags that `fly deploy` / `aws ecs update-service`. Gated on manual tag creation so it's never automatic from commits.
- **Playwright E2E** — v1 ships with a manual QA checklist (§15.5). v2 automates the critical flows: full game from empty prompt, magic-link login, custom-prompt generation, session resume. Runs in CI on a release candidate, not on every PR (cost and flake tradeoffs).
- **Sentry source-map upload** — frontend build emits source maps; v2 uploads them to Sentry during CI so stack traces in error reports are readable. Configuration lives in the frontend CI workflow.
- **Prometheus `/metrics` endpoint** — backend exposes metrics (LLM call duration histogram, turn latency, cache hit rate, circuit breaker opens). v1 emits these as structured log events; v2 adds a second emission path via `prometheus-client`. Scrape-friendly for self-hosted monitoring.
- **Per-user daily USD cap UI** — admin setting, visible to users in a settings screen. Depends on the per-user cap from Theme 4.

**Rough scope:** ~1–2 weeks total. Content moderation is the single largest piece (~half that time) and has implications the team should discuss before building — what's the false-positive rate, what appeals process exists, what gets logged for review.

## 16.7 Explicit v2 non-goals

Items that should **not** land in v2 without explicit product re-scoping. Naming them here keeps v2 disciplined.

- **Payments and subscriptions.** DeckGen RPG v1 and v2 are free-to-use. Introducing payments means: pricing architecture, payment-provider integration, subscription lifecycle management, refund flows, invoicing, tax handling. This is a business-level decision, not a technical upgrade.
- **Social features.** Following, feeds, public deck galleries, user-to-user messaging. Social systems have moderation, harassment, and privacy implications that dwarf the engineering work. Only justified if a clear product thesis demands them.
- **Mobile native apps.** iOS / Android builds. The v1 web app is mobile-responsive; native apps are a 10× investment for a product with this scale of value.
- **Internationalization.** Translating the UI and LLM prompts into multiple languages. Prompt-quality iteration is already the hardest part of v1; doing it across 5 locales is 5× the effort. Revisit when there's clear per-locale demand.
- **Game-mechanic expansions.** New card types, multi-deck games, card trading, player-created decks. Each is a product-level scope expansion, not a v2 infrastructure item.

**Two lists.** The themes above (16.2–16.6) describe v2's *how* — infrastructure and feature enablement. The non-goals list describes v2's *what it is not* — product-level expansions that would demand their own planning cycle.

## 16.8 How to use this roadmap

When the engineering team (or future-you) returns to pick up v2:

1. **Re-read this section first.** Sanity-check that v1 learnings don't invalidate the assumptions here.
2. **Pick one theme.** Don't start on multiplayer and analytics simultaneously — they have almost no shared infrastructure, so interleaving doesn't accelerate either.
3. **Open the corresponding v1 sections** referenced in that theme's "Attach points." The seams are real; the code already bends toward accepting them.
4. **Re-scope.** The effort estimates here are rough and pre-v1-launch; real estimates come from specifics you know after operating v1 for a while.

No v2 code gets written based on this section alone. This is a direction, not a blueprint.


