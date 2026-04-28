import type { DiceResultType } from "../types/api";

export type DieProps = {
  value: number | null;
  rolling: boolean;
  resultType?: DiceResultType | undefined;
  onClick?: (() => void) | undefined;
};

export function Die({ value, rolling, resultType, onClick }: DieProps) {
  const label = value === null ? "?" : String(value);
  return (
    <button
      onClick={onClick}
      aria-label={`Die: ${label}${resultType ? `, ${resultType}` : ""}`}
      aria-busy={rolling}
      style={{ width: "4rem", height: "4rem", fontSize: "2rem", borderRadius: "var(--radius-md)", background: resultType === "triumph" ? "var(--color-gold)" : resultType === "peril" ? "var(--color-crimson)" : "var(--color-parchment-deep)", border: "2px solid var(--color-ink-soft)", cursor: onClick ? "pointer" : "default" }}>
      {rolling ? "?" : label}
    </button>
  );
}
