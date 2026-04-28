import type { Player, OutcomeType } from "../types/api";

export type SeatProps = {
  player: Player;
  isCurrent: boolean;
  lastOutcome?: OutcomeType | null;
  lastSpDelta?: number;
};

export function Seat({ player, isCurrent, lastOutcome, lastSpDelta }: SeatProps) {
  return (
    <div data-current={isCurrent} data-outcome={lastOutcome ?? undefined} style={{ padding: "0.75rem", border: isCurrent ? "2px solid var(--color-gold)" : "1px solid var(--color-ink-soft)", borderRadius: "var(--radius-md)" }}>
      <div style={{ fontSize: "1.5rem" }}>{player.avatar}</div>
      <div><strong>{player.name}</strong></div>
      <div style={{ fontSize: "var(--type-sm)" }}>{player.player_class}</div>
      <div>{player.story_points} SP{lastSpDelta != null && lastSpDelta > 0 ? ` (+${lastSpDelta})` : ""}</div>
    </div>
  );
}
