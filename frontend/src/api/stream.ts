// src/api/stream.ts
// EventSource wrapper — withCredentials required for the session cookie cross-origin.

import { env } from "../env";

export const stream = {
  openDeckStream: (relativeUrl: string): EventSource => {
    return new EventSource(`${env.VITE_API_BASE_URL}${relativeUrl}`, {
      withCredentials: true,
    });
  },
};
