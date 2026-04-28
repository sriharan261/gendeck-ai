// src/store/index.ts

import { create } from "zustand";
import { createAuthSlice, type AuthSlice } from "./auth";
import { createGameSlice, type GameSlice } from "./game";
import { createGenerationSlice, type GenerationSlice } from "./generation";
import { auth as authApi } from "../api/auth";

export type Screen =
  | "landing"
  | "login"
  | "prompt"
  | "generating"
  | "game"
  | "victory";

export type Toast = {
  id: string;
  level: "info" | "error" | "success";
  message: string;
};

export type AppStore = AuthSlice &
  GameSlice &
  GenerationSlice & {
    screen: Screen;
    setScreen: (s: Screen) => void;
    toasts: Toast[];
    pushToast: (t: Toast) => void;
    dismissToast: (id: string) => void;
    hydrate: () => Promise<void>;
  };

export const useAppStore = create<AppStore>((set, get) => ({
  screen: "landing",
  setScreen: (s) => set({ screen: s }),

  toasts: [],
  pushToast: (t) => set((st) => ({ toasts: [...st.toasts, t] })),
  dismissToast: (id) =>
    set((st) => ({ toasts: st.toasts.filter((t) => t.id !== id) })),

  hydrate: async () => {
    try {
      const me = await authApi.me();
      get().setUser(me);
    } catch {
      // Not logged in or network error — stay on landing as guest
    }
  },

  ...createAuthSlice(
    set as Parameters<typeof createAuthSlice>[0],
    get as Parameters<typeof createAuthSlice>[1],
  ),
  ...createGameSlice(
    set as Parameters<typeof createGameSlice>[0],
    get as Parameters<typeof createGameSlice>[1],
  ),
  ...createGenerationSlice(
    set as Parameters<typeof createGenerationSlice>[0],
    get as Parameters<typeof createGenerationSlice>[1],
  ),
}));
