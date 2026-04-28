import type { GeneratedCard, OutcomeType } from "../types/api";

export type CardProps = {
  card: GeneratedCard;
  state?: "idle" | "revealed" | "resolved";
  highlightedOutcome?: OutcomeType;
  onClick?: () => void;
};

export function Card({ card, state = "idle", highlightedOutcome, onClick }: CardProps) {
  return (
    <div onClick={onClick} data-state={state} data-highlight={highlightedOutcome} style={{ border: "1px solid var(--color-gold)", borderRadius: "var(--radius-md)", padding: "1rem", cursor: onClick ? "pointer" : "default" }}>
      <div>{card.icon} <strong>{card.name}</strong></div>
      <div style={{ fontSize: "var(--type-sm)" }}>{card.card_type} · {card.rarity}</div>
      {state !== "idle" && <p style={{ marginTop: "0.5rem" }}>{card.scene_description}</p>}
    </div>
  );
}
