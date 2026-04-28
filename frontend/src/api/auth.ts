// src/api/auth.ts

import { request } from "./client";
import type { MeResponse } from "../types/api";

export const auth = {
  login:  (email: string)  => request<void>("POST", "/api/auth/login",  { email }),
  verify: (token: string)  => request<MeResponse>("POST", "/api/auth/verify", { token }),
  logout: ()               => request<void>("POST", "/api/auth/logout"),
  me:     ()               => request<MeResponse>("GET",  "/api/me"),
};
