// src/api/client.ts — the only file that calls fetch (§13.1, §13.5)

import { env } from "../env";

const BASE = env.VITE_API_BASE_URL;

export class ApiError extends Error {
  constructor(
    public status: number,
    public errorCode: string,
    message: string,
    public requestId: string,
    public retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type Method = "GET" | "POST" | "DELETE";

export async function request<T>(
  method: Method,
  path: string,
  body?: unknown,
): Promise<T> {
  const rid = crypto.randomUUID().replace(/-/g, "").slice(0, 16);
  const res = await fetch(`${BASE}${path}`, {
    method,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      "X-Deckgen-Client": "1",
      "X-Request-Id": `req_${rid}`,
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });

  if (res.status === 204) return undefined as T;

  const json = await res.json().catch(() => ({})) as Record<string, unknown>;
  if (!res.ok) {
    throw new ApiError(
      res.status,
      typeof json["error_code"] === "string" ? json["error_code"] : "unknown",
      typeof json["message"] === "string" ? json["message"] : res.statusText,
      typeof json["request_id"] === "string" ? json["request_id"] : "",
      typeof json["retry_after"] === "number" ? json["retry_after"] : null,
    );
  }
  return json as T;
}