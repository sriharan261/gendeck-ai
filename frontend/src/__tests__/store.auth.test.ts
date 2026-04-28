// store.auth.test.ts — unit tests for the auth store slice (§15.4)

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "@testing-library/react";

// Mock the api/auth module before importing the store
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

import { useAppStore } from "../store";
import { auth as authApi } from "../api/auth";
import { games as gamesApi } from "../api/games";
import type { MeResponse } from "../types/api";

const mockMe: MeResponse = {
  user_id: "00000000-0000-7000-a000-000000000001",
  email: "user@example.com",
  is_guest: false,
  active_games: [],
};

describe("AuthSlice", () => {
  beforeEach(() => {
    // Reset store to initial state between tests
    useAppStore.setState({
      user: null,
      screen: "landing",
      game: null,
      lastRoll: null,
    });
    vi.clearAllMocks();
  });

  describe("login", () => {
    it("calls authApi.login with the given email", async () => {
      vi.mocked(authApi.login).mockResolvedValueOnce(undefined);
      await act(async () => {
        await useAppStore.getState().login("user@example.com");
      });
      expect(authApi.login).toHaveBeenCalledWith("user@example.com");
    });

    it("does not change screen after login (user checks email)", async () => {
      vi.mocked(authApi.login).mockResolvedValueOnce(undefined);
      await act(async () => {
        await useAppStore.getState().login("user@example.com");
      });
      expect(useAppStore.getState().screen).toBe("landing");
    });
  });

  describe("verify", () => {
    it("sets user state on successful verify", async () => {
      vi.mocked(authApi.verify).mockResolvedValueOnce(mockMe);
      await act(async () => {
        await useAppStore.getState().verify("abc123");
      });
      expect(useAppStore.getState().user).toEqual(mockMe);
    });

    it("navigates to prompt screen when no active games", async () => {
      vi.mocked(authApi.verify).mockResolvedValueOnce(mockMe);
      await act(async () => {
        await useAppStore.getState().verify("abc123");
      });
      expect(useAppStore.getState().screen).toBe("prompt");
    });

    it("loads game and navigates to game screen when active game exists", async () => {
      const meWithGame: MeResponse = {
        ...mockMe,
        active_games: [{
          id: "game-id-1",
          theme_summary: "Test adventure",
          status: "active",
          current_player_index: 0,
          turn_number: 2,
          updated_at: "2024-01-01T00:00:00Z",
        }],
      };
      const mockGameState = {
        id: "game-id-1", players: [], phase: "roll", chapter: 1,
        chapter_title: "Ch 1", round_number: 1, turn_number: 0,
        current_player_index: 0, status: "active", pending_dice: null,
        turn_events: [], winner_id: null,
      };
      vi.mocked(authApi.verify).mockResolvedValueOnce(meWithGame);
      vi.mocked(gamesApi.get).mockResolvedValueOnce(mockGameState as any);

      await act(async () => {
        await useAppStore.getState().verify("abc123");
      });

      expect(gamesApi.get).toHaveBeenCalledWith("game-id-1");
      expect(useAppStore.getState().screen).toBe("game");
    });
  });

  describe("logout", () => {
    it("clears user state", async () => {
      useAppStore.setState({ user: mockMe });
      vi.mocked(authApi.logout).mockResolvedValueOnce(undefined);

      await act(async () => {
        await useAppStore.getState().logout();
      });

      expect(useAppStore.getState().user).toBeNull();
    });

    it("navigates back to landing screen", async () => {
      useAppStore.setState({ screen: "game" });
      vi.mocked(authApi.logout).mockResolvedValueOnce(undefined);

      await act(async () => {
        await useAppStore.getState().logout();
      });

      expect(useAppStore.getState().screen).toBe("landing");
    });
  });
});
