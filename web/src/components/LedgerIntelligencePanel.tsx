import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import { formatMoney } from "../format";
import { useBackdropClose, useModalChrome } from "../hooks/useModalChrome";

interface DuplicateItem {
  primary_id: string;
  duplicate_id: string;
  confidence: number;
  reason: string;
  amount: number;
  currency: string;
  primary_merchant?: string | null;
  duplicate_merchant?: string | null;
  primary_date: string;
  duplicate_date: string;
  primary_source: string;
  duplicate_source: string;
  time_diff_seconds: number;
  primary_category?: string | null;
  primary_subcategory?: string | null;
  primary_needs_review?: boolean;
  primary_account?: string | null;
  duplicate_category?: string | null;
  duplicate_subcategory?: string | null;
  duplicate_needs_review?: boolean;
  duplicate_account?: string | null;
}

function formatDuplicateDateTime(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  const datePart = dt.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  const hasTime = iso.includes("T") && !iso.includes("T00:00:00");
  if (!hasTime) return datePart;
  const timePart = dt.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  return `${datePart}, ${timePart}`;
}

interface AnomalyItem {
  id: string;
  anomaly_type: string;
  severity: "high" | "medium" | "low";
  title: string;
  description: string;
  amount: number;
  currency: string;
  transaction_id?: string | null;
  date: string;
  merchant?: string | null;
  category?: string | null;
  metadata: Record<string, any>;
}

interface LedgerIntelligencePanelProps {
  onShowToast?: (msg: string, type?: "success" | "error") => void;
  onTransactionClick?: (txId: string) => void;
}

export default function LedgerIntelligencePanel({
  onShowToast,
  onTransactionClick,
}: LedgerIntelligencePanelProps) {
  const [duplicates, setDuplicates] = useState<DuplicateItem[]>([]);
  const [anomalies, setAnomalies] = useState<AnomalyItem[]>([]);
  const [dismissedAnomalyIds, setDismissedAnomalyIds] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [isPreviewOpen, setIsPreviewOpen] = useState(false);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [actioningId, setActioningId] = useState<string | null>(null);
  const [keepChoice, setKeepChoice] = useState<Record<string, "primary" | "duplicate">>({});
  const [activeTab, setActiveTab] = useState<"anomalies" | "duplicates">("anomalies");

  const panelRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLDivElement>(null);
  const loadedOnceRef = useRef(false);
  const titleId = useId();

  useModalChrome(isModalOpen, () => setIsModalOpen(false), panelRef);
  const handleBackdropClick = useBackdropClose(isModalOpen, () => setIsModalOpen(false));

  const loadData = () => {
    loadedOnceRef.current = true;
    setLoading(true);
    Promise.all([
      api.getDuplicateCandidates(90).catch(() => []),
      api.getSpendingAnomalies(60).catch(() => []),
    ])
      .then(([dups, anoms]) => {
        setDuplicates(dups);
        setAnomalies(anoms);
        if (anoms.length === 0 && dups.length > 0) {
          setActiveTab("duplicates");
        }
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    // Lazy-load below-the-fold intelligence signals when visible or after initial paint idle
    const el = triggerRef.current;
    const fallbackTimer: number = window.setTimeout(() => {
      if (!loadedOnceRef.current) loadData();
    }, 350);

    let observer: IntersectionObserver | null = null;
    if (el && typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((e) => e.isIntersecting) && !loadedOnceRef.current) {
            window.clearTimeout(fallbackTimer);
            observer?.disconnect();
            loadData();
          }
        },
        { rootMargin: "200px" }
      );
      observer.observe(el);
    }

    return () => {
      window.clearTimeout(fallbackTimer);
      observer?.disconnect();
    };
  }, []);

  useEffect(() => {
    const handleSync = () => {
      loadData();
    };
    window.addEventListener("mymonee:sync-completed", handleSync);
    return () => window.removeEventListener("mymonee:sync-completed", handleSync);
  }, []);

  const handleMergeDuplicate = async (keepId: string, mergeId: string) => {
    setActioningId(mergeId);
    try {
      await api.mergeDuplicate(keepId, mergeId);
      onShowToast?.("Duplicate transaction merged and excluded from spending.", "success");
      setDuplicates((prev) =>
        prev.filter((d) => d.primary_id !== mergeId && d.duplicate_id !== mergeId)
      );
    } catch (err: any) {
      onShowToast?.(`Merge failed: ${err.message || "Unknown error"}`, "error");
    } finally {
      setActioningId(null);
    }
  };

  const handleDismissDuplicate = (duplicateId: string) => {
    setDuplicates((prev) => prev.filter((d) => d.duplicate_id !== duplicateId));
    onShowToast?.("Duplicate candidate dismissed.", "success");
  };

  const visibleAnomalies = anomalies.filter((a) => !dismissedAnomalyIds.has(a.id));
  const totalAlerts = visibleAnomalies.length + duplicates.length;

  const handleDismissAnomaly = (id: string) => {
    setDismissedAnomalyIds((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
    onShowToast?.("Spending alert dismissed.", "success");
  };

  if (!loading && totalAlerts === 0) {
    return null; // Clean state: don't clutter UI when all clean
  }

  return (
    <>
      {/* Architectural Divider Banner + Expandable Inline Preview Drawer */}
      <div
        ref={triggerRef}
        style={{
          marginBottom: 22,
          background: "var(--surface)",
          border: "1px solid var(--line)",
          borderLeft: "4px solid var(--warn)",
          borderRadius: "var(--radius-lg)",
          boxShadow: "var(--shadow-card)",
          overflow: "hidden",
        }}
      >
        <div
          onClick={() => setIsPreviewOpen((v) => !v)}
          role="button"
          tabIndex={0}
          aria-expanded={isPreviewOpen}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setIsPreviewOpen((v) => !v);
            }
          }}
          style={{
            padding: "12px 18px",
            cursor: "pointer",
            userSelect: "none",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", minWidth: 0 }}>
            <span style={{ fontSize: "1.05rem" }}>⚡</span>
            <h3 style={{ margin: 0, fontSize: "0.95rem", fontWeight: 700, color: "var(--ink)" }}>
              Ledger Intelligence &amp; Anomaly Signals
            </h3>
            {totalAlerts > 0 && (
              <span
                className="badge warn"
                style={{
                  fontSize: "var(--text-2xs)",
                  padding: "2px 8px",
                  fontWeight: 600,
                  borderRadius: 12,
                  whiteSpace: "nowrap",
                }}
              >
                {totalAlerts} Alert{totalAlerts !== 1 ? "s" : ""}
              </span>
            )}
            {totalAlerts > 0 && (
              <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", whiteSpace: "nowrap" }}>
                ({visibleAnomalies.length} spending surge{visibleAnomalies.length !== 1 ? "s" : ""} • {duplicates.length} duplicate candidate{duplicates.length !== 1 ? "s" : ""})
              </span>
            )}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <button
              type="button"
              className="btn quiet"
              onClick={(e) => {
                e.stopPropagation();
                setIsPreviewOpen((v) => !v);
              }}
              style={{
                fontSize: "var(--text-xs)",
                padding: "4px 10px",
                color: "var(--ink-secondary)",
                fontWeight: 600,
              }}
            >
              {isPreviewOpen ? "Hide Preview ↑" : "Preview ↓"}
            </button>
            <button
              type="button"
              className="btn quiet"
              onClick={(e) => {
                e.stopPropagation();
                setIsModalOpen(true);
              }}
              style={{
                fontSize: "var(--text-xs)",
                padding: "4px 10px",
                color: "var(--ink)",
                fontWeight: 600,
              }}
            >
              View All →
            </button>
          </div>
        </div>

        {isPreviewOpen && (
          <div
            style={{
              borderTop: "1px solid var(--line)",
              background: "var(--surface-subtle)",
              padding: "14px 18px",
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))",
              gap: 16,
            }}
          >
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ fontSize: "var(--text-2xs)", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ink-muted)" }}>
                Spending Surges ({visibleAnomalies.length})
              </div>
              {visibleAnomalies.length === 0 ? (
                <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", padding: "8px 0" }}>
                  No recent spending anomalies.
                </div>
              ) : (
                visibleAnomalies.slice(0, 2).map((a) => (
                  <div
                    key={a.id}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                      padding: "10px 12px",
                      borderRadius: "var(--radius-md)",
                      background: "var(--surface)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: "var(--text-xs)", fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {a.title}
                      </div>
                      <div style={{ fontSize: "var(--text-2xs)", color: "var(--ink-muted)", marginTop: 2, fontVariantNumeric: "tabular-nums" }}>
                        {formatMoney(a.amount, a.currency)} · {a.description}
                      </div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                      <button
                        type="button"
                        className="btn quiet"
                        style={{ fontSize: "var(--text-2xs)", padding: "3px 8px" }}
                        onClick={() => handleDismissAnomaly(a.id)}
                      >
                        Dismiss
                      </button>
                      {a.transaction_id && onTransactionClick && (
                        <button
                          type="button"
                          className="btn primary"
                          style={{ fontSize: "var(--text-2xs)", padding: "3px 9px" }}
                          onClick={() => onTransactionClick(a.transaction_id!)}
                        >
                          Review
                        </button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <div style={{ fontSize: "var(--text-2xs)", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ink-muted)" }}>
                Duplicate Candidates ({duplicates.length})
              </div>
              {duplicates.length === 0 ? (
                <div style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", padding: "8px 0" }}>
                  No duplicate candidates detected.
                </div>
              ) : (
                duplicates.slice(0, 2).map((d) => (
                  <div
                    key={`${d.primary_id}-${d.duplicate_id}`}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                      padding: "10px 12px",
                      borderRadius: "var(--radius-md)",
                      background: "var(--surface)",
                      border: "1px solid var(--border)",
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: "var(--text-xs)", fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {d.primary_merchant || "Unknown Merchant"}
                      </div>
                      <div style={{ fontSize: "var(--text-2xs)", color: "var(--ink-muted)", marginTop: 2, fontVariantNumeric: "tabular-nums" }}>
                        {formatDuplicateDateTime(d.primary_date)} · {formatMoney(d.amount, d.currency)} · {Math.round(d.confidence * 100)}% match
                        {d.primary_account ? ` · ${d.primary_account}` : ""}
                      </div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                      <button
                        type="button"
                        className="btn quiet"
                        style={{ fontSize: "var(--text-2xs)", padding: "3px 8px" }}
                        onClick={() => handleDismissDuplicate(d.duplicate_id)}
                      >
                        Dismiss
                      </button>
                      <button
                        type="button"
                        className="btn primary"
                        disabled={actioningId === d.duplicate_id}
                        style={{ fontSize: "var(--text-2xs)", padding: "3px 9px" }}
                        onClick={() => handleMergeDuplicate(d.primary_id, d.duplicate_id)}
                      >
                        {actioningId === d.duplicate_id ? "..." : "Merge"}
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>

      {/* Ledger Intelligence Modal */}
      {isModalOpen &&
        createPortal(
          <div className="modal-backdrop" onClick={handleBackdropClick} role="presentation">
            <div
              ref={panelRef}
              className="modal-panel"
              role="dialog"
              aria-modal="true"
              aria-labelledby={titleId}
              style={{
                width: "min(760px, 100%)",
                maxHeight: "min(88vh, 850px)",
                display: "flex",
                flexDirection: "column",
              }}
            >
              <div
                className="sheet-handle"
                onClick={() => setIsModalOpen(false)}
                aria-label="Dismiss sheet"
              />

              <header className="modal-header">
                <div style={{ minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <span style={{ fontSize: "1.1rem" }}>⚡</span>
                    <h2 id={titleId}>
                      Ledger Intelligence
                    </h2>
                    {totalAlerts > 0 && (
                      <span
                        className="badge warn"
                        style={{
                          fontSize: "0.72rem",
                          padding: "2px 8px",
                          fontWeight: 600,
                          borderRadius: 12,
                        }}
                      >
                        {totalAlerts} Alert{totalAlerts !== 1 ? "s" : ""}
                      </span>
                    )}
                  </div>
                  <p className="lead" style={{ margin: "4px 0 0", fontSize: "0.82rem" }}>
                    Automated anomaly detection, duplicate spending candidates, and ledger signals.
                  </p>
                </div>
                <button
                  type="button"
                  className="btn icon-btn quiet"
                  onClick={() => setIsModalOpen(false)}
                  aria-label="Close modal"
                  style={{ fontSize: "1.1rem", lineHeight: 1, padding: "4px 8px" }}
                >
                  ✕
                </button>
              </header>

              {/* Tab Navigation */}
              <div
                style={{
                  display: "flex",
                  gap: 8,
                  padding: "10px 20px",
                  borderBottom: "1px solid var(--line)",
                  background: "var(--surface)",
                  overflowX: "auto",
                  flexShrink: 0,
                }}
              >
                <button
                  type="button"
                  className={`btn quiet ${activeTab === "anomalies" ? "active" : ""}`}
                  onClick={() => setActiveTab("anomalies")}
                  style={{
                    fontSize: "0.80rem",
                    padding: "5px 12px",
                    fontWeight: 600,
                    background: activeTab === "anomalies" ? "var(--accent-soft)" : "transparent",
                    color: activeTab === "anomalies" ? "var(--accent)" : "var(--ink-muted)",
                    borderRadius: "var(--radius)",
                    whiteSpace: "nowrap",
                  }}
                >
                  Spending Surges ({visibleAnomalies.length})
                </button>
                <button
                  type="button"
                  className={`btn quiet ${activeTab === "duplicates" ? "active" : ""}`}
                  onClick={() => setActiveTab("duplicates")}
                  style={{
                    fontSize: "0.80rem",
                    padding: "5px 12px",
                    fontWeight: 600,
                    background: activeTab === "duplicates" ? "var(--accent-soft)" : "transparent",
                    color: activeTab === "duplicates" ? "var(--accent)" : "var(--ink-muted)",
                    borderRadius: "var(--radius)",
                    whiteSpace: "nowrap",
                  }}
                >
                  Duplicates Queue ({duplicates.length})
                </button>
              </div>

              {/* Scrollable Content Body */}
              <div
                className="modal-body"
                style={{
                  padding: "16px 20px",
                  overflowY: "auto",
                  flex: 1,
                  minHeight: 0,
                  WebkitOverflowScrolling: "touch",
                }}
              >
                {loading ? (
                  <div style={{ padding: "24px 0", textAlign: "center", color: "var(--ink-muted)", fontSize: "0.85rem" }}>
                    Scanning ledger signals…
                  </div>
                ) : activeTab === "anomalies" ? (
                  visibleAnomalies.length === 0 ? (
                    <div style={{ padding: "24px 0", textAlign: "center", color: "var(--ink-muted)", fontSize: "0.85rem" }}>
                      ✓ No spending spikes or subscription price hikes detected in the last 60 days.
                    </div>
                  ) : (
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(min(280px, 100%), 1fr))",
                        gap: 12,
                      }}
                    >
                      {visibleAnomalies.map((a) => (
                        <div
                          key={a.id}
                          style={{
                            padding: "14px 16px",
                            background: "var(--surface-muted)",
                            border: "1px solid var(--line)",
                            borderRadius: "var(--radius-md)",
                            display: "flex",
                            flexDirection: "column",
                            justifyContent: "space-between",
                            gap: 10,
                            minWidth: 0,
                            boxSizing: "border-box",
                          }}
                        >
                          <div style={{ minWidth: 0 }}>
                            <div
                              style={{
                                display: "flex",
                                alignItems: "center",
                                justifyContent: "space-between",
                                gap: 8,
                                marginBottom: 6,
                                flexWrap: "wrap",
                              }}
                            >
                              <span
                                style={{
                                  fontSize: "0.72rem",
                                  fontWeight: 700,
                                  textTransform: "uppercase",
                                  color: a.severity === "high" ? "var(--danger)" : "var(--warn)",
                                }}
                              >
                                {a.anomaly_type.replace(/_/g, " ")}
                              </span>
                              <span style={{ fontSize: "0.75rem", color: "var(--ink-muted)", whiteSpace: "nowrap" }}>
                                {new Date(a.date).toLocaleDateString("en-IN", { month: "short", day: "numeric" })}
                              </span>
                            </div>
                            <div
                              style={{
                                fontWeight: 600,
                                fontSize: "0.92rem",
                                color: "var(--ink)",
                                marginBottom: 4,
                                wordBreak: "break-word",
                              }}
                            >
                              {a.title}
                            </div>
                            <div
                              style={{
                                fontSize: "0.80rem",
                                color: "var(--ink-muted)",
                                lineHeight: 1.4,
                                wordBreak: "break-word",
                              }}
                            >
                              {a.description}
                            </div>
                          </div>

                          <div
                            style={{
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "space-between",
                              gap: 8,
                              marginTop: 4,
                              flexWrap: "wrap",
                            }}
                          >
                            <span
                              style={{
                                fontWeight: 700,
                                fontVariantNumeric: "tabular-nums",
                                fontSize: "var(--text-md)",
                              }}
                            >
                              {formatMoney(a.amount)}
                            </span>
                            {a.transaction_id && onTransactionClick && (
                              <button
                                type="button"
                                className="btn quiet"
                                onClick={() => {
                                  setIsModalOpen(false);
                                  onTransactionClick(a.transaction_id!);
                                }}
                                style={{ fontSize: "0.75rem", padding: "3px 8px" }}
                              >
                                Inspect Tx →
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )
                ) : duplicates.length === 0 ? (
                  <div style={{ padding: "24px 0", textAlign: "center", color: "var(--ink-muted)", fontSize: "0.85rem" }}>
                    ✓ No multi-provider duplicate transactions detected in the last 90 days.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                    {duplicates.map((d) => {
                      const pairKey = `${d.primary_id}-${d.duplicate_id}`;
                      const chosen = keepChoice[pairKey] || "primary";
                      const keepId = chosen === "primary" ? d.primary_id : d.duplicate_id;
                      const mergeId = chosen === "primary" ? d.duplicate_id : d.primary_id;
                      const sides = [
                        {
                          key: "primary" as const,
                          merchant: d.primary_merchant,
                          date: d.primary_date,
                          account: d.primary_account,
                          category: d.primary_category,
                          subcategory: d.primary_subcategory,
                          needsReview: d.primary_needs_review,
                        },
                        {
                          key: "duplicate" as const,
                          merchant: d.duplicate_merchant,
                          date: d.duplicate_date,
                          account: d.duplicate_account,
                          category: d.duplicate_category,
                          subcategory: d.duplicate_subcategory,
                          needsReview: d.duplicate_needs_review,
                        },
                      ];

                      return (
                        <div
                          key={pairKey}
                          style={{
                            padding: "14px 16px",
                            background: "var(--surface-muted)",
                            border: "1px solid var(--line)",
                            borderRadius: "var(--radius-md)",
                            display: "flex",
                            flexDirection: "column",
                            gap: 10,
                            minWidth: 0,
                            boxSizing: "border-box",
                          }}
                        >
                          <div
                            style={{
                              display: "flex",
                              alignItems: "center",
                              gap: 8,
                              flexWrap: "wrap",
                            }}
                          >
                            <span
                              style={{
                                fontWeight: 700,
                                fontSize: "0.95rem",
                                color: "var(--ink)",
                                wordBreak: "break-word",
                              }}
                            >
                              {d.primary_merchant || "Unknown Merchant"}
                            </span>
                            <span className="badge warn" style={{ fontSize: "0.70rem", whiteSpace: "nowrap" }}>
                              {Math.round(d.confidence * 100)}% Match
                            </span>
                            <span style={{ fontSize: "var(--text-xs)", color: "var(--ink-muted)", fontVariantNumeric: "tabular-nums" }}>
                              {formatDuplicateDateTime(d.primary_date)}
                            </span>
                            <span
                              style={{
                                fontWeight: 700,
                                fontVariantNumeric: "tabular-nums",
                                fontSize: "var(--text-md)",
                                marginLeft: "auto",
                              }}
                            >
                              {formatMoney(d.amount)}
                            </span>
                          </div>

                          <div
                            style={{
                              display: "grid",
                              gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                              gap: 8,
                            }}
                          >
                            {sides.map((item) => {
                              const isKept = chosen === item.key;
                              return (
                                <label
                                  key={item.key}
                                  style={{
                                    padding: "10px 12px",
                                    borderRadius: "var(--radius-sm)",
                                    background: "var(--surface)",
                                    border: isKept ? "1.5px solid var(--accent)" : "1px solid var(--border)",
                                    opacity: isKept ? 1 : 0.78,
                                    display: "flex",
                                    flexDirection: "column",
                                    gap: 4,
                                    minWidth: 0,
                                    cursor: "pointer",
                                    transition: "border-color 0.14s ease, opacity 0.14s ease",
                                  }}
                                >
                                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                                    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: "var(--text-2xs)", fontWeight: 700, color: isKept ? "var(--accent)" : "var(--ink-muted)" }}>
                                      <input
                                        type="checkbox"
                                        checked={isKept}
                                        onChange={() =>
                                          setKeepChoice((prev) => ({
                                            ...prev,
                                            [pairKey]: item.key,
                                          }))
                                        }
                                        style={{ accentColor: "var(--accent)", cursor: "pointer", margin: 0 }}
                                      />
                                      <span>{isKept ? "Keep" : "Merge"}</span>
                                    </span>
                                    <span style={{ fontSize: "var(--text-2xs)", color: "var(--ink-muted)", fontVariantNumeric: "tabular-nums" }}>
                                      {formatDuplicateDateTime(item.date)}
                                    </span>
                                  </div>
                                  <div style={{ fontSize: "var(--text-xs)", fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                    {item.merchant || "Unknown Merchant"}
                                  </div>
                                  <div style={{ fontSize: "var(--text-2xs)", color: "var(--ink-secondary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                    {item.account || "Unlinked account"}
                                  </div>
                                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", marginTop: 2 }}>
                                    {item.category ? (
                                      <span className="badge" style={{ fontSize: "0.68rem", background: "var(--surface-subtle)", color: "var(--ink)", border: "1px solid var(--border)" }}>
                                        {item.category}
                                        {item.subcategory ? ` › ${item.subcategory}` : ""}
                                      </span>
                                    ) : (
                                      <span className="badge review" style={{ fontSize: "0.68rem" }}>
                                        {item.needsReview ? "Needs Review" : "Unclassified"}
                                      </span>
                                    )}
                                    {item.category && item.needsReview && (
                                      <span className="badge review" style={{ fontSize: "0.68rem" }}>
                                        Needs Review
                                      </span>
                                    )}
                                  </div>
                                </label>
                              );
                            })}
                          </div>

                          <div
                            style={{
                              display: "flex",
                              alignItems: "center",
                              gap: 8,
                              flexWrap: "wrap",
                              justifyContent: "flex-end",
                            }}
                          >
                            <button
                              type="button"
                              className="btn quiet"
                              onClick={() => handleDismissDuplicate(d.duplicate_id)}
                              style={{ fontSize: "0.80rem", padding: "6px 12px" }}
                            >
                              Keep Both
                            </button>
                            <button
                              type="button"
                              className="btn primary"
                              disabled={actioningId === mergeId}
                              onClick={() => void handleMergeDuplicate(keepId, mergeId)}
                              style={{ fontSize: "0.80rem", padding: "6px 14px", fontWeight: 600 }}
                            >
                              {actioningId === mergeId ? "Merging…" : "Merge Duplicate"}
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Modal Footer */}
              <footer
                className="modal-footer"
                style={{
                  padding: "12px 20px",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  flexShrink: 0,
                }}
              >
                <span style={{ fontSize: "0.78rem", color: "var(--ink-muted)" }}>
                  {activeTab === "anomalies"
                    ? `${anomalies.length} surge signal${anomalies.length !== 1 ? "s" : ""} in past 60 days`
                    : `${duplicates.length} duplicate candidate${duplicates.length !== 1 ? "s" : ""} in past 90 days`}
                </span>
                <button
                  type="button"
                  className="btn quiet"
                  onClick={() => setIsModalOpen(false)}
                  style={{ fontSize: "0.82rem", padding: "6px 14px" }}
                >
                  Done
                </button>
              </footer>
            </div>
          </div>,
          document.body
        )}
    </>
  );
}
