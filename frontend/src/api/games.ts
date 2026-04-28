// src/api/games.ts

import { request } from "./client";
import type {
  CreateGameRequest,
  CreateGameResponse,
  EndTurnResponse,
  GameStateResponse,
  RollDiceResponse,
} from "../types/api";

export const games = {
  create:   (r: CreateGameRequest) => request<CreateGameResponse>("POST", "/api/games", r),
  get:      (id: string)           => request<GameStateResponse>("GET",  `/api/games/${id}`),
  rollDice: (id: string)           => request<RollDiceResponse>("POST",  `/api/games/${id}/roll-dice`),
  endTurn:  (id: string)           => request<EndTurnResponse>("POST",   `/api/games/${id}/end-turn`),
};
