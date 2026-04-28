export type ProgressBarProps = {
  value: number;
  max?: number;
  label?: string;
};

export function ProgressBar({ value, max = 50, label }: ProgressBarProps) {
  const pct = Math.min(100, Math.round((value / max) * 100));
  return (
    <div>
      {label && <div style={{ fontSize: "var(--type-sm)", marginBottom: "0.25rem" }}>{label}: {value}/{max}</div>}
      <div role="progressbar" aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}
        style={{ height: "0.5rem", background: "var(--color-parchment-deep)", borderRadius: "var(--radius-sm)", overflow: "hidden" }}>
        <div style={{ width: `${pct}%`, height: "100%", background: "var(--color-gold)", transition: "width var(--transition-smooth)" }} />
      </div>
    </div>
  );
}
