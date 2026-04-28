import { useAppStore } from "../store";

export function ToastHost() {
  const toasts = useAppStore((s) => s.toasts);
  const dismiss = useAppStore((s) => s.dismissToast);
  return (
    <div role="status" aria-live="polite" style={{ position: "fixed", top: "1rem", right: "1rem", zIndex: 9999, display: "flex", flexDirection: "column", gap: "0.5rem" }}>
      {toasts.map((t) => (
        <div key={t.id} style={{ background: t.level === "error" ? "var(--color-crimson)" : "var(--color-ink)", color: "#fff", padding: "0.75rem 1rem", borderRadius: "var(--radius-md)", maxWidth: "24rem" }}>
          <span>{t.message}</span>
          <button onClick={() => dismiss(t.id)} aria-label="Dismiss" style={{ marginLeft: "0.5rem", background: "none", border: "none", color: "#fff", cursor: "pointer" }}>×</button>
        </div>
      ))}
    </div>
  );
}
