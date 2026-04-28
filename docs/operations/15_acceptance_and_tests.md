# 15. Acceptance Criteria & Test Plan

> [!note] **Section 15 of 17** · [↑ Index](00_README.md) · [← 14. Deployment & Operations](14_deployment_and_ops.md) · [16. v2 Roadmap & Extension Points →](16_v2_roadmap.md)

---

## 15.1 Philosophy

This section is the "definition of done" gate for v1. It consolidates the test strategies scattered through §4.13, §9.13, §10.12, §11.14, §12, §13.14, and §14.16 into one canonical list. When everything in §15 is green, v1 is shippable.

Three tiers of testing, roughly in order of value per minute of solo-dev attention:

- **Unit tests** — fast (<1s each), isolated, deterministic. Run on every save in dev, run in CI, must be green before a PR merges.
- **Integration tests** — real Postgres + Redis (testcontainers), mocked LLM. Run in CI; also run locally before significant changes.
- **Smoke tests against real LLM** — opt-in via `RUN_LLM_TESTS=1`, not run in CI, run manually before release or after prompt changes. Costs ~$0.50 per full pass.

Acceptance is framed in terms of user-facing outcomes, not implementation. "A user who submits a custom prompt sees their deck appear card-by-card" is an acceptance criterion; "the `generate_deck_with_titles` function yields card events" is a test detail that supports it.

## 15.2 User-facing acceptance criteria

Ten scenarios. Each is demonstrable end-to-end. Passing all ten is the primary user-facing gate.

**AC-1: First-time visitor plays a default-theme game to completion.**
- *Given* a fresh browser with no cookies
- *When* the user visits `https://app.deckgen.example` and clicks "Start new adventure" with an empty prompt
- *Then* a default-theme game starts in <5s (fixture path, no LLM call), the user plays through turns until any player reaches 50 SP, the victory screen appears with the generated victory narrative, and the user returns to the landing page successfully.

**AC-2: Custom-prompt game generates and plays.**
- *Given* a fresh guest visitor
- *When* the user enters the prompt "A derelict starship orbiting a dying sun", optional tone "horror", and submits
- *Then* the Generating screen appears immediately, cards stream in (first card within 10s, full deck within 60s p95), companions appear as a bottom row, the game transitions automatically to the Game screen, and turns resolve with themed narrative text.

**AC-3: Registered user receives and uses a magic link.**
- *Given* a user enters their email on the Login screen
- *When* they submit and then click the link in the email they receive within 60 seconds
- *Then* they land on the Verify screen, are automatically signed in, see `MeResponse.is_guest == false`, and are routed to either PromptEntry (no prior games) or Game (active game exists).

**AC-4: Guest-to-account merge preserves in-progress game.**
- *Given* a guest user with an active game at round 3
- *When* they sign in with a fresh email via magic link while the game is in progress
- *Then* upon returning, the same active game is listed under their authenticated account and resumes exactly where it left off.

**AC-5: Session resume survives a browser refresh mid-game.**
- *Given* a user is mid-game with SP awarded, dice rolled but not committed
- *When* they refresh the page
- *Then* the Game screen re-hydrates in the same state (same chapter, SP totals, pending dice shown, phase=card).

**AC-6: Failed generation shows a helpful error, not a broken state.**
- *Given* the LLM provider is forced to fail 3 times in a row (simulated)
- *When* a user submits a prompt
- *Then* the Generating screen transitions to a friendly error message "The narrative engine couldn't weave your tale. Try a different prompt." with a `request_id` shown; the game row is marked `status=failed`; the user can click "Back" and try again.

**AC-7: Per-user rate limit enforces.**
- *Given* a user has created `RL_DECKS_PER_USER_PER_DAY` games today
- *When* they attempt to create an 11th
- *Then* the server returns 429 with a `retry_after` value and the frontend shows a toast "You've reached your daily limit. Try again in X hours."

**AC-8: Daily LLM budget breaker fires.**
- *Given* the daily LLM spend has crossed `DAILY_LLM_BUDGET_USD`
- *When* any user attempts to create a new game
- *Then* the server returns 503 `budget_exceeded` with retry-after set to midnight UTC; *games already in progress continue to resolve turns* (narrative calls bypass the breaker's new-game gate).

**AC-9: Deck cache hit serves a repeat prompt without LLM call.**
- *Given* a user previously generated a game with prompt X, and the cache is warm
- *When* another user submits exactly the same normalized prompt
- *Then* the deck is served from cache (companions still generated fresh), the SSE stream completes in <5s, and the Redis cost counter does not increment from the deck call.

**AC-10: Logout clears session both client-side and server-side.**
- *Given* a logged-in user
- *When* they click Logout
- *Then* the session cookie is cleared, the Redis session key is deleted, and attempting to reuse the old session cookie value (e.g., via DevTools) returns 401.

## 15.3 Backend test-coverage expectations

Qualitative targets per module. Every module listed below has at least these tests; tests beyond this list are welcome but not required for v1 acceptance.

| Module | Required coverage |
|---|---|
| `engine/dice.py` | 100% unit; all 6 d6 values mapped; seeded rolls reproducible |
| `engine/game.py` | Every public function (`roll_dice`, `commit_turn`, `load_game_for_user`, `new_game_state_for_player`) has ≥1 happy-path test and ≥1 error-path test (wrong phase, wrong owner) |
| `engine/ai_turn.py` | AI round with 1/2/3 AI turns (short-circuit on AI win); batched reactions success + fallback-on-failure |
| `engine/chapters.py` | Chapter advance at expected rounds; clamp at last title |
| `engine/persistence.py` | Roundtrip: save state → load state → field-by-field equality |
| `generation/pipeline.py` | Cache hit path; cache miss path; default-theme fixture path; parallel failure cancels peer; sanity-check rejections |
| `generation/cache.py` | Get/set roundtrip; UUID reissuance on read; cache-bypass flag skips reads |
| `llm/client.py` | Each of the 4 public functions happy-path with mocked provider; retry-on-schema-failure; timeout; breaker-open short-circuit |
| `llm/prompts.py` | Template rendering with StrictUndefined raises on missing var; hot-reload picks up changes in dev |
| `auth/magic_link.py` | Issue → verify happy path; expired token rejected; consumed token rejected; constant-time verify |
| `auth/session.py` | Issue guest session; issue authenticated session; sliding TTL renewal; delete session |
| `middleware/rate_limit.py` | Each bucket enforces limit; Retry-After header correct |
| `routes/*.py` | Every endpoint has a TestClient integration test for at least one success and one failure status |

**What's not covered:** content quality from the LLM (human review), cross-provider equivalence (manual spot-check), production infrastructure (covered by the operational checklist in §14.16).

## 15.4 Frontend test-coverage expectations

| Module | Required coverage |
|---|---|
| `store/auth.ts` | Each action has a unit test with mocked API client; login, verify, logout mutations land correctly |
| `store/game.ts` | `createGame` transitions to generating; `endTurn` with winner transitions to victory; `rollDice` stores pending dice |
| `store/generation.ts` | SSE events (card, titles, companions, done, error) mutate state correctly; cleanup on stopStream |
| `api/client.ts` | Error parsing produces `ApiError` with correct fields; credentials + CSRF headers attached |
| `hooks/useDeckStream.ts` | Hook lifecycle — subscribes on mount, unsubscribes on unmount |
| `components/*.tsx` | Each component renders with representative props; interactions fire expected callbacks; accessibility roles present |
| `screens/*.tsx` | Each screen has one happy-path RTL test with MSW-mocked API and hydrated store |

**Accessibility automation:** `vitest-axe` or equivalent runs `axe-core` on each component's rendered output; any WCAG-AA violation fails the test.

## 15.5 Manual QA checklist (pre-launch)

Run in order, in production, on a clean browser session.

**Visitor flow:**
- [ ] Fresh visit to landing page loads in <2s over reasonable network
- [ ] "Start new adventure" → empty prompt → default game starts and plays to completion
- [ ] "Start new adventure" → custom prompt ("A village of sentient crows who remember too much") → deck streams in, companions appear, turns work
- [ ] Cards flip with animation; dice spin on roll; SP bars animate on award
- [ ] Chronicle log shows human and AI narrative text for each turn
- [ ] Victory screen appears at 50 SP with victory narrative rendered

**Auth flow:**
- [ ] Sign up with a real (private) email → receive magic link within 60s → click link → signed in
- [ ] `MeResponse` after verify has `is_guest=false`, email populated, session cookie present (DevTools → Application)
- [ ] Log out → session cookie cleared → attempt a mutating action → 401
- [ ] Log back in → active game (if any) still in `active_games`, resumable
- [ ] Request magic link twice in a row → first link is invalidated (clicking it fails); second works
- [ ] Request 6 magic links in an hour → 6th returns 429 (or silently succeeds but is rate-limited at email send)
- [ ] Click an expired magic link (wait 61+ minutes) → friendly "invalid or expired" message

**Resume flow:**
- [ ] Mid-game, refresh browser → state returns identically (SP, chapter, pending dice if rolled)
- [ ] Mid-game, close tab, reopen after 30 min → state returns identically
- [ ] Start a game in one browser, log out, log in same account in another browser → game appears in active_games

**Failure-path flow:**
- [ ] Submit a prompt while `DAILY_LLM_BUDGET_USD` is at limit (simulate via Redis INCR) → 503 `budget_exceeded` with clear user message
- [ ] Temporarily misconfigure `LLM_API_KEY` → generation fails → user sees "try a different prompt" screen, not a raw stack trace
- [ ] Disable network mid-game → dice-roll request fails → toast appears, UI still usable
- [ ] Rate-limit check: create 11 games as same user within 24h → 11th returns 429 with correct retry_after

**Security checks:**
- [ ] View page source — no API keys visible anywhere in shipped JS
- [ ] DevTools → Cookies — session cookie has HttpOnly, Secure, SameSite=None
- [ ] CORS check: from a different origin via curl/fetch with credentials → blocked by browser (preflight fails)
- [ ] SQL: random game_id in URL for a user who doesn't own it → 404 (not 403 — enumeration defense)
- [ ] DevTools → Network: no direct calls to LLM provider URLs from the browser

**Deployment readiness:**
- [ ] All items in §14.16 Operational Checklist complete
- [ ] Sentry test event confirmed in dashboard
- [ ] Backup tested at least once (restore from most recent backup to a scratch database)

## 15.6 Smoke-test reference data

Four canonical prompts exercised by the opt-in real-LLM smoke suite. Same set as §9.13; listed here as the reference bank.

| Prompt | Tone hint | Purpose |
|---|---|---|
| `"A village of sentient crows who remember too much"` | `cozy` | Non-combat, character-driven; tests that deck respects low-stakes feel |
| `"A derelict starship orbiting a dying sun"` | `horror` | Sci-fi setting; tests that non-fantasy themes produce appropriately-themed cards and companions |
| `"The last mountain pass before the empire falls"` | `epic` | Traditional fantasy stakes; tests baseline quality |
| `"A quiet inn at the edge of the dreaming city"` | `surreal` | Non-literal prompts; tests that the LLM doesn't flatten surreal into generic fantasy |

Each smoke test asserts:
- `GeneratedDeck` passes Pydantic validators (§6.4)
- All 5 card types appear
- ≤25% legendary
- SP ranges honored per outcome tier
- 3 companions generated, names distinct, all required fields populated
- `suggested_human_class` is one of the `PlayerClass` enum values
- Per-turn narrative call for an arbitrary card/outcome returns a string within length bounds
- Victory narrative call returns a string within length bounds

**Not asserted:** content quality, coherence, thematic fit. That's human review during prompt tuning.

**Fixtures** produced by these prompts (pinned LLM output for regression comparison) live at `backend/tests/fixtures/smoke_*.json` and are regenerated deliberately when a prompt template changes.

## 15.7 Performance acceptance criteria

Not hard gates — "if you break one of these by 2x, something obvious is wrong." All targets assume single-player v1 on modest infra (Fly shared-cpu-1x or equivalent).

| Operation | p50 target | p95 target |
|---|---|---|
| Landing page first contentful paint | <1s | <2.5s |
| `GET /api/me` | <100ms | <300ms |
| `POST /api/games` (returns 202) | <200ms | <500ms |
| SSE first card event (from stream open) | <4s | <12s |
| Full deck stream complete | <30s | <60s |
| `POST /api/games/{id}/roll-dice` | <100ms | <250ms |
| `POST /api/games/{id}/end-turn` (turn narrative LLM call) | <4s | <10s |
| `GET /api/games/{id}` (resume) | <150ms | <400ms |
| End-turn → victory narrative (when winning turn) | <10s | <25s |

**How to measure.** Structured log events for each request record `duration_ms`. Ingest a day's logs into any analytics tool (jq piped to sqlite is enough for v1) and compute percentiles. If a metric is persistently off target, open a profiling investigation — but don't block release on 0.1s regressions.

**Not in scope for v1:**
- Load testing — single-player, load is trivial
- Multi-region latency — v1 runs in one region

## 15.8 Security sanity checks

A bounded list. Every item must be verified before v1 launch.

- [ ] **No secrets in git history.** Run `git log -p | rg -i 'api_key|secret|password|bearer'` → no hits outside `.env.example` placeholders.
- [ ] **No API keys in frontend bundle.** After `pnpm build`, `rg 'sk-|re_|anthr' dist/` → no hits.
- [ ] **CORS allowlist is not `*` in production.** `ALLOWED_ORIGINS` contains only the real frontend origin(s). Verified by grepping the prod env and by testing cross-origin requests.
- [ ] **Redis not publicly accessible.** In Recipe 1 (VPS), Redis is compose-internal only. In Recipe 2 (AWS), ElastiCache SG allows inbound from Fargate SG only. In Recipe 3 (Fly/Upstash), Upstash URL includes a secret in the connection string.
- [ ] **Postgres not publicly accessible.** Same pattern — no inbound rule on port 5432 from the public internet in any recipe.
- [ ] **HTTPS enforced.** HTTP requests redirect to HTTPS; verified by `curl -I http://app.deckgen.example` → 301/308 to HTTPS.
- [ ] **Session cookies have HttpOnly, Secure, SameSite=None.** Verified by DevTools or `curl -I` on a verify response.
- [ ] **Rate limiters gate in production.** Set a temporary very-low limit (e.g., 2/day), trigger the 3rd request, confirm 429. Revert the limit before launch.
- [ ] **No `LLM_CACHE_BYPASS=1` in production.** Prod `.env` audit.
- [ ] **No `ENV=development` in production.** Prod `.env` audit.
- [ ] **`SESSION_SECRET` is not the `.env.example` placeholder.** Exact-match compare against `.env.example` value → must not match.
- [ ] **Magic-link tokens are 64 hex characters stored as sha256 hashes.** Random sample of `magic_links.token_hash` → all 64 chars, all lowercase hex.
- [ ] **Health endpoints don't leak internals.** `curl /health` → minimal response body, no version strings, no stack traces.
- [ ] **Sentry PII scrubbing active.** Trigger a backend error with a prompt containing "test-pii-abc123" → verify Sentry event does NOT contain that string (it would be in the request body, which should be stripped).

## 15.9 "Done" gate for v1

A single checklist that means "v1 is shippable." Every box ticked.

**Tests green:**
- [ ] Backend unit + integration tests pass in CI
- [ ] Frontend unit + component + screen tests pass in CI
- [ ] Real-LLM smoke suite passed at least once on the release candidate (~$0.50 per pass)
- [ ] Accessibility automation green (`vitest-axe` no violations)
- [ ] Backend type check (`ruff`, `mypy` if adopted) and lint clean
- [ ] Frontend type check (`tsc --noEmit`) and lint clean

**Acceptance criteria demonstrated:**
- [ ] All 10 criteria in §15.2 verified manually on the release candidate

**Manual QA:**
- [ ] All items in §15.5 checklist complete on production infrastructure (not staging)

**Operations:**
- [ ] All items in §14.16 Operational Checklist complete
- [ ] Security sanity checks in §15.8 complete
- [ ] Performance targets in §15.7 met on production measurement

**Code hygiene:**
- [ ] No `# TODO(v1)` or `// TODO(v1)` comments remain in committed code
- [ ] No `console.log` or `print(...)` debug statements in committed code (frontend ESLint and backend ruff catch these)
- [ ] No commented-out code blocks over 5 lines
- [ ] `README.md` reflects the as-shipped setup steps
- [ ] `.env.example` includes every env var the code actually reads

**Once every box above is ticked, v1 is shippable.**


