// src/hooks/useAuth.ts

import { useAppStore } from "../store";
import type { MeResponse } from "../types/api";

export type UseAuthReturn = {
  user: MeResponse | null;
  isGuest: boolean;
  isAuthenticated: boolean;
  login: (email: string) => Promise<void>;
  verify: (token: string) => Promise<void>;
  logout: () => Promise<void>;
};

export function useAuth(): UseAuthReturn {
  const user = useAppStore((s) => s.user);
  const login = useAppStore((s) => s.login);
  const verify = useAppStore((s) => s.verify);
  const logout = useAppStore((s) => s.logout);

  return {
    user,
    isGuest: user === null || user.is_guest,
    isAuthenticated: user !== null && !user.is_guest,
    login,
    verify,
    logout,
  };
}
