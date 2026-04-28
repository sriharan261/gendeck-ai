// src/store/game.ts

import { games as gamesApi } from "../api/games";
import type { DiceRoll, GameStateResponse, ThemeInput } from "../types/api";
import type { GenerationState } from "./generation";
import type { Screen } from "./index";

export type GamePhaseLocal = "idle" | "rolling" | "committing";

export type GameSlice = {
  game: GameStateResponse | null;
  phase: GamePhaseLocal;
  lastRoll: DiceRoll | null;
  createGame: (theme: ThemeInput, playerName: string) => Promise<void>;
  loadGame: (id: string) => Promise<void>;
  rollDice: () => Promise<void>;
  endTurn: () => Promise<void>;
};

type SetFn = (partial: Partial<{
  game: GameStateResponse | null;
  phase: GamePhaseLocal;
  lastRoll: DiceRoll | null;
  screen: Screen;
  generation: GenerationState | null;
}>) => void;

type GetFn = () => {
  game: GameStateResponse | null;
  startStream: (gameId: string, streamUrl: string) => void;
  pushToast: (t: { id: string; level: "info" | "error" | "success"; message: string }) => void;
};

export function createGameSlice(set: SetFn, get: GetFn) {
  return {
    game: null as GameStateResponse | null,
    phase: "idle" as GamePhaseLocal,
    lastRoll: null as DiceRoll | null,

    createGame: async (theme: ThemeInput, playerName: string) => {
      set({
        screen: "generating",
        generation: { cards: [], titles: null, companions: null, progress: 0 },
      });
      const resp = await gamesApi.create({ theme, player_name: playerName });
      get().startStream(resp.game_id, resp.stream_url);
    },

    loadGame: async (id: string) => {
      const state = await gamesApi.get(id);
      set({ game: state, screen: "game" });
    },

    rollDice: async () => {
      const current = get().game;
      if (!current) return;
      set({ phase: "rolling" });
      try {
        const resp = await gamesApi.rollDice(current.id);
        set({
          lastRoll: resp.dice_roll,
          game: { ...current, phase: resp.phase, pending_dice: resp.dice_roll },
        });
      } finally {
        set({ phase: "idle" });
      }
    },

    endTurn: async () => {
      const current = get().game;
      if (!current) return;
      set({ phase: "committing" });
      try {
        const resp = await gamesApi.endTurn(current.id);
        set({ game: resp.new_state, lastRoll: null, phase: "idle" });
        if (resp.new_state.winner_id !== null) {
          set({ screen: "victory" });
        }
      } catch (e) {
        set({ phase: "idle" });
        throw e;
      }
    },
  };
}
