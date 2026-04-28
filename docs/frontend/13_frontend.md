# 13. Frontend

> [!note] **Section 13 of 17** · [↑ Index](00_README.md) · [← 12. REST API](12_rest_api.md) · [14. Deployment & Operations →](14_deployment_and_ops.md)

---

## 13.1 Philosophy

React + Vite + TypeScript strict. No router (one app, six screens, switch on a store enum). CSS modules + CSS custom properties for styling — no Tailwind, no styled-components, no component library. Zustand for state. Hand-rolled components (~8 total). Zero runtime dependencies beyond React itself and MSW (dev only).

The stack is deliberately boring. Every piece a solo dev can understand in one sitting, every dependency auditable, and when Claude Code generates the frontend it has no obscure framework conventions to misuse.

Three cardinal rules:
1. **`api/client.ts` is the only file that calls `fetch`.** Every other call goes through the typed endpoint wrappers in `api/*`.
2. **Components receive props, stores receive actions.** Components never subscribe to stores directly — hooks do, and hooks pass values in as props.
3. **Type parity with the backend is hand-maintained** and PR-reviewed. `types/api.ts` mirrors `schemas/api.py`. When one changes, the other changes in the same commit.

## 13.2 Screen flow

```
              ┌─────────┐
              │ Landing │◀─────────────────────────┐
              └────┬────┘                          │
                   │                               │
   ┌───────────────┼───────────────┐               │
   │               │               │               │
   │  guest         authed but no   has active     │
   │  wants login   active games   game             │
   │   │            │               │               │
   │   ▼            ▼               ▼               │
   │ ┌───────┐   ┌─────────────┐  ┌────┐            │
   └▶│ Login │──▶│ PromptEntry │  │Game│────────────┤
     └───┬───┘   └──────┬──────┘  └──┬─┘            │
         │              │            │              │
  magic-link            │            │              │
  verified              ▼            │              │
         │        ┌────────────┐     │              │
         └───────▶│ Generating │─────┘              │
                  └────────────┘                    │
                                                    │
                                    win condition   │
                                    triggered       │
                                           │        │
                                           ▼        │
                                    ┌────────────┐  │
                                    │  Victory   │──┘
                                    └────────────┘
```

**Transitions triggered by:**
- `Landing` → `Login`: user clicks "Sign in"
- `Landing` → `PromptEntry`: guest user clicks "Start new adventure"
- `Landing` → `Game`: user clicks a resumable game in the list
- `Login` → `PromptEntry`: magic-link verify succeeds (no active games)
- `Login` → `Game`: magic-link verify succeeds (active game exists, auto-resume)
- `PromptEntry` → `Generating`: user submits prompt, backend returns 202
- `Generating` → `Game`: SSE `event: done` received; backend game row is `status=ready`
- `Generating` → `Landing` (error): SSE `event: error` received; error toast displayed
- `Game` → `Victory`: turn commit returns `winner_id != null`
- `Victory` → `Landing`: user clicks "Return to the realm"

**Screen is a single Zustand value** (`type Screen = "landing" | "login" | ...`). No URL mutations, no history API. If the user refreshes, they land on `Landing` and the Zustand store re-hydrates from `/api/me` (which returns their active games for resume).

## 13.3 Top-level app shape

```tsx
// src/App.tsx
import { useEffect } from "react";
import { useAppStore } from "./store";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Landing } from "./screens/Landing";
import { Login } from "./screens/Login";
import { PromptEntry } from "./screens/PromptEntry";
import { Generating } from "./screens/Generating";
import { Game } from "./screens/Game";
import { Victory } from "./screens/Victory";
import { ToastHost } from "./components/ToastHost";

export default function App() {
  const screen = useAppStore((s) => s.screen);
  const hydrate = useAppStore((s) => s.hydrate);

  useEffect(() => { hydrate(); }, [hydrate]);

  return (
    <ErrorBoundary>
      <ToastHost />
      {screen === "landing"    && <Landing />}
      {screen === "login"      && <Login />}
      {screen === "prompt"     && <PromptEntry />}
      {screen === "generating" && <Generating />}
      {screen === "game"       && (
        <ErrorBoundary fallback={<GameCrashedFallback />}>
          <Game />
        </ErrorBoundary>
      )}
      {screen === "victory"    && <Victory />}
    </ErrorBoundary>
  );
}
```

**Two error boundaries.** A top-level one (last-resort crash screen) and a per-screen one on `<Game />` specifically. Game is where most things can break mid-session (streaming, LLM errors, state desync); isolating it means a Game crash doesn't take the rest of the UI down — the user lands back on `Landing` with a toast.

## 13.4 Zustand store slices

One root store composed of three slices. Separate stores would force useless coordination between them (e.g., when login succeeds we want to navigate + clear generation state + refresh active games — cleaner as one slice-aware action).

```ts
// src/store/index.ts
import { create } from "zustand";
import { createAuthSlice, AuthSlice } from "./auth";
import { createGameSlice, GameSlice } from "./game";
import { createGenerationSlice, GenerationSlice } from "./generation";

export type Screen =
  | "landing" | "login" | "prompt"
  | "generating" | "game" | "victory";

export type AppStore = AuthSlice & GameSlice & GenerationSlice & {
  screen: Screen;
  setScreen: (s: Screen) => void;
  toasts: Toast[];
  pushToast: (t: Toast) => void;
  dismissToast: (id: string) => void;
  hydrate: () => Promise<void>;
};

export const useAppStore = create<AppStore>((set, get, api) => ({
  screen: "landing",
  setScreen: (s) => set({ screen: s }),
  toasts: [],
  pushToast: (t) => set((st) => ({ toasts: [...st.toasts, t] })),
  dismissToast: (id) => set((st) => ({ toasts: st.toasts.filter(t => t.id !== id) })),

  hydrate: async () => {
    try {
      const me = await api.auth.me();
      get().setUser(me);
    } catch (e) {
      // Not logged in or network error — stay on landing as guest
    }
  },

  ...createAuthSlice(set, get, api),
  ...createGameSlice(set, get, api),
  ...createGenerationSlice(set, get, api),
}));
```

**Auth slice:**
```ts
// src/store/auth.ts
export type AuthSlice = {
  user: MeResponse | null;
  setUser: (u: MeResponse | null) => void;
  login: (email: string) => Promise<void>;
  verify: (token: string) => Promise<void>;
  logout: () => Promise<void>;
};

export const createAuthSlice = (set, get, api) => ({
  user: null,
  setUser: (u) => set({ user: u }),
  login: async (email) => {
    await api.auth.login(email);
    // UX: show "check your email" inline on Login screen; no screen change
  },
  verify: async (token) => {
    const me = await api.auth.verify(token);
    set({ user: me });
    // Post-verify routing: if active game, resume; otherwise prompt entry
    const nextScreen = me.active_games.length > 0 ? "game" : "prompt";
    if (nextScreen === "game") get().loadGame(me.active_games[0].id);
    set({ screen: nextScreen });
  },
  logout: async () => {
    await api.auth.logout();
    set({ user: null, game: null, generation: null, screen: "landing" });
  },
});
```

**Game slice:**
```ts
// src/store/game.ts
export type GameSlice = {
  game: GameStateResponse | null;
  phase: "idle" | "rolling" | "committing";
  lastRoll: DiceRoll | null;
  createGame: (theme: ThemeInput, playerName: string) => Promise<void>;
  loadGame: (id: string) => Promise<void>;
  rollDice: () => Promise<void>;
  endTurn: () => Promise<void>;
};

export const createGameSlice = (set, get, api) => ({
  game: null,
  phase: "idle",
  lastRoll: null,

  createGame: async (theme, playerName) => {
    set({ screen: "generating", generation: { cards: [], titles: null, companions: null, progress: 0 } });
    const resp = await api.games.create({ theme, player_name: playerName });
    get().startStream(resp.game_id, resp.stream_url);
  },

  loadGame: async (id) => {
    const state = await api.games.get(id);
    set({ game: state, screen: "game" });
  },

  rollDice: async () => {
    set({ phase: "rolling" });
    try {
      const resp = await api.games.rollDice(get().game!.id);
      set({ lastRoll: resp.dice_roll, game: { ...get().game!, phase: resp.phase, pending_dice: resp.dice_roll } });
    } finally {
      set({ phase: "idle" });
    }
  },

  endTurn: async () => {
    set({ phase: "committing" });
    try {
      const resp = await api.games.endTurn(get().game!.id);
      set({
        game: resp.new_state,
        lastRoll: null,
        phase: "idle",
      });
      if (resp.new_state.winner_id !== null) {
        set({ screen: "victory" });
      }
    } catch (e) {
      set({ phase: "idle" });
      throw e;  // surfaces to component; toast shown by caller
    }
  },
});
```

**Generation slice:**
```ts
// src/store/generation.ts
export type GenerationSlice = {
  generation: {
    cards: GeneratedCard[];
    titles: string[] | null;
    companions: GeneratedCompanion[] | null;
    progress: number;       // 0..1, fractional (cards so far / expected)
  } | null;
  startStream: (gameId: string, streamUrl: string) => void;
  stopStream: () => void;
};

export const createGenerationSlice = (set, get, api) => {
  let sse: EventSource | null = null;

  return {
    generation: null,
    startStream: (gameId, streamUrl) => {
      get().stopStream();
      sse = api.stream.openDeckStream(streamUrl);
      sse.addEventListener("card",       (e) => { /* push card into generation.cards */ });
      sse.addEventListener("titles",     (e) => { /* set generation.titles */ });
      sse.addEventListener("companions", (e) => { /* set generation.companions */ });
      sse.addEventListener("done",       (e) => {
        const data = JSON.parse((e as MessageEvent).data);
        get().loadGame(data.game_id);  // transitions to "game" screen
        get().stopStream();
      });
      sse.addEventListener("error",      (e) => {
        const data = JSON.parse((e as MessageEvent).data);
        get().pushToast({ id: uid(), level: "error", message: data.message });
        set({ screen: "landing" });
        get().stopStream();
      });
    },
    stopStream: () => { sse?.close(); sse = null; },
  };
};
```

## 13.5 API client layer

Every network call goes through `api/client.ts`. Typed endpoints in `api/auth.ts` / `api/games.ts` / `api/stream.ts` call it.

```ts
// src/api/client.ts
import { env } from "../env";

const BASE = env.VITE_API_BASE_URL;

export class ApiError extends Error {
  constructor(
    public status: number,
    public errorCode: string,
    message: string,
    public requestId: string,
    public retryAfter: number | null = null,
  ) { super(message); }
}

type Method = "GET" | "POST" | "DELETE";

export async function request<T>(
  method: Method,
  path: string,
  body?: unknown,
): Promise<T> {
  const rid = crypto.randomUUID().replace(/-/g, "").slice(0, 16);
  const res = await fetch(`${BASE}${path}`, {
    method,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Deckgen-Client": "1",
      "X-Request-Id": `req_${rid}`,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (res.status === 204) return undefined as T;

  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(
      res.status,
      json.error_code ?? "unknown",
      json.message ?? res.statusText,
      json.request_id ?? "",
      json.retry_after ?? null,
    );
  }
  return json as T;
}
```

```ts
// src/api/auth.ts
import { request } from "./client";
import type { LoginRequest, MeResponse, VerifyRequest } from "../types/api";

export const auth = {
  login:  (email: string)         => request<void>("POST", "/api/auth/login",  { email } satisfies LoginRequest),
  verify: (token: string)         => request<MeResponse>("POST", "/api/auth/verify", { token } satisfies VerifyRequest),
  logout: ()                      => request<void>("POST", "/api/auth/logout"),
  me:     ()                      => request<MeResponse>("GET",  "/api/me"),
};
```

```ts
// src/api/games.ts
import { request } from "./client";
import type {
  CreateGameRequest, CreateGameResponse, GameStateResponse,
  RollDiceResponse, EndTurnResponse,
} from "../types/api";

export const games = {
  create:   (r: CreateGameRequest)    => request<CreateGameResponse>("POST", "/api/games", r),
  get:      (id: string)              => request<GameStateResponse>("GET",  `/api/games/${id}`),
  rollDice: (id: string)              => request<RollDiceResponse>("POST", `/api/games/${id}/roll-dice`),
  endTurn:  (id: string)              => request<EndTurnResponse>("POST",  `/api/games/${id}/end-turn`),
};
```

```ts
// src/api/stream.ts
import { env } from "../env";

export const stream = {
  openDeckStream: (relativeUrl: string): EventSource => {
    // withCredentials required for the session cookie to ride along cross-origin
    return new EventSource(`${env.VITE_API_BASE_URL}${relativeUrl}`, {
      withCredentials: true,
    });
  },
};
```

```ts
// src/api/index.ts
export { auth } from "./auth";
export { games } from "./games";
export { stream } from "./stream";
```

## 13.6 SSE consumption pattern

Deck generation streams cards as they arrive. The hook wraps EventSource lifecycle.

```ts
// src/hooks/useDeckStream.ts
import { useEffect } from "react";
import { useAppStore } from "../store";

export function useDeckStream(gameId: string | null, streamUrl: string | null) {
  const start = useAppStore((s) => s.startStream);
  const stop  = useAppStore((s) => s.stopStream);

  useEffect(() => {
    if (!gameId || !streamUrl) return;
    start(gameId, streamUrl);
    return () => stop();
  }, [gameId, streamUrl, start, stop]);
}
```

**Reconnection.** EventSource reconnects automatically on transport errors. The browser sends `Last-Event-ID` (which it tracked from the SSE `id:` fields), backend resumes from that position. No app code needed.

**Terminal events.** The `done` and `error` event handlers in `startStream` (§13.4) close the connection via `stopStream()`. No leaks.

**Backend timeout (5 min idle).** If generation exceeds that, EventSource fires a regular transport error and reconnects; backend sees the `Last-Event-ID` and resumes from cached Redis stream entries (§9.11). Invisible to the user unless the network is genuinely gone.

## 13.7 Per-screen specs

**`Landing`** — entry point, no auth required.
- Renders: hero title, "Start new adventure" button (guests), "Sign in" button (unauthed), list of `active_games` with "Continue" buttons (authed).
- Store reads: `user`, `user.active_games`.
- Mutations: `setScreen("login")`, `setScreen("prompt")`, `loadGame(id)`.
- Server: none (reads hydrated data from `useAppStore.hydrate`).

**`Login`** — magic-link request and post-verify landing.
- Two sub-states: input (email field) and sent ("check your email"). Single component handles both via local state.
- If URL contains `?token=...` (from email click), auto-verify on mount.
- Store reads: `user`.
- Mutations: `login(email)`, `verify(token)`.
- Server: `POST /api/auth/login`, `POST /api/auth/verify`.

**`PromptEntry`** — the novel IP of this product lives here.
- Renders: large textarea (prompt), optional dropdown (tone), motifs input (chips, max 5), setting input, player name input, "Begin" button.
- Validation: prompt length ≥4 ≤500; name length 1–40. Client-side checks, server re-validates.
- Store reads: `user.name` if available (prefill player name).
- Mutations: `createGame(theme, playerName)`.
- Server: `POST /api/games` (triggers transition to `Generating`).

**`Generating`** — streaming deck comes to life.
- Renders: chapter titles revealed when they arrive (fade-in), card grid populated as cards stream, companion row at bottom when `companions` event arrives, "Preparing your tale" subtitle that updates to show progress.
- Progress indicator: fraction of expected cards revealed (expected = 24 as a reasonable median; actual varies).
- If 45s pass with no event, show a "taking longer than usual" reassurance.
- On `done`: transition to `Game`. On `error`: toast + back to `Landing`.
- Store reads: `generation.cards`, `generation.titles`, `generation.companions`.
- Mutations: driven by `startStream` from the createGame action.
- Server: SSE `/api/games/{id}/deck-stream`.

**`Game`** — the main play experience.
- Renders: four seats (human + 3 companions), center card display (current turn), dice, chronicle log (narrative history), SP progress bar per player, current-chapter header.
- Two action buttons: **Roll** (when `phase=roll`, `current_player_index=0`), **Commit to Story** (when `phase=card`).
- After commit, the response contains `ai_events[]` — reveal them one at a time on click (each card animates in, narrative reads, SP ticks up).
- Win detected client-side by `game.winner_id != null` after commit → transition to `Victory`.
- Store reads: `game`, `phase`, `lastRoll`.
- Mutations: `rollDice()`, `endTurn()`.
- Server: `POST /api/games/{id}/roll-dice`, `POST /api/games/{id}/end-turn`.

**`Victory`** — end-of-game screen.
- Renders: winner announcement, final SP board, full narrative text of victory chapter, "Return to the realm" button.
- Store reads: `game` (final state), derive `winner = players.find(p => p.id === winner_id)`.
- Mutations: `setScreen("landing")`, clear `game` and `lastRoll`.
- Server: none — all data already in store from the prior `endTurn` response.

## 13.8 Component catalog

Eight components, all in `src/components/`.

```tsx
// Card.tsx — renders one story card
export type CardProps = {
  card: GeneratedCard;
  state?: "idle" | "revealed" | "resolved";
  highlightedOutcome?: OutcomeType;   // when player's dice result is known
  onClick?: () => void;
};
export function Card({ card, state = "idle", highlightedOutcome, onClick }: CardProps) {
  return (/* ... */);
}
```

```tsx
// Die.tsx — animated d6
export type DieProps = {
  value: number | null;           // null = pre-roll, 1-6 after
  rolling: boolean;
  resultType?: DiceResultType;    // coloring: triumph=gold, mixed=neutral, peril=crimson
  onClick?: () => void;
};
export function Die(props: DieProps) { /* ... */ }
```

```tsx
// Seat.tsx — one player tile (human or AI)
export type SeatProps = {
  player: Player;
  isCurrent: boolean;
  lastOutcome?: OutcomeType | null;
  lastSpDelta?: number;
};
export function Seat(props: SeatProps) { /* ... */ }
```

```tsx
// Chronicle.tsx — scrolling narrative log
export type ChronicleProps = {
  events: TurnEvent[];
  autoScrollToLatest?: boolean;
};
export function Chronicle(props: ChronicleProps) { /* ... */ }
```

```tsx
// ProgressBar.tsx — SP toward 50
export type ProgressBarProps = {
  value: number;           // 0..50
  max?: number;            // default 50
  label?: string;
};
export function ProgressBar(props: ProgressBarProps) { /* ... */ }
```

```tsx
// Button.tsx — all buttons
export type ButtonProps = {
  variant: "primary" | "secondary" | "ghost";
  size?: "sm" | "md" | "lg";
  disabled?: boolean;
  loading?: boolean;
  onClick?: () => void;
  children: React.ReactNode;
};
export function Button(props: ButtonProps) { /* ... */ }
```

```tsx
// ErrorBoundary.tsx — class component with getDerivedStateFromError
export class ErrorBoundary extends React.Component<
  { children: React.ReactNode; fallback?: React.ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };
  static getDerivedStateFromError() { return { hasError: true }; }
  componentDidCatch(error, info) { console.error(error, info); /* log to backend in v2 */ }
  render() {
    if (this.state.hasError) return this.props.fallback ?? <DefaultCrash />;
    return this.props.children;
  }
}
```

```tsx
// ToastHost.tsx — top-right transient messages
export function ToastHost() {
  const toasts = useAppStore((s) => s.toasts);
  const dismiss = useAppStore((s) => s.dismissToast);
  return <div className={styles.host} role="status" aria-live="polite">
    {toasts.map((t) => <Toast key={t.id} {...t} onDismiss={() => dismiss(t.id)} />)}
  </div>;
}
```

## 13.9 Design tokens

Single source of truth for visual identity. Everything else imports from here.

```css
/* src/styles/tokens.css */

:root {
  /* --- Colors --- */
  --color-parchment:       #f4ead5;
  --color-parchment-deep:  #e3d5aa;
  --color-ink:             #2a1f14;
  --color-ink-soft:        #5a4836;
  --color-gold:            #c89b3c;
  --color-gold-bright:     #e3b04b;
  --color-crimson:         #8b2635;
  --color-mist:            #7a8b7e;
  --color-shadow:          rgba(42, 31, 20, 0.18);

  /* Outcome-tier accents */
  --color-triumph:  var(--color-gold-bright);
  --color-mixed:    var(--color-mist);
  --color-peril:    var(--color-crimson);

  /* --- Typography --- */
  --font-display: "Cinzel", Georgia, serif;
  --font-body:    "Crimson Text", Georgia, serif;
  --font-ui:      -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;

  --type-xs:   0.75rem;
  --type-sm:   0.875rem;
  --type-md:   1rem;
  --type-lg:   1.25rem;
  --type-xl:   1.75rem;
  --type-xxl:  2.5rem;
  --type-hero: 3.5rem;

  /* --- Spacing --- */
  --space-1:  0.25rem;
  --space-2:  0.5rem;
  --space-3:  0.75rem;
  --space-4:  1rem;
  --space-6:  1.5rem;
  --space-8:  2rem;
  --space-12: 3rem;
  --space-16: 4rem;

  /* --- Radii, shadows, transitions --- */
  --radius-sm: 4px;
  --radius-md: 8px;
  --radius-lg: 12px;

  --shadow-sm: 0 1px 2px var(--color-shadow);
  --shadow-md: 0 4px 12px var(--color-shadow);
  --shadow-lg: 0 8px 24px var(--color-shadow);

  --transition-quick:  120ms ease-out;
  --transition-smooth: 280ms ease-out;
  --transition-slow:   600ms ease-out;

  /* --- Respect reduced motion --- */
  @media (prefers-reduced-motion: reduce) {
    --transition-quick:  0ms;
    --transition-smooth: 0ms;
    --transition-slow:   0ms;
  }
}
```

**Component CSS modules import tokens implicitly** — `tokens.css` is loaded once in `main.tsx`. No preprocessor, no Sass, no PostCSS plugin chain. Browser handles it.

## 13.10 Type parity with backend

`types/api.ts` is the TypeScript mirror of `backend/src/deckgen/schemas/api.py`. Hand-maintained in v1.

```ts
// src/types/api.ts
// Mirrors backend/src/deckgen/schemas/api.py.
// When a backend schema changes, update this file in the same commit.

export type UUID = string;  // backend UUID v7 serialized as string
export type ISO8601 = string;

export type Tone = "epic" | "gritty" | "whimsical" | "horror" | "noir" | "cozy" | "surreal";

export type ThemeInput = {
  prompt: string;
  tone?: Tone;
  motifs: string[];
  setting?: string;
};

export type CardType = "discovery" | "encounter" | "mystery" | "prophecy" | "trial";
export type CardRarity = "common" | "rare" | "legendary";
export type OutcomeType = "triumph" | "mixed" | "peril";

export type StoryOutcome = {
  outcome_type: OutcomeType;
  narrative_text: string;
  story_points: number;
  consequence: string;
};

export type GeneratedCard = {
  id: UUID;
  name: string;
  card_type: CardType;
  rarity: CardRarity;
  icon: string;
  scene_description: string;
  triumph: StoryOutcome;
  mixed: StoryOutcome;
  peril: StoryOutcome;
};

export type PlayerClass =
  | "warrior" | "mage" | "rogue" | "healer"
  | "scholar" | "wanderer" | "soldier" | "mystic" | "outcast" | "artisan";

export type GamePhase = "roll" | "card" | "ai_thinking" | "ended";
export type GameStatus = "generating" | "ready" | "active" | "ended" | "failed";

export type Player = {
  id: UUID;
  name: string;
  player_class: PlayerClass;
  story_points: number;
  is_human: boolean;
  personality: string | null;
  avatar: string;
  last_outcome: OutcomeType | null;
};

export type DiceResultType = "triumph" | "mixed" | "peril";
export type DiceRoll = { value: number; result_type: DiceResultType; label: string };

export type TurnEvent = {
  id: UUID;
  turn_number: number;
  round_number: number;
  chapter: number;
  player_id: UUID;
  player_name: string;
  player_class: PlayerClass;
  is_human: boolean;
  dice_roll: DiceRoll;
  card_drawn: GeneratedCard;
  outcome: StoryOutcome;
  narrative: string;
  ai_dialogue: string | null;
  story_points_gained: number;
  occurred_at: ISO8601;
};

// --- API request/response types ---

export type LoginRequest = { email: string };
export type VerifyRequest = { token: string };

export type GameSummary = {
  id: UUID;
  theme_summary: string;
  status: GameStatus;
  current_player_index: number;
  turn_number: number;
  updated_at: ISO8601;
};

export type MeResponse = {
  user_id: UUID | null;
  email: string | null;
  is_guest: boolean;
  active_games: GameSummary[];
};

export type CreateGameRequest = {
  theme: ThemeInput;
  player_name: string;
  player_class_preference?: string;
};

export type CreateGameResponse = {
  game_id: UUID;
  status: GameStatus;
  stream_url: string;
};

export type GameStateResponse = {
  id: UUID;
  status: GameStatus;
  phase: GamePhase;
  theme_summary: string;
  chapter: number;
  chapter_title: string;
  round_number: number;
  turn_number: number;
  current_player_index: number;
  players: Player[];
  deck_size_remaining: number;
  turn_events: TurnEvent[];
  pending_dice: DiceRoll | null;
  winner_id: UUID | null;
  error_message: string | null;
};

export type RollDiceResponse = { dice_roll: DiceRoll; phase: GamePhase };
export type EndTurnResponse = {
  human_event: TurnEvent;
  ai_events: TurnEvent[];
  new_state: GameStateResponse;
};

export type ErrorResponse = {
  error_code: string;
  message: string;
  request_id: string;
  retry_after: number | null;
};
```

**Discipline** — PR checklist item: "If you touched `backend/src/deckgen/schemas/api.py`, did you update `frontend/src/types/api.ts` in the same commit?"

**v2 path.** Once the schemas stabilize, run `datamodel-code-generator` or `pydantic-to-typescript` in CI to auto-generate `types/api.ts`. For v1, the manual discipline is simpler and keeps the dev cycle fast.

## 13.11 Error display strategy

Error shape from backend: `{ error_code, message, request_id, retry_after }`. Frontend mapping:

| error_code | UX |
|---|---|
| `validation_failed` | Inline under the offending form field (if identifiable from message), else toast |
| `csrf_required` | Toast — shouldn't happen in practice; if it does, suggest reload |
| `rate_limited` | Toast with countdown derived from `retry_after` |
| `budget_exceeded` | Full-screen error on Generating; toast on Game (mid-session) |
| `provider_unhealthy` | Full-screen error on Generating; toast with retry CTA on Game |
| `invalid_token` | Inline on Login: "This link is invalid or has expired. Request a new one." |
| `email_send_failed` | Inline on Login: "Couldn't send the email. Try again." |
| `game_not_found` | Redirect to Landing, toast: "That game no longer exists." |
| `invalid_state` | Silent reload of `/api/games/{id}` to re-sync — usually caused by state drift |
| `internal_error` | Full-screen crash screen, "Something went wrong", with request_id shown for support |

Every toast and full-screen error displays the `request_id`, allowing a user to cite it when reporting a bug.

## 13.12 Loading states

What the user sees at each wait moment:

- **Initial app hydration** (`/api/me` on mount): splash screen with the DeckGen RPG logo, fade-in to Landing in ~200ms minimum.
- **Login submission**: button transitions to loading spinner; "check your email" message appears on success.
- **Generating screen** (deck streaming): dynamic — skeleton card placeholders for 24 cards, each fills in with content as SSE `card` event arrives. Chapter titles revealed once mid-stream. Companions appear as a bottom row on `companions` event. If no events for 45s, a "taking longer than usual — feel free to stretch" message appears. Timeout at ~5 min causes EventSource reconnect; loading state persists visually.
- **Roll dice**: die spins for 800ms (CSS animation), settles on value — visual feedback independent of server response time (the request returns in <100ms typically, so the animation dominates).
- **Commit to Story**: the center card flips to reveal the chosen outcome; "generating narrative..." appears for ~3s; then narrative text streams in letter-by-letter (CSS animation, not real-time from LLM); **then** AI events reveal one at a time on click.

**Principle:** every wait ≥ 300ms gets a visual indicator. Every wait ≥ 3s gets a textual reassurance. No indefinite spinners without context.

## 13.13 Accessibility

Non-negotiable baselines for v1:

**Semantic HTML:**
- `<main>` wraps the primary screen content; `<nav>` around any navigation.
- Buttons are `<button>`, links are `<a>`. No `<div onClick>`.
- Form fields have matching `<label>` elements, not placeholders-as-labels.
- `<h1>` per screen, hierarchy respected.

**Keyboard:**
- Tab order follows visual order (no `tabIndex` above 0 except for managed focus).
- All interactive elements focus-visible with a clear outline (`:focus-visible` styled in tokens).
- Enter / Space activate buttons (default `<button>` behavior).
- On screen transition, focus moves to the new screen's main heading (`useEffect`-driven).

**ARIA where needed:**
- `ToastHost` uses `role="status"` + `aria-live="polite"` — screen readers announce toasts.
- `Game` screen's Chronicle uses `aria-live="polite"` on new-event additions so narrative updates are announced.
- `Die` component has `aria-label` reflecting current value and outcome tier.
- Loading spinners have `aria-busy="true"` on the container they're in.

**Motion:**
- `prefers-reduced-motion: reduce` — all transitions drop to 0ms (already in tokens.css). Card flip animations become instant state changes.

**Color contrast:**
- All tokens tested to meet WCAG AA contrast (4.5:1 for body, 3:1 for large text). `--color-ink` on `--color-parchment` ≈ 9.2:1.

## 13.14 Testing strategy

Three tiers. Co-located with source (`Component.test.tsx` next to `Component.tsx`), except integration tests in `src/__tests__/`.

**Unit tests (Vitest, no React):**
- Store slice reducers with mock store
- Utility functions (`api/client.ts` error parsing, date formatting)
- Type guard / narrowing helpers

**Component tests (Vitest + React Testing Library):**
- Each component rendered in isolation with representative props
- Interactions tested via `fireEvent` / `userEvent` — button clicks, form inputs
- Accessibility assertions: `expect(screen.getByRole("button", { name: "Roll" }))`

**Screen-level integration tests (RTL + MSW):**
- Full screen rendered with store hydrated
- MSW mocks all `api/*` calls with canned responses
- Assertions on user flow: "Type email → click Send → see 'check your email' message"
- One test per screen for the happy path; 1–2 for error paths

**Manual E2E checklist** (not automated — live in `frontend/docs/manual-qa.md`):
- [ ] Fresh visitor → play a full default-theme game to victory
- [ ] Create account → receive email → click link → verify → play
- [ ] Prompt with a custom theme → deck streams in → complete a game
- [ ] Refresh mid-game → resume from saved state
- [ ] Log out → log back in → active game still visible
- [ ] Rate-limit: spam new-game button → see 429 toast
- [ ] Network failure during generation → EventSource reconnects

**Playwright** is deferred to post-v1 (noted in §16). For a solo dev, the manual checklist is higher-leverage than a flaky E2E suite.


