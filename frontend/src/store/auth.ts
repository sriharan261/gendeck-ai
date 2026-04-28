// src/store/auth.ts

import { auth as authApi } from "../api/auth";
import type { MeResponse } from "../types/api";
import type { Screen } from "./index";

export type AuthSlice = {
  user: MeResponse | null;
  setUser: (u: MeResponse | null) => void;
  login: (email: string) => Promise<void>;
  verify: (token: string) => Promise<void>;
  logout: () => Promise<void>;
};

type SetFn = (partial: Partial<{ user: MeResponse | null; screen: Screen; game: null; generation: null; lastRoll: null }>) => void;
type GetFn = () => { loadGame: (id: string) => Promise<void> };

export function createAuthSlice(set: SetFn, get: GetFn) {
  return {
    user: null as MeResponse | null,

    setUser: (u: MeResponse | null) => set({ user: u }),

    login: async (email: string) => {
      await authApi.login(email);
      // UX: show "check your email" inline on Login screen; no screen change
    },

    verify: async (token: string) => {
      const me = await authApi.verify(token);
      set({ user: me });
      // Post-verify routing: resume active game or go to prompt entry
      if (me.active_games.length > 0 && me.active_games[0] != null) {
        await get().loadGame(me.active_games[0].id);
      } else {
        set({ screen: "prompt" });
      }
    },

    logout: async () => {
      await authApi.logout();
      set({ user: null, game: null, generation: null, lastRoll: null, screen: "landing" });
    },
  };
}
