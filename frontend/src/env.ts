/// <reference types="vite/client" />

/**
 * Typed access to Vite build-time env vars.
 * VITE_API_BASE_URL is baked into the bundle at build time via --build-arg.
 */
export const env = {
  VITE_API_BASE_URL: (import.meta.env["VITE_API_BASE_URL"] as string | undefined) ?? "",
  VITE_SENTRY_DSN: (import.meta.env["VITE_SENTRY_DSN"] as string | undefined) ?? "",
  VITE_SENTRY_ENVIRONMENT: (import.meta.env["VITE_SENTRY_ENVIRONMENT"] as string | undefined) ?? "development",
} as const;
