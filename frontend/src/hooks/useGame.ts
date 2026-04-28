// src/hooks/useGame.ts

import { useAppStore } from "../store";
import type { DiceRoll, GameStateResponse, ThemeInput } from "../types/api";
import type { GamePhaseLocal } from "../store/game";

export type UseGameReturn = {
  game: GameStateResponse | null;
  phase: GamePhaseLocal;
  lastRoll: DiceRoll | null;
  createGame: (theme: ThemeInput, playerName: string) => Promise<void>;
  loadGame: (id: string) => Promise<void>;
  rollDice: () => Promise<void>;
  endTurn: () => Promise<void>;
};

export function useGame(): UseGameReturn {
  const game = useAppStore((s) => s.game);
  const phase = useAppStore((s) => s.phase);
  const lastRoll = useAppStore((s) => s.lastRoll);
  const createGame = useAppStore((s) => s.createGame);
  const loadGame = useAppStore((s) => s.loadGame);
  const rollDice = useAppStore((s) => s.rollDice);
  const endTurn = useAppStore((s) => s.endTurn);

  return { game, phase, lastRoll, createGame, loadGame, rollDice, endTurn };
}
