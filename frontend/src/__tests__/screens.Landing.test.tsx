// screens.Landing.test.tsx — RTL test for the Landing screen (§15.4)

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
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

import { useAppStore } from "../store";
import { Landing } from "../screens/Landing";
import type { MeResponse } from "../types/api";

function renderLanding() {
  return render(<Landing />);
}

const guestUser: MeResponse = {
  user_id: "guest-id",
  email: null,
  is_guest: true,
  active_games: [],
};

const authedUser: MeResponse = {
  user_id: "user-id-1",
  email: "player@example.com",
  is_guest: false,
  active_games: [],
};

describe("Landing screen", () => {
  beforeEach(() => {
    useAppStore.setState({ user: null, screen: "landing" });
    vi.clearAllMocks();
  });

  it("renders the DeckGen RPG title", () => {
    renderLanding();
    expect(screen.getByRole("heading", { name: /deckgen rpg/i })).toBeInTheDocument();
  });

  it("shows 'Start new adventure' button", () => {
    renderLanding();
    expect(screen.getByRole("button", { name: /start new adventure/i })).toBeInTheDocument();
  });

  it("shows 'Sign in' button for guest users", () => {
    useAppStore.setState({ user: guestUser });
    renderLanding();
    expect(screen.getByRole("button", { name: /sign in/i })).toBeInTheDocument();
  });

  it("hides 'Sign in' button for authenticated users", () => {
    useAppStore.setState({ user: authedUser });
    renderLanding();
    expect(screen.queryByRole("button", { name: /sign in/i })).not.toBeInTheDocument();
  });

  it("clicking 'Start new adventure' navigates to prompt screen", () => {
    renderLanding();
    fireEvent.click(screen.getByRole("button", { name: /start new adventure/i }));
    expect(useAppStore.getState().screen).toBe("prompt");
  });

  it("shows active games list when user has active games", () => {
    const userWithGame: MeResponse = {
      ...authedUser,
      active_games: [{
        id: "game-id-1",
        theme_summary: "A dark and stormy night",
        status: "active",
        current_player_index: 0,
        turn_number: 5,
        updated_at: "2024-01-01T00:00:00Z",
      }],
    };
    useAppStore.setState({ user: userWithGame });
    renderLanding();
    expect(screen.getByText(/a dark and stormy night/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /continue/i })).toBeInTheDocument();
  });

  it("does not show adventures section with no games", () => {
    useAppStore.setState({ user: authedUser });
    renderLanding();
    expect(screen.queryByRole("heading", { name: /your adventures/i })).not.toBeInTheDocument();
  });
});
