// src/hooks/useDeckStream.ts
// Wraps the EventSource lifecycle. Reconnection is handled natively by
// EventSource (Last-Event-ID sent automatically). Terminal events close the
// connection via stopStream().

import { useEffect } from "react";
import { useAppStore } from "../store";

export function useDeckStream(
  gameId: string | null,
  streamUrl: string | null,
): void {
  const start = useAppStore((s) => s.startStream);
  const stop = useAppStore((s) => s.stopStream);

  useEffect(() => {
    if (!gameId || !streamUrl) return;
    start(gameId, streamUrl);
    return () => stop();
  }, [gameId, streamUrl, start, stop]);
}
