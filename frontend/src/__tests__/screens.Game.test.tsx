// screens.Game.test.tsx — RTL test for the Game screen (§15.4)

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";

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
import { Game } from "../screens/Game";
import type { DiceRoll, GameStateResponse, Player } from "../types/api";
import { games as gamesApi } from "../api/games";
import { act } from "@testing-library/react";

// Minimal player factory
function makePlayer(overrides: Partial<Player> = {}): Player {
  return {
    id: "player-id-1",
    name: "Hero",
    player_class: "warrior",
    story_points: 10,
    is_human: true,
    personality: null,
    avatar: "🧙",
    last_outcome: null,
    ...overrides,
  };
}

// Minimal game state factory
function makeGameState(overrides: Partial<GameStateResponse> = {}): GameStateResponse {
  return {
    id: "game-id-1",
    players: [makePlayer()],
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

describe("Game screen", () => {
  beforeEach(() => {
    useAppStore.setState({
      user: null,
      screen: "game",
      game: null,
      lastRoll: null,
      phase: "idle",
    });
    vi.clearAllMocks();
  });

  it("shows loading state when no game is loaded", () => {
    render(<Game />);
    expect(screen.getByText(/loading game/i)).toBeInTheDocument();
  });

  it("renders chapter title when game is loaded", () => {
    useAppStore.setState({ game: makeGameState() });
    render(<Game />);
    expect(screen.getByRole("heading", { name: /the gathering storm/i })).toBeInTheDocument();
  });

  it("shows chapter and round info", () => {
    useAppStore.setState({ game: makeGameState({ chapter: 2, round_number: 5 }) });
    render(<Game />);
    expect(screen.getByText(/chapter 2/i)).toBeInTheDocument();
    expect(screen.getByText(/round 5/i)).toBeInTheDocument();
  });

  it("shows Roll button when phase is roll and it's the human's turn", () => {
    useAppStore.setState({ game: makeGameState({ phase: "roll" }) });
    render(<Game />);
    expect(screen.getByRole("button", { name: /roll/i })).toBeInTheDocument();
  });

  it("hides Roll button when phase is not roll", () => {
    useAppStore.setState({ game: makeGameState({ phase: "card" }) });
    render(<Game />);
    expect(screen.queryByRole("button", { name: /^roll$/i })).not.toBeInTheDocument();
  });

  it("shows Commit button when phase is card and it's the human's turn", () => {
    useAppStore.setState({ game: makeGameState({ phase: "card" }) });
    render(<Game />);
    expect(screen.getByRole("button", { name: /commit to story/i })).toBeInTheDocument();
  });

  it("calls rollDice when Roll button is clicked", async () => {
    const gameState = makeGameState({ phase: "roll" });
    useAppStore.setState({ game: gameState });

    const roll: DiceRoll = { value: 6, result_type: "triumph", label: "Triumph!" };
    vi.mocked(gamesApi.rollDice).mockResolvedValueOnce({ dice_roll: roll, phase: "card" } as any);

    render(<Game />);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /roll/i }));
    });

    expect(gamesApi.rollDice).toHaveBeenCalled();
  });

  it("displays die value when pending dice is present", () => {
    const roll: DiceRoll = { value: 4, result_type: "mixed", label: "Mixed Fate" };
    useAppStore.setState({
      game: makeGameState({ phase: "card", pending_dice: roll as any }),
    });
    render(<Game />);
    expect(screen.getByRole("button", { name: /die: 4/i })).toBeInTheDocument();
  });

  it("renders player list", () => {
    const players = [
      makePlayer({ id: "p1", name: "Hero" }),
      makePlayer({ id: "p2", name: "Grimshaw", is_human: false }),
    ];
    useAppStore.setState({ game: makeGameState({ players }) });
    render(<Game />);
    expect(screen.getByText("Hero")).toBeInTheDocument();
    expect(screen.getByText("Grimshaw")).toBeInTheDocument();
  });
});
