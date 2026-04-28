// src/types/api.ts
// Mirrors backend/src/deckgen/schemas/api.py.
// When a backend schema changes, update this file in the same commit.

export type UUID = string; // backend UUID v7 serialized as string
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
  | "warrior"
  | "mage"
  | "rogue"
  | "healer"
  | "scholar"
  | "wanderer"
  | "soldier"
  | "mystic"
  | "outcast"
  | "artisan";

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

// Companion type (from SSE companions event)
export type GeneratedCompanion = {
  id: UUID;
  name: string;
  epithet: string;
  player_class: PlayerClass;
  avatar: string;
  personality: string;
};
