import type { ReactNode } from "react";

export type ButtonProps = {
  variant: "primary" | "secondary" | "ghost";
  size?: "sm" | "md" | "lg";
  disabled?: boolean;
  loading?: boolean;
  onClick?: () => void;
  children: ReactNode;
  type?: "button" | "submit" | "reset";
};

export function Button({ variant, size = "md", disabled, loading, onClick, children, type = "button" }: ButtonProps) {
  return (
    <button type={type} disabled={disabled ?? loading} onClick={onClick}
      aria-busy={loading}
      data-variant={variant}
      data-size={size}
      style={{ padding: size === "sm" ? "0.25rem 0.75rem" : size === "lg" ? "0.75rem 2rem" : "0.5rem 1.25rem", fontFamily: "var(--font-ui)", cursor: disabled ? "not-allowed" : "pointer" }}>
      {loading ? "…" : children}
    </button>
  );
}
