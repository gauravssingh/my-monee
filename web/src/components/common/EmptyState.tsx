import React from "react";
import SurfaceCard from "./SurfaceCard";

export interface EmptyStateProps {
  icon?: React.ReactNode;
  title: string;
  description?: string;
  action?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

export default function EmptyState({
  icon,
  title,
  description,
  action,
  className = "",
  style,
}: EmptyStateProps) {
  return (
    <SurfaceCard
      variant="subtle"
      padding="lg"
      className={`empty-state-card ${className}`.trim()}
      style={{
        textAlign: "center",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "48px 24px",
        gap: 12,
        ...style,
      }}
    >
      {icon ? (
        <div style={{ color: "var(--ink-muted)", opacity: 0.8, fontSize: "2rem", marginBottom: 4 }}>
          {icon}
        </div>
      ) : (
        <svg
          width="40"
          height="40"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          style={{ color: "var(--ink-muted)", opacity: 0.6, marginBottom: 4 }}
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="10" />
          <line x1="12" y1="8" x2="12" y2="12" />
          <line x1="12" y1="16" x2="12.01" y2="16" />
        </svg>
      )}
      <h3
        style={{
          margin: 0,
          fontSize: "1.05rem",
          fontWeight: 600,
          color: "var(--ink)",
          letterSpacing: "-0.01em",
        }}
      >
        {title}
      </h3>
      {description && (
        <p
          style={{
            margin: 0,
            maxWidth: 440,
            fontSize: "0.86rem",
            color: "var(--ink-muted)",
            lineHeight: 1.5,
          }}
        >
          {description}
        </p>
      )}
      {action && <div style={{ marginTop: 8 }}>{action}</div>}
    </SurfaceCard>
  );
}
