import type { TurnEvent } from "../types/api";

export type ChronicleProps = {
  events: TurnEvent[];
  autoScrollToLatest?: boolean;
};

export function Chronicle({ events }: ChronicleProps) {
  return (
    <section aria-label="Chronicle" aria-live="polite">
      {events.map((e) => (
        <div key={e.id} style={{ marginBottom: "1rem", padding: "0.5rem", background: "var(--color-parchment-deep)", borderRadius: "var(--radius-sm)" }}>
          <strong>{e.player_name}</strong>: {e.narrative}
          {e.ai_dialogue && <p style={{ fontStyle: "italic" }}>{e.ai_dialogue}</p>}
        </div>
      ))}
    </section>
  );
}
