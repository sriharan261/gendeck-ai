// store.game.test.ts — unit tests for the game store slice (§15.4)

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "@testing-library/react";

vi.mock("../api/auth", () => ({
  auth: {
    login: vi.fn(),
    verify: vi.fn(),
    logout: vi.fn(),
    me: vi.fn(),
  },
}));

vi.mock("../api/games", () => ({
  games: {
    create: vi.fn(),
    get: vi.fn(),
    rollDice: vi.fn(),
    endTurn: vi.fn(),
  },
}));

// Mock SSE / stream so startStream is a no-op
vi.mock("../store/generation", async () => {
  const actual = await vi.importActual<typeof import("../store/generation")>("../store/generation");
  return {
    ...actual,
    createGenerationSlice: (set: any) => ({
      generation: null,
      setGeneration: (g: any) => set({ generation: g }),
      startStream: vi.fn(),
      stopStream: vi.fn(),
    }),
  };
});

import { useAppStore } from "../store";
import { games as gamesApi } from "../api/games";
import type { CreateGameResponse, DiceRoll, GameStateResponse, RollDiceResponse } from "../types/api";

function makeGameState(overrides: Partial<GameStateResponse> = {}): GameStateResponse {
  return {
    id: "game-id-1",
    players: [],
    phase: "roll",
    chapter: 1,
    chapter_title: "The Gathering Storm",
    round_number: 1,
    turn_number: 0,
    current_player_index: 0,
    status: "active",
    pending_dice: null,
    turn_events: [],
    winner_id: null,
    ...overrides,
  } as unknown as GameStateResponse;
}

describe("GameSlice", () => {
  beforeEach(() => {
    useAppStore.setState({
      user: null,
      screen: "landing",
      game: null,
      lastRoll: null,
      phase: "idle",
    });
    vi.clearAllMocks();
  });

  describe("createGame", () => {
    it("transitions to generating screen", async () => {
      vi.mocked(gamesApi.create).mockResolvedValueOnce({
        game_id: "game-id-1",
        status: "generating",
        stream_url: "/api/games/game-id-1/deck-stream",
      } as CreateGameResponse);

      await act(async () => {
        await useAppStore.getState().createGame({ prompt: "A dark forest", motifs: [] }, "Hero");
      });

      expect(useAppStore.getState().screen).toBe("generating");
    });
  });

  describe("rollDice", () => {
    it("stores pending dice after roll", async () => {
      const gameState = makeGameState();
      useAppStore.setState({ game: gameState, screen: "game" });

      const rollResult: DiceRoll = { value: 5, result_type: "triumph", label: "Success" };
      vi.mocked(gamesApi.rollDice).mockResolvedValueOnce({
        dice_roll: rollResult,
        phase: "card",
      } as RollDiceResponse);

      await act(async () => {
        await useAppStore.getState().rollDice();
      });

      expect(useAppStore.getState().lastRoll).toEqual(rollResult);
    });

    it("resets phase to idle after roll completes", async () => {
      const gameState = makeGameState();
      useAppStore.setState({ game: gameState });

      const rollResult: DiceRoll = { value: 3, result_type: "mixed", label: "Uncertain" };
      vi.mocked(gamesApi.rollDice).mockResolvedValueOnce({ dice_roll: rollResult, phase: "card" } as RollDiceResponse);

      await act(async () => {
        await useAppStore.getState().rollDice();
      });

      expect(useAppStore.getState().phase).toBe("idle");
    });
  });

  describe("endTurn", () => {
    it("transitions to victory screen when winner_id is set", async () => {
      const gameState = makeGameState({ phase: "card" });
      useAppStore.setState({ game: gameState });

      const newState = makeGameState({ winner_id: "player-1" });
      vi.mocked(gamesApi.endTurn).mockResolvedValueOnce({
        human_event: {} as any,
        ai_events: [],
        new_state: newState,
      });

      await act(async () => {
        await useAppStore.getState().endTurn();
      });

      expect(useAppStore.getState().screen).toBe("victory");
    });

    it("updates game state after end turn", async () => {
      const gameState = makeGameState({ phase: "card", round_number: 1 });
      useAppStore.setState({ game: gameState });

      const newState = makeGameState({ round_number: 2 });
      vi.mocked(gamesApi.endTurn).mockResolvedValueOnce({
        human_event: {} as any,
        ai_events: [],
        new_state: newState,
      });

      await act(async () => {
        await useAppStore.getState().endTurn();
      });

      expect(useAppStore.getState().game?.round_number).toBe(2);
      expect(useAppStore.getState().lastRoll).toBeNull();
    });
  });
});
