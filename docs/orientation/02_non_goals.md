# 02. Non-Goals

> [!note] **Section 2 of 17** · [↑ Index](00_README.md) · [← 01. Overview & Goals](01_overview.md) · [03. Tech Stack & Dependency Rationale →](03_tech_stack.md)

---

## 2.1 Product non-goals

DeckGen RPG v1 does not offer, and will not offer, the following without an explicit product re-scoping:

- **Multiplayer.** v1 is single-player (1 human + 3 AI). Multiplayer is the headline feature of v2 and has hooks in the v1 schema (§7.12) and architecture (§4.14).
- **Mobile native apps.** The web app is mobile-responsive; no iOS/Android builds.
- **Payments, subscriptions, in-app purchases.** The v1 product is free-to-use.
- **Social features.** No following, feeds, messaging, public galleries, or user-to-user content sharing.
- **Deck-trading or user-to-user content.** Decks are scoped to the game that generated them; they are not published, browseable, or traded.
- **Account recovery beyond magic-link email.** If a user loses access to their email, they lose access to their account. No phone verification, no security questions, no customer support recovery flow.
- **Internationalization.** UI and LLM prompts are English-only.
- **Accessibility beyond WCAG AA.** AA is the commit; AAA is out of scope.
- **Replay or share-a-game features.** No "replay this game turn by turn" view, no public URL for a completed game.
- **Custom avatars or character-customization** beyond the AI-selected class and emoji.
- **Audio.** No sound effects, no background music, no voice narration.
- **Content moderation on user prompts.** Prompts pass through to the LLM without a classifier gate in v1; reliance is on the provider's built-in safety. Content moderation is a v2 item (§16.6).

## 2.2 Engineering non-goals

The following are deliberately absent from the codebase:

- **Kubernetes or other container orchestration.** The app runs as docker-compose locally, as Fargate tasks / Fly machines / single-host compose in production. No EKS, no GKE, no Helm charts.
- **Microservices.** The backend is a single Python monolith. No message queues, no event buses, no service mesh.
- **Background worker processes.** FastAPI `BackgroundTasks` handles deck generation. No Celery, no RQ, no Arq.
- **Kafka, RabbitMQ, or any message broker.** Redis pub/sub handles the v2 WebSocket pattern when it arrives.
- **A separate admin dashboard app.** Admin routes (when added in v2) live in the same backend, gated by `require_admin` dependency (§8.10).
- **GraphQL.** REST over JSON, shaped by Pydantic (§12).
- **An ORM beyond SQLAlchemy core + Alembic.** No SQLModel, no Tortoise ORM, no Prisma.
- **A frontend routing library.** Screen is a Zustand enum (§13.2).
- **A CSS framework.** Vanilla CSS with CSS custom properties for design tokens (§13.9). No Tailwind, no styled-components, no CSS-in-JS.
- **A component library.** Eight hand-rolled components (§13.8). No shadcn/ui, no Material, no Chakra.
- **A form validation library in the frontend.** Two forms; Pydantic does the real validation server-side (§13).
- **Codegen for TypeScript types from Pydantic.** `types/api.ts` is hand-maintained in v1 (§13.10) with a clear PR discipline.
- **A custom auth framework.** Magic-link flow written from scratch in ~200 lines (§8). No Authlib, no python-jose juggling, no Passlib (no passwords to hash).
- **Feature flags.** Everything that v1 does, it does unconditionally. A feature-flag system is a v2 concern if needed.
- **CI auto-deploy.** GitHub Actions runs tests and builds; deployment is manual (§14.15). Release tag-triggered deploy is a v2 item.
- **Centralized logging / tracing backend.** Structured logs to stdout; Sentry for errors. No Prometheus, no Grafana, no Jaeger, no OpenTelemetry collector.
- **Admin tooling.** No user management UI, no game-inspection UI, no moderation UI. v2 territory.

These absences are not preferences; they are load-bearing decisions. Removing them from scope lets the v1 build be finished.


