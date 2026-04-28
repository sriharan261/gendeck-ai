# 01. Overview & Goals

> [!note] **Section 1 of 17** · [↑ Index](00_README.md) · _(first section)_ · [02. Non-Goals →](02_non_goals.md)

---

## 1.1 What this document is

This document is the v1 engineering specification for DeckGen RPG. It is written to be read top-to-bottom by a solo developer who will build the application using Claude Code. Every architectural decision is made, every module has a defined responsibility, every schema is typed, every prompt is specified.

The document is large (17 sections, ~7500 lines). It is not meant to be held in working memory at once. The solo dev is expected to read §1–§5 to orient, then work through the build section by section, referring back to schemas and contracts in §6–§17 as needed.

## 1.2 What DeckGen RPG v1 is

DeckGen RPG is a single-player narrative card game played in a web browser. The player provides a theme (a freeform prompt, optionally supplemented with tone and motif hints) and the system generates a full themed story deck — 24–30 narrative cards, three AI companions, chapter titles — which is then played as a turn-based dice-and-cards game to a 50-story-point win condition.

The novelty of the product is in the generation step: the same deterministic game mechanics (d6 → outcome tier → story points, played through three chapters to 50 SP) are played across wildly different themes — cozy mystery, sci-fi horror, epic fantasy, surreal — with the card content, companion casts, and narrative voice generated per-game from the player's prompt.

Under the hood, v1 is a two-service web application: a FastAPI backend and a React SPA frontend, with Postgres for durable state and Redis for cache and sessions. A single LLM client module (`llm/client.py`) hosts every model call, using LiteLLM + Instructor for provider-agnostic typed-output generation. Generation runs as a background task with cards streamed to the client via SSE as they're produced.

## 1.3 Goals

**Product goals:**
- A returning player can complete a full game (~15–20 minutes) on any theme they can describe in a sentence.
- Generated decks feel genuinely themed — a cyberpunk prompt does not produce a deck that happens to mention "cybernetic" three times and is otherwise generic fantasy.
- The game is playable on a mobile-sized browser window (responsive from 375px wide upward).
- Failure modes degrade gracefully: LLM outage doesn't crash in-progress games; failed generation produces a clear "try a different prompt" screen rather than a stack trace.

**Engineering goals:**
- Shippable by a solo developer working with Claude Code in a reasonable time frame (weeks, not months).
- Every production-path invariant is enforced by a typed schema, a validator, or an explicit test — not by convention.
- LLM provider can be swapped via an env variable. No code change should be required to move between OpenAI, Anthropic, or any LiteLLM-supported provider.
- v2 extension points (multiplayer, analytics, admin tooling) are reachable from v1 without breaking migrations or foundational rewrites (§16).

**Operational goals:**
- Daily LLM cost is bounded by a configurable budget ceiling (default $10/day), enforced by a circuit breaker.
- All sensitive data (passwords, LLM keys, session secrets) never appears in the frontend bundle, git history, or error reports.
- Three deployment paths — self-hosted VPS, AWS Fargate, Fly.io — are documented end-to-end with cost estimates (§14.12–§14.14).

## 1.4 What v1 delivers (in one paragraph)

A deployable web application where a visitor arrives at the landing page, clicks "Start new adventure," either submits a custom prompt or accepts the default theme, watches their deck generate card-by-card, and plays a complete narrative game against three AI companions to a victory or defeat. Authenticated users can pause and resume games across sessions and devices. The system gracefully handles LLM failures, rate-limits abuse, enforces a daily cost ceiling, and ships with a documented path to the v2 multiplayer feature set.

## 1.5 How this document is organized

The 17 sections are ordered so that a solo dev reading top-to-bottom encounters decisions before they need the decisions' consequences:

- **§1–§3** — orientation: what we're building, what we're not, what technology
- **§4–§5** — architecture: component-level view, file-level view
- **§6–§7** — data: Pydantic schemas, Postgres tables
- **§8–§12** — backend: auth, LLM layer, generation pipeline, game engine, REST API
- **§13** — frontend
- **§14** — deployment & operations, including three production recipes
- **§15** — acceptance criteria & test plan (the "definition of done")
- **§16** — v2 roadmap, directional only
- **§17** — full verbatim prompt templates


