import React from "react";
import SurfaceCard from "./SurfaceCard";

export interface MetricCardProps {
  label: React.ReactNode;
  value: React.ReactNode;
  hint?: React.ReactNode;
  delta?: {
    value: number | string;
    isPositive?: boolean;
    label?: string;
  };
  icon?: React.ReactNode;
  badge?: React.ReactNode;
  variant?: "standard" | "subtle" | "hero";
  valueColor?: string;
  onClick?: () => void;
  className?: string;
  style?: React.CSSProperties;
}

export default function MetricCard({
  label,
  value,
  hint,
  delta,
  icon,
  badge,
  variant = "standard",
  valueColor,
  onClick,
  className = "",
  style,
}: MetricCardProps) {
  const isClickable = Boolean(onClick);

  return (
    <SurfaceCard
      variant={variant}
      padding="md"
      className={`metric-card ${isClickable ? "metric-card-interactive" : ""} ${className}`.trim()}
      style={{
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        cursor: isClickable ? "pointer" : "default",
        ...style,
      }}
      onClick={onClick}
    >
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12, marginBottom: 8 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {icon && (
            <div style={{ color: "var(--ink-muted)", display: "flex", alignItems: "center", flexShrink: 0 }}>
              {icon}
            </div>
          )}
          <span
            style={{
              fontSize: "var(--text-xs)",
              fontWeight: 600,
              letterSpacing: "0.04em",
              textTransform: "uppercase",
              color: "var(--ink-muted)",
            }}
          >
            {label}
          </span>
        </div>
        {badge}
      </div>

      <div
        style={{
          fontSize: "clamp(1.55rem, 2.2vw, 2.05rem)",
          fontWeight: 700,
          fontFamily: "var(--font-display)",
          letterSpacing: "-0.02em",
          lineHeight: 1.1,
          fontVariantNumeric: "tabular-nums",
          color: valueColor || "var(--ink)",
          margin: "4px 0",
        }}
      >
        {value}
      </div>

      {(hint || delta) && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            fontSize: "0.8rem",
            color: "var(--ink-muted)",
            marginTop: 4,
            flexWrap: "wrap",
          }}
        >
          {delta && (
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 3,
                fontWeight: 600,
                fontVariantNumeric: "tabular-nums",
                color: delta.isPositive ? "var(--credit, #2f6d4f)" : "var(--debit, #a5333b)",
              }}
            >
              {delta.isPositive ? "↑" : "↓"} {delta.value} {delta.label || ""}
            </span>
          )}
          {hint && <span>{hint}</span>}
        </div>
      )}
    </SurfaceCard>
  );
}
