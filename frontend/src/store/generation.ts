// src/store/generation.ts

import { stream as streamApi } from "../api/stream";
import type { GeneratedCard, GeneratedCompanion } from "../types/api";
import type { Screen } from "./index";

export type GenerationState = {
  cards: GeneratedCard[];
  titles: string[] | null;
  companions: GeneratedCompanion[] | null;
  progress: number; // 0..1 fractional
};

export type GenerationSlice = {
  generation: GenerationState | null;
  startStream: (gameId: string, streamUrl: string) => void;
  stopStream: () => void;
};

type SetFn = (partial: Partial<{ generation: GenerationState | null; screen: Screen }>) => void;
type GetFn = () => {
  generation: GenerationState | null;
  loadGame: (id: string) => Promise<void>;
  stopStream: () => void;
  pushToast: (t: { id: string; level: "info" | "error" | "success"; message: string }) => void;
};

const EXPECTED_CARDS = 24; // median deck size for progress fraction

function uid(): string {
  return Math.random().toString(36).slice(2, 10);
}

export function createGenerationSlice(set: SetFn, get: GetFn) {
  let sse: EventSource | null = null;

  return {
    generation: null as GenerationState | null,

    startStream: (gameId: string, streamUrl: string) => {
      get().stopStream();
      sse = streamApi.openDeckStream(streamUrl);

      sse.addEventListener("card", (e) => {
        const card = JSON.parse((e as MessageEvent<string>).data) as GeneratedCard;
        const current = get().generation;
        if (!current) return;
        const cards = [...current.cards, card];
        set({
          generation: {
            ...current,
            cards,
            progress: Math.min(cards.length / EXPECTED_CARDS, 0.95),
          },
        });
      });

      sse.addEventListener("titles", (e) => {
        const data = JSON.parse((e as MessageEvent<string>).data) as { chapter_titles: string[] };
        const current = get().generation;
        if (!current) return;
        set({ generation: { ...current, titles: data.chapter_titles } });
      });

      sse.addEventListener("companions", (e) => {
        const data = JSON.parse((e as MessageEvent<string>).data) as { companions: GeneratedCompanion[] };
        const current = get().generation;
        if (!current) return;
        set({ generation: { ...current, companions: data.companions } });
      });

      sse.addEventListener("done", (e) => {
        const data = JSON.parse((e as MessageEvent<string>).data) as { game_id: string };
        void get().loadGame(data.game_id); // transitions to "game" screen
        get().stopStream();
      });

      sse.addEventListener("error", (e) => {
        // Named "error" SSE event from server (not a transport error)
        if (e instanceof MessageEvent) {
          const data = JSON.parse(e.data as string) as { message: string };
          get().pushToast({ id: uid(), level: "error", message: data.message });
        } else {
          get().pushToast({ id: uid(), level: "error", message: "Generation failed. Please try again." });
        }
        set({ screen: "landing" });
        get().stopStream();
      });

      // Expose game_id for reconnect / debugging — stored on sse object
      (sse as EventSource & { _gameId?: string })._gameId = gameId;
    },

    stopStream: () => {
      sse?.close();
      sse = null;
    },
  };
}
