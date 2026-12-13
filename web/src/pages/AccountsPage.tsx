import { lazy, Suspense, useCallback, useEffect, useState, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, NavLink } from "react-router-dom";
import { api, type Account, type CreditCardStatement } from "../api";
import { useToast } from "../hooks/useToast";
import { formatMoney } from "../format";
import { useBackdropClose, useModalChrome } from "../hooks/useModalChrome";
import Badge from "../components/common/Badge";
import PageHeader from "../components/common/PageHeader";
import AccountBadge from "../components/common/AccountBadge";
import SurfaceCard from "../components/common/SurfaceCard";
import MetricCard from "../components/common/MetricCard";
import EmptyState from "../components/common/EmptyState";
import { IconCheck, IconAlertTriangle, IconLock } from "../components/common/Icons";

const StatementDetailModal = lazy(() =>
  import("../components/StatementDetailModal").then((m) => ({ default: m.StatementDetailModal }))
);
const PasswordProfileModal = lazy(() =>
  import("../components/PasswordProfileModal").then((m) => ({ default: m.PasswordProfileModal }))
);
const UploadStatementModal = lazy(() =>
  import("../components/UploadStatementModal").then((m) => ({ default: m.UploadStatementModal }))
);

function AccountsSkeleton() {
  return (
    <>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
          gap: 16,
          marginBottom: 24,
        }}
        aria-hidden="true"
      >
        {Array.from({ length: 3 }).map((_, idx) => (
          <div key={idx} className="skeleton-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <span className="skeleton-box" style={{ width: 120, height: 11 }} />
            <span className="skeleton-box" style={{ width: 148, height: 28, borderRadius: 8 }} />
            <span className="skeleton-box" style={{ width: 140, height: 11 }} />
          </div>
        ))}
      </div>

      <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 24 }} aria-hidden="true">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14, gap: 8 }}>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <span className="skeleton-box" style={{ width: 190, height: 16 }} />
            <span className="skeleton-box" style={{ width: 76, height: 11 }} />
          </div>
          <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6 }}>
            <span className="skeleton-box" style={{ width: 84, height: 10 }} />
            <span className="skeleton-box" style={{ width: 112, height: 18 }} />
          </div>
        </div>
        <SurfaceCard padding="none" style={{ overflow: "hidden" }}>
          <div className="tx-table-desktop" style={{ padding: "8px 14px", display: "flex", flexDirection: "column", gap: 12 }}>
            {Array.from({ length: 4 }).map((_, rowIdx) => (
              <div
                key={rowIdx}
                style={{
                  display: "grid",
                  gridTemplateColumns: "2fr 1fr 1.4fr 1fr 72px",
                  alignItems: "center",
                  gap: 12,
                  padding: "8px 0",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <span className="skeleton-box" style={{ width: 24, height: 24, borderRadius: 8 }} />
                  <span className="skeleton-box" style={{ width: "60%", height: 13 }} />
                </div>
                <span className="skeleton-box" style={{ width: 78, height: 20, borderRadius: 9999 }} />
                <span className="skeleton-box" style={{ width: 108, height: 12 }} />
                <span className="skeleton-box" style={{ width: 84, height: 14, justifySelf: "end" }} />
                <span className="skeleton-box" style={{ width: 48, height: 18, justifySelf: "end" }} />
              </div>
            ))}
          </div>
          <div className="tx-cards-mobile" style={{ padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
            {Array.from({ length: 3 }).map((_, idx) => (
              <div key={idx} className="skeleton-card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span className="skeleton-box" style={{ width: "52%", height: 14 }} />
                  <span className="skeleton-box" style={{ width: 76, height: 16 }} />
                </div>
                <span className="skeleton-box" style={{ width: "38%", height: 11 }} />
              </div>
            ))}
          </div>
        </SurfaceCard>
      </SurfaceCard>

      <CreditCardsSectionSkeleton />
    </>
  );
}

function CreditCardsSectionSkeleton() {
  return (
    <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 24 }} aria-hidden="true">
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14, gap: 8 }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <span className="skeleton-box" style={{ width: 200, height: 16 }} />
          <span className="skeleton-box" style={{ width: 64, height: 11 }} />
        </div>
        <span className="skeleton-box" style={{ width: 110, height: 20 }} />
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {Array.from({ length: 3 }).map((_, idx) => (
          <div key={idx} className="skeleton-card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, flex: 1 }}>
              <span className="skeleton-box" style={{ width: 24, height: 24, borderRadius: 8 }} />
              <span className="skeleton-box" style={{ width: "42%", height: 14 }} />
            </div>
            <span className="skeleton-box" style={{ width: 92, height: 16 }} />
          </div>
        ))}
      </div>
    </SurfaceCard>
  );
}

function ClosedAccountsSectionSkeleton() {
  return (
    <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 24, opacity: 0.9 }} aria-hidden="true">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
        <span className="skeleton-box" style={{ width: 148, height: 16 }} />
        <span className="skeleton-box" style={{ width: 64, height: 18, borderRadius: 9999 }} />
      </div>
      <div className="skeleton-card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <span className="skeleton-box" style={{ width: "45%", height: 14 }} />
        <span className="skeleton-box" style={{ width: 72, height: 14 }} />
      </div>
    </SurfaceCard>
  );
}

function LazyVisibleSection({
  children,
  fallback,
  rootMargin = "180px 0px",
}: {
  children: ReactNode;
  fallback: ReactNode;
  rootMargin?: string;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (visible) return;
    const el = hostRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [visible, rootMargin]);

  return <div ref={hostRef}>{visible ? children : fallback}</div>;
}


function AccountModal({
  open,
  account,
  onClose,
  onSave,
  showToast,
  validHandles,
}: {
  open: boolean;
  account: Partial<Account> | null;
  onClose: () => void;
  onSave: (data: Partial<Account>) => Promise<void>;
  showToast: (msg: string, type: "success" | "error") => void;
  validHandles: string[];
}) {
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  const [formData, setFormData] = useState<Partial<Account>>({});
  const [saving, setSaving] = useState(false);

  useModalChrome(open, onClose, closeRef);
  const onBackdropClick = useBackdropClose(open, onClose);

  useEffect(() => {
    if (open && account) {
      setFormData({
        ...account,
        account_type: (account.account_type || "BANK").toUpperCase(),
        status: account.status || "active",
      });
    } else {
      setFormData({
        name: "",
        account_type: "BANK",
        is_asset: true,
        is_liability: false,
        currency: "INR",
        account_number_masked: "",
        card_last4: "",
        upi_identifier_masked: "",
        credit_limit: 0,
        opening_balance: 0,
        status: "active",
      });
    }
  }, [open, account]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    // Validate UPI IDs or Phones
    if (formData.upi_identifier_masked && formData.account_type !== "CREDIT_CARD") {
      const identifiers = formData.upi_identifier_masked.split(",").map(s => s.trim()).filter(Boolean);
      const phoneRegex = /^[0-9]{10}$/; // Basic 10-digit phone
      
      for (const id of identifiers) {
        if (phoneRegex.test(id)) continue;

        const parts = id.split("@");
        if (parts.length !== 2) {
          showToast(`Invalid format: '${id}'. Must be a valid UPI ID (e.g. user@bank) or a 10-digit phone number.`, "error");
          return;
        }

        const [username, handle] = parts;
        if (!/^[a-zA-Z0-9._-]{2,256}$/.test(username)) {
          showToast(`Invalid UPI username in '${id}'.`, "error");
          return;
        }
        
        if (validHandles.length > 0 && !validHandles.includes(handle.toLowerCase())) {
          showToast(`Unsupported UPI handle: '@${handle}'. Accepted handles: ${validHandles.join(", ")}`, "error");
          return;
        }
      }
    }

    setSaving(true);
    try {
      await onSave(formData);
    } finally {
      setSaving(false);
    }
  };

  return createPortal(
    <div className="modal-backdrop" role="presentation" onClick={onBackdropClick}>
      <form
        className="modal-panel"
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
        onSubmit={handleSubmit}
        style={{
          width: "100%",
          maxWidth: 520,
          display: "flex",
          flexDirection: "column",
          maxHeight: "min(90vh, 700px)",
          boxSizing: "border-box",
        }}
      >
        <div className="sheet-handle" onClick={onClose} aria-label="Dismiss sheet" />

        <header className="modal-header" style={{ flexShrink: 0, padding: "16px 20px 12px", borderBottom: "1px solid var(--line)" }}>
          <div>
            <h2 id={titleId}>
              {account?.id ? "Edit Account" : "Add Account"}
            </h2>
            <p className="lead" style={{ margin: "2px 0 0", fontSize: "0.8rem", color: "var(--ink-muted)" }}>
              {account?.id ? "Update account details and identifiers." : "Add a bank, card, wallet, or other financial account."}
            </p>
          </div>
          <div className="modal-actions">
            <button ref={closeRef} type="button" className="btn icon-btn" onClick={onClose} aria-label="Close modal">
              <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
            </button>
          </div>
        </header>

        <div
          className="modal-body"
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 16,
            flex: "0 1 auto",
            minHeight: 0,
            overflowY: "auto",
            padding: "16px 20px",
            width: "100%",
            boxSizing: "border-box",
          }}
        >
          {/* Section: Basic Info */}
          <section style={{ display: "flex", flexDirection: "column", gap: 10, width: "100%", minWidth: 0 }}>
            <h3 style={{ fontSize: "0.7rem", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ink-muted)", margin: 0, fontWeight: 700 }}>
              BASIC INFORMATION
            </h3>
            <div style={{ display: "flex", flexDirection: "column", gap: 10, width: "100%", minWidth: 0 }}>
              <div className="field" style={{ width: "100%", minWidth: 0 }}>
                <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                  Account Name <span style={{ color: "var(--accent)" }}>*</span>
                </label>
                <input
                  type="text"
                  className="input"
                  value={formData.name || ""}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  required
                  placeholder="e.g. HDFC Checking, Scapia VISA"
                  style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                />
              </div>

              <div className="field" style={{ width: "100%", minWidth: 0 }}>
                <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 6 }}>
                  Account Type
                </label>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, width: "100%", minWidth: 0 }}>
                  {[
                    { id: "BANK", label: "Bank" },
                    { id: "CREDIT_CARD", label: "Credit Card" },
                    { id: "WALLET", label: "Wallet" },
                    { id: "INVESTMENT", label: "Investment" },
                    { id: "LOAN", label: "Loan" },
                    { id: "CASH", label: "Cash" },
                  ].map((type) => {
                    const isSelected = formData.account_type === type.id;
                    return (
                      <button
                        key={type.id}
                        type="button"
                        onClick={() => {
                          const isLiab = type.id === "CREDIT_CARD" || type.id.includes("LOAN");
                          setFormData({
                            ...formData,
                            account_type: type.id,
                            is_asset: !isLiab,
                            is_liability: isLiab,
                          });
                        }}
                        style={{
                          padding: "4px 11px",
                          height: 28,
                          borderRadius: "var(--radius-sm)",
                          border: `1px solid ${isSelected ? "var(--accent)" : "var(--line)"}`,
                          background: isSelected ? "var(--accent-soft)" : "var(--surface)",
                          color: isSelected ? "var(--accent)" : "var(--ink)",
                          fontWeight: isSelected ? 600 : 400,
                          cursor: "pointer",
                          fontSize: "0.8rem",
                          outline: "none",
                          transition: "all 0.15s ease",
                        }}
                      >
                        {type.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="field" style={{ width: "100%", minWidth: 0 }}>
                <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 6 }}>
                  Account Status
                </label>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, width: "100%", minWidth: 0 }}>
                  {[
                    { id: "active", label: "Active" },
                    { id: "closed", label: "Closed" },
                  ].map((st) => {
                    const currentStatus = formData.status || "active";
                    const isSelected = currentStatus === st.id;
                    return (
                      <button
                        key={st.id}
                        type="button"
                        onClick={() => setFormData({ ...formData, status: st.id })}
                        style={{
                          padding: "4px 11px",
                          height: 28,
                          borderRadius: "var(--radius-sm)",
                          border: `1px solid ${isSelected ? (st.id === "closed" ? "var(--ink-muted)" : "var(--accent)") : "var(--line)"}`,
                          background: isSelected ? (st.id === "closed" ? "var(--surface-muted)" : "var(--accent-soft)") : "var(--surface)",
                          color: isSelected ? (st.id === "closed" ? "var(--ink)" : "var(--accent)") : "var(--ink-muted)",
                          fontWeight: isSelected ? 600 : 400,
                          cursor: "pointer",
                          fontSize: "0.8rem",
                          outline: "none",
                          transition: "all 0.15s ease",
                        }}
                      >
                        {st.label}
                      </button>
                    );
                  })}
                </div>
                {(formData.status || "active") === "closed" && (
                  <div style={{ fontSize: "0.75rem", color: "var(--ink-muted)", marginTop: 4 }}>
                    Closed accounts preserve historical transactions but are excluded from active balances and new UPI matching.
                  </div>
                )}
              </div>

              {formData.is_asset && !formData.is_liability && (
                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 6 }}>
                    Cashflow Role
                  </label>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, width: "100%", minWidth: 0 }}>
                    {[
                      { id: "default", value: null as "operating" | "savings" | null, label: "Auto (Default)" },
                      { id: "operating", value: "operating" as const, label: "Operating Cash (Spendable)" },
                      { id: "savings", value: "savings" as const, label: "Savings Reserve (Untouched)" },
                    ].map((roleOpt) => {
                      const currVal = formData.cash_role || null;
                      const isSelected = currVal === roleOpt.value;
                      return (
                        <button
                          key={roleOpt.id}
                          type="button"
                          onClick={() => setFormData({ ...formData, cash_role: roleOpt.value })}
                          style={{
                            padding: "4px 11px",
                            height: 28,
                            borderRadius: "var(--radius-sm)",
                            border: `1px solid ${isSelected ? (roleOpt.value === "savings" ? "var(--credit)" : "var(--accent)") : "var(--line)"}`,
                            background: isSelected ? (roleOpt.value === "savings" ? "var(--credit-soft)" : "var(--accent-soft)") : "var(--surface)",
                            color: isSelected ? (roleOpt.value === "savings" ? "var(--credit)" : "var(--accent)") : "var(--ink-secondary)",
                            fontWeight: isSelected ? 600 : 400,
                            cursor: "pointer",
                            fontSize: "0.8rem",
                            outline: "none",
                            transition: "all 0.15s ease",
                          }}
                        >
                          {roleOpt.label}
                        </button>
                      );
                    })}
                  </div>
                  <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)", marginTop: 4 }}>
                    Savings Reserve accounts appear on your Dashboard but stay excluded from Safe-to-Spend runway.
                  </div>
                </div>
              )}
            </div>
          </section>

          {/* Section: Identifiers */}
          <section style={{ display: "flex", flexDirection: "column", gap: 10, width: "100%", minWidth: 0 }}>
            <h3 style={{ fontSize: "0.7rem", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ink-muted)", margin: 0, fontWeight: 700 }}>
              IDENTIFIERS (OPTIONAL)
            </h3>
            <div className="account-form-grid" style={{ gap: 10 }}>
              <div className="field" style={{ width: "100%", minWidth: 0 }}>
                <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                  Account Mask (Last 4)
                </label>
                <input
                  type="text"
                  className="input"
                  value={formData.account_number_masked || ""}
                  onChange={(e) => setFormData({ ...formData, account_number_masked: e.target.value })}
                  placeholder="e.g. 1234 or XX1234"
                  style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                />
              </div>

              {formData.account_type === "CREDIT_CARD" ? (
                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Card Last 4
                  </label>
                  <input
                    type="text"
                    className="input"
                    value={formData.card_last4 || ""}
                    onChange={(e) => setFormData({ ...formData, card_last4: e.target.value })}
                    placeholder="e.g. 5678"
                    maxLength={4}
                    style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                  />
                </div>
              ) : (
                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    UPI IDs / Handles
                  </label>
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, width: "100%", minWidth: 0 }}>
                    {(formData.upi_identifier_masked ? formData.upi_identifier_masked.split(",") : [""]).map((upi, i, arr) => (
                      <div key={i} style={{ display: "flex", gap: 6, width: "100%", minWidth: 0 }}>
                        <input
                          type="text"
                          className="input"
                          value={upi}
                          onChange={(e) => {
                            const newUpis = [...arr];
                            newUpis[i] = e.target.value;
                            setFormData({ ...formData, upi_identifier_masked: newUpis.join(",") });
                          }}
                          placeholder="e.g. user@okhdfcbank"
                          style={{ flex: 1, height: 34, minWidth: 0, boxSizing: "border-box" }}
                        />
                        {arr.length > 1 && (
                          <button
                            type="button"
                            className="btn quiet icon-btn"
                            title="Remove UPI ID"
                            onClick={() => {
                              const newUpis = arr.filter((_, idx) => idx !== i);
                              setFormData({ ...formData, upi_identifier_masked: newUpis.join(",") });
                            }}
                            style={{ height: 34, width: 34, padding: 0, flexShrink: 0 }}
                          >
                            <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
                          </button>
                        )}
                      </div>
                    ))}
                    <button
                      type="button"
                      className="btn quiet"
                      onClick={() => {
                        const arr = formData.upi_identifier_masked ? formData.upi_identifier_masked.split(",") : [""];
                        setFormData({ ...formData, upi_identifier_masked: [...arr, ""].join(",") });
                      }}
                      style={{ fontSize: "0.78rem", height: 26, padding: "0 8px", alignSelf: "flex-start" }}
                    >
                      + Add UPI ID
                    </button>
                  </div>
                </div>
              )}
            </div>
          </section>

          {/* Section: Balances */}
          <section style={{ display: "flex", flexDirection: "column", gap: 10, width: "100%", minWidth: 0 }}>
            <h3 style={{ fontSize: "0.7rem", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ink-muted)", margin: 0, fontWeight: 700 }}>
              BALANCES & LIMITS
            </h3>
            <div className="account-form-grid" style={{ gap: 10 }}>
              <div className="field" style={{ width: "100%", minWidth: 0 }}>
                <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                  Opening Balance
                </label>
                <div style={{ display: "flex", width: "100%", minWidth: 0 }}>
                  <div
                    style={{
                      height: 34,
                      padding: "0 10px",
                      border: "1px solid var(--line)",
                      borderRight: "none",
                      borderRadius: "var(--radius-sm) 0 0 var(--radius-sm)",
                      background: "var(--surface-muted)",
                      color: "var(--ink-muted)",
                      fontSize: "0.8rem",
                      display: "flex",
                      alignItems: "center",
                      flexShrink: 0,
                    }}
                  >
                    ₹ INR
                  </div>
                  <input
                    type="number"
                    className="input"
                    style={{ flex: 1, height: 34, borderRadius: "0 var(--radius-sm) var(--radius-sm) 0", minWidth: 0, boxSizing: "border-box" }}
                    value={formData.opening_balance || ""}
                    onChange={(e) => setFormData({ ...formData, opening_balance: parseFloat(e.target.value) || 0 })}
                    placeholder="0.00"
                    step="0.01"
                  />
                </div>
              </div>

              {formData.account_type === "CREDIT_CARD" && (
                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Credit Limit
                  </label>
                  <div style={{ display: "flex", width: "100%", minWidth: 0 }}>
                    <div
                      style={{
                        height: 34,
                        padding: "0 10px",
                        border: "1px solid var(--line)",
                        borderRight: "none",
                        borderRadius: "var(--radius-sm) 0 0 var(--radius-sm)",
                        background: "var(--surface-muted)",
                        color: "var(--ink-muted)",
                        fontSize: "0.8rem",
                        display: "flex",
                        alignItems: "center",
                        flexShrink: 0,
                      }}
                    >
                      ₹ INR
                    </div>
                    <input
                      type="number"
                      className="input"
                      style={{ flex: 1, height: 34, borderRadius: "0 var(--radius-sm) var(--radius-sm) 0", minWidth: 0, boxSizing: "border-box" }}
                      value={formData.credit_limit || ""}
                      onChange={(e) => setFormData({ ...formData, credit_limit: parseFloat(e.target.value) || 0 })}
                      placeholder="e.g. 500000"
                      min="0"
                      step="0.01"
                    />
                  </div>
                </div>
              )}
            </div>
          </section>

          {formData.account_type === "CREDIT_CARD" && (
            <section style={{ display: "flex", flexDirection: "column", gap: 10, width: "100%", minWidth: 0 }}>
              <h3 style={{ fontSize: "0.7rem", textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--ink-muted)", margin: 0, fontWeight: 700 }}>
                BILLING CYCLE &amp; DATES
              </h3>
              <div className="account-form-grid" style={{ gap: 10 }}>
                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Billing Cycle Start Day
                  </label>
                  <input
                    type="number"
                    className="input"
                    min={1}
                    max={31}
                    value={formData.billing_cycle_start_day ?? ""}
                    onChange={(e) => {
                      const raw = e.target.value.trim();
                      setFormData({
                        ...formData,
                        billing_cycle_start_day: raw ? parseInt(raw, 10) : null,
                      });
                    }}
                    placeholder="e.g. 21"
                    style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                  />
                </div>

                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Billing Cycle End Day
                  </label>
                  <input
                    type="number"
                    className="input"
                    min={1}
                    max={31}
                    value={formData.billing_cycle_end_day ?? ""}
                    onChange={(e) => {
                      const raw = e.target.value.trim();
                      setFormData({
                        ...formData,
                        billing_cycle_end_day: raw ? parseInt(raw, 10) : null,
                      });
                    }}
                    placeholder="e.g. 20"
                    style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                  />
                </div>

                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Statement Release Day
                  </label>
                  <input
                    type="number"
                    className="input"
                    min={1}
                    max={31}
                    value={formData.statement_release_day ?? ""}
                    onChange={(e) => {
                      const raw = e.target.value.trim();
                      setFormData({
                        ...formData,
                        statement_release_day: raw ? parseInt(raw, 10) : null,
                      });
                    }}
                    placeholder="e.g. 21"
                    style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                  />
                </div>

                <div className="field" style={{ width: "100%", minWidth: 0 }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Payment Due Day
                  </label>
                  <input
                    type="number"
                    className="input"
                    min={1}
                    max={31}
                    value={formData.payment_due_day ?? ""}
                    onChange={(e) => {
                      const raw = e.target.value.trim();
                      setFormData({
                        ...formData,
                        payment_due_day: raw ? parseInt(raw, 10) : null,
                      });
                    }}
                    placeholder="e.g. 9"
                    style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                  />
                </div>

                <div className="field" style={{ width: "100%", minWidth: 0, gridColumn: "1 / -1" }}>
                  <label className="label" style={{ display: "block", fontSize: "0.8rem", fontWeight: 600, color: "var(--ink)", marginBottom: 4 }}>
                    Last Payment Date
                  </label>
                  <input
                    type="date"
                    className="input"
                    value={formData.last_payment_date ? formData.last_payment_date.slice(0, 10) : ""}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        last_payment_date: e.target.value || null,
                      })
                    }
                    style={{ width: "100%", height: 34, minWidth: 0, boxSizing: "border-box" }}
                  />
                </div>
              </div>
            </section>
          )}
        </div>

        <footer
          className="modal-footer"
          style={{
            flexShrink: 0,
            padding: "12px 20px max(14px, env(safe-area-inset-bottom, 14px))",
            borderTop: "1px solid var(--line)",
            display: "flex",
            justifyContent: "flex-end",
            gap: 8,
          }}
        >
          <button type="button" className="btn quiet" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button type="submit" className="btn primary" disabled={saving}>
            {saving ? "Saving..." : "Save Account"}
          </button>
        </footer>
      </form>
    </div>,
    document.body
  );
}

function formatPeriod(startStr: string | null | undefined, endStr: string | null | undefined): string {
  if (!startStr && !endStr) return "—";
  if (startStr && endStr) {
    try {
      const d1 = new Date(startStr).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
      return d1;
    } catch {
      return startStr;
    }
  }
  return startStr || endStr || "—";
}

function formatOrdinalDay(day: number): string {
  const mod100 = day % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${day}th`;
  switch (day % 10) {
    case 1:
      return `${day}st`;
    case 2:
      return `${day}nd`;
    case 3:
      return `${day}rd`;
    default:
      return `${day}th`;
  }
}

function formatDate(dateStr: string | null | undefined, includeYear = false): string {
  if (!dateStr) return "—";
  try {
    const d = new Date(dateStr);
    return d.toLocaleDateString("en-IN", includeYear ? { day: "2-digit", month: "short", year: "numeric" } : { day: "2-digit", month: "short" });
  } catch {
    return dateStr;
  }
}

function formatAccountType(type: string): string {
  switch (type) {
    case "BANK":
      return "Bank";
    case "CREDIT_CARD":
      return "Credit Card";
    case "WALLET":
      return "Wallet";
    case "CASH":
      return "Cash";
    case "INVESTMENT":
      return "Investment";
    case "LOAN":
      return "Loan";
    default:
      return type ? type.charAt(0).toUpperCase() + type.slice(1).toLowerCase() : "Account";
  }
}

function formatMaskedNumber(val: string | null | undefined): string {
  if (!val) return "—";
  return val.replace(/[*X]+/g, "••••");
}

function getStatusBadge(status: string) {
  switch (status) {
    case "READY_FOR_EXTRACTION":
    case "UNLOCKED":
      return <Badge variant="credit" icon={<IconCheck size={11} />}>Ready</Badge>;
    case "PASSWORD_REQUIRED":
      return <Badge variant="warn" icon={<IconLock size={11} />}>Locked</Badge>;
    case "PASSWORD_FAILED":
      return <Badge variant="danger" icon={<IconAlertTriangle size={11} />}>Review</Badge>;
    default:
      return <Badge variant="neutral">{status}</Badge>;
  }
}

function CreditCardAccountItem({
  account,
  statementRefreshKey,
  onEdit,
  onDelete,
  onOpenStatementDetail,
  onOpenPasswordProfile,
  onOpenUploadStatement,
}: {
  account: Account;
  statementRefreshKey: number;
  onEdit: () => void;
  onDelete: () => void;
  onOpenStatementDetail: (stmt: CreditCardStatement) => void;
  onOpenPasswordProfile: (acc: Account) => void;
  onOpenUploadStatement: (acc: Account) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<"overview" | "statements">("overview");
  const [statements, setStatements] = useState<CreditCardStatement[]>([]);
  const [loadingStatements, setLoadingStatements] = useState(false);
  const [stmtSortField, setStmtSortField] = useState<"period" | "date" | "received">("received");
  const [stmtSortDir, setStmtSortDir] = useState<"asc" | "desc">("desc");

  const handleStmtSort = (field: "period" | "date" | "received") => {
    if (stmtSortField === field) {
      setStmtSortDir(stmtSortDir === "asc" ? "desc" : "asc");
    } else {
      setStmtSortField(field);
      setStmtSortDir("desc");
    }
  };

  const sortedStatements = [...statements].sort((a, b) => {
    let cmp = 0;
    if (stmtSortField === "received") {
      const recA = a.email_received_at || a.discovered_at || a.created_at || "";
      const recB = b.email_received_at || b.discovered_at || b.created_at || "";
      cmp = recA.localeCompare(recB);
    } else if (stmtSortField === "period") {
      const dateA = a.statement_period_start || a.statement_period_end || "";
      const dateB = b.statement_period_start || b.statement_period_end || "";
      cmp = dateA.localeCompare(dateB);
    } else if (stmtSortField === "date") {
      const dateA = a.statement_date || "";
      const dateB = b.statement_date || "";
      cmp = dateA.localeCompare(dateB);
    }
    return stmtSortDir === "asc" ? cmp : -cmp;
  });

  const loadStatements = useCallback(async () => {
    setLoadingStatements(true);
    try {
      const res = await api.accountStatements(account.id);
      setStatements(res.statements);
    } catch {
      // ignore
    } finally {
      setLoadingStatements(false);
    }
  }, [account.id]);

  useEffect(() => {
    if (expanded && activeTab === "statements") {
      loadStatements();
    }
  }, [expanded, activeTab, loadStatements, statementRefreshKey]);

  const maskedCard = account.card_last4
    ? `•••• ${account.card_last4}`
    : (account.account_number_masked ? formatMaskedNumber(account.account_number_masked) : null);

  return (
    <div
      style={{
        background: "var(--surface)",
        border: "1px solid var(--line)",
        borderRadius: "var(--radius-md)",
        marginBottom: 12,
        overflow: "hidden",
      }}
    >
      {/* Account Header Row (Fully Clickable for progressive disclosure) */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "14px 18px",
          gap: 12,
          flexWrap: "wrap",
          cursor: "pointer",
          userSelect: "none",
        }}
        onClick={() => setExpanded(!expanded)}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 12, minWidth: 200, flex: 1 }}>
          <div
            style={{
              width: 28,
              height: 28,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: "var(--ink-muted)",
              flexShrink: 0,
            }}
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              style={{
                transform: expanded ? "rotate(90deg)" : "rotate(0deg)",
                transition: "transform 0.15s ease",
              }}
            >
              <polyline points="9 18 15 12 9 6" />
            </svg>
          </div>
          <AccountBadge
            accountName={account.name}
            accountType={account.account_type}
            cardLast4={account.card_last4}
            accountNumberMasked={account.account_number_masked}
            logoSize={28}
          />
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          {/* Outstanding Amount (Links to Transactions) */}
          <Link
            to={`/transactions?account=${encodeURIComponent(account.name)}`}
            onClick={(e) => e.stopPropagation()}
            style={{ textAlign: "right", textDecoration: "none", color: "inherit" }}
            title={`View transactions for ${account.name}`}
          >
            <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em", fontWeight: 600 }}>
              OUTSTANDING
            </div>
            <div className="tx-amount debit" style={{ fontWeight: 700, fontSize: "1.08rem" }}>
              {formatMoney(account.balance, account.currency)}
            </div>
          </Link>

          {/* Edit / Delete actions */}
          <div style={{ display: "flex", gap: 6 }} onClick={(e) => e.stopPropagation()}>
            <button
              className="icon-action"
              type="button"
              title="Edit Account"
              aria-label={`Edit ${account.name}`}
              onClick={onEdit}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>
            </button>
            <button
              className="icon-action danger"
              type="button"
              title="Delete Account"
              aria-label={`Delete ${account.name}`}
              onClick={onDelete}
              style={{ color: "var(--danger)" }}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>
            </button>
          </div>
        </div>
      </div>

      {/* Tabs navigation row */}
      <div
        style={{
          display: "flex",
          borderTop: "1px solid var(--line)",
          background: "rgba(0, 0, 0, 0.02)",
          padding: "0 18px",
          gap: 8,
        }}
      >
        <button
          type="button"
          onClick={() => {
            setActiveTab("overview");
            setExpanded(true);
          }}
          style={{
            padding: "8px 14px",
            border: "none",
            borderBottom: activeTab === "overview" && expanded ? "2px solid var(--accent)" : "2px solid transparent",
            background: "none",
            fontSize: "0.82rem",
            fontWeight: activeTab === "overview" && expanded ? 600 : 400,
            color: activeTab === "overview" && expanded ? "var(--accent)" : "var(--ink-muted)",
            cursor: "pointer",
          }}
        >
          Overview
        </button>
        <button
          type="button"
          onClick={() => {
            setActiveTab("statements");
            setExpanded(true);
          }}
          style={{
            padding: "8px 14px",
            border: "none",
            borderBottom: activeTab === "statements" && expanded ? "2px solid var(--accent)" : "2px solid transparent",
            background: "none",
            fontSize: "0.82rem",
            fontWeight: activeTab === "statements" && expanded ? 600 : 400,
            color: activeTab === "statements" && expanded ? "var(--accent)" : "var(--ink-muted)",
            cursor: "pointer",
          }}
        >
          Statements {statements.length > 0 ? `(${statements.length})` : ""}
        </button>
      </div>

      {/* Expanded Tab Content */}
      {expanded && (
        <div style={{ padding: "14px 16px", borderTop: "1px solid var(--line)" }}>
          {activeTab === "overview" ? (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 14 }}>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Outstanding Balance</div>
                <div className="tx-amount debit" style={{ fontSize: "1.05rem", fontWeight: 700, marginTop: 3 }}>
                  {formatMoney(account.balance, account.currency)}
                </div>
              </div>
              {account.statement_due !== undefined && account.statement_due !== null && (
                <div>
                  <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Last Statement Due</div>
                  <div style={{ fontSize: "0.95rem", fontWeight: 600, marginTop: 3, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                    <span>{formatMoney(account.statement_due, account.currency)}</span>
                    {account.statement_payment_status && (
                      <span
                        className={`badge ${
                          account.statement_payment_status === "PAID"
                            ? "badge-success"
                            : account.statement_payment_status === "PARTIAL"
                            ? "badge-warning"
                            : account.statement_payment_status === "UNPAID"
                            ? "badge-danger"
                            : ""
                        }`}
                        style={{ fontSize: "0.68rem", padding: "1px 6px" }}
                      >
                        {account.statement_payment_status}
                      </span>
                    )}
                  </div>
                </div>
              )}
              {account.unbilled_spend !== undefined && account.unbilled_spend !== null && (
                <div>
                  <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Unbilled Spend</div>
                  <div style={{ fontSize: "0.95rem", fontWeight: 600, marginTop: 3 }}>
                    {formatMoney(account.unbilled_spend, account.currency)}
                  </div>
                </div>
              )}
              {account.cycle_spend !== undefined && account.cycle_spend !== null && (
                <div>
                  <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Current Cycle Spend</div>
                  <div style={{ fontSize: "0.95rem", fontWeight: 600, marginTop: 3 }}>
                    {formatMoney(account.cycle_spend, account.currency)}
                  </div>
                  {account.cycle_start && account.cycle_end && (
                    <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", marginTop: 2 }}>
                      {formatDate(account.cycle_start)} – {formatDate(account.cycle_end)}
                      {account.cycle_tx_count != null ? ` · ${account.cycle_tx_count} txn${account.cycle_tx_count === 1 ? "" : "s"}` : ""}
                      {!account.cycle_configured ? " (month)" : ""}
                    </div>
                  )}
                </div>
              )}
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Credit Limit</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 600, marginTop: 3 }}>
                  {account.credit_limit ? formatMoney(account.credit_limit, account.currency) : "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Available Credit</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 600, marginTop: 3, color: "var(--credit)" }}>
                  {account.credit_limit ? formatMoney(Math.max(0, account.credit_limit - account.balance), account.currency) : "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Billing Cycle</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 500, marginTop: 3 }}>
                  {account.billing_cycle_start_day && account.billing_cycle_end_day
                    ? `${formatOrdinalDay(account.billing_cycle_start_day)} – ${formatOrdinalDay(account.billing_cycle_end_day)}`
                    : "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Statement Release</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 500, marginTop: 3 }}>
                  {account.statement_release_day ? `${formatOrdinalDay(account.statement_release_day)} of month` : "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Payment Due Day</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 500, marginTop: 3 }}>
                  {account.payment_due_day ? `${formatOrdinalDay(account.payment_due_day)} of month` : "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Last Payment Date</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 500, marginTop: 3 }}>
                  {account.last_payment_date ? formatDate(account.last_payment_date, true) : "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Card Number</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 500, marginTop: 3, fontFamily: "var(--font-mono, monospace)" }}>
                  {maskedCard || "—"}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Account Type</div>
                <div style={{ fontSize: "0.95rem", fontWeight: 500, marginTop: 3 }}>
                  {formatAccountType(account.account_type)}
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "flex-end" }}>
                <Link
                  to={`/transactions?account=${encodeURIComponent(account.name)}`}
                  className="btn quiet"
                  style={{ fontSize: "0.82rem", display: "inline-flex", alignItems: "center", gap: 5 }}
                >
                  <span>View Transactions</span>
                  <span>→</span>
                </Link>
              </div>
            </div>
          ) : (
            <div>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  marginBottom: 12,
                  flexWrap: "wrap",
                  gap: 8,
                }}
              >
                <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>Account & Card Statements</div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn quiet"
                    style={{ fontSize: "0.8rem", padding: "4px 10px" }}
                    onClick={() => onOpenPasswordProfile(account)}
                  >
                    ⚙ Password Profile
                  </button>
                  <button
                    type="button"
                    className="btn quiet"
                    style={{ fontSize: "0.8rem", padding: "4px 10px" }}
                    onClick={() => onOpenUploadStatement(account)}
                  >
                    + Upload Statement
                  </button>
                </div>
              </div>

              {loadingStatements ? (
                <div style={{ padding: "8px 4px", display: "flex", flexDirection: "column", gap: 10 }} aria-hidden="true">
                  {Array.from({ length: 3 }).map((_, idx) => (
                    <div
                      key={idx}
                      style={{
                        display: "grid",
                        gridTemplateColumns: "1.4fr 1fr 1fr 90px 80px 64px",
                        alignItems: "center",
                        gap: 10,
                        padding: "8px 6px",
                        borderBottom: "1px solid var(--line)",
                      }}
                    >
                      <span className="skeleton-box" style={{ width: "80%", height: 12 }} />
                      <span className="skeleton-box" style={{ width: "75%", height: 12 }} />
                      <span className="skeleton-box" style={{ width: "75%", height: 12 }} />
                      <span className="skeleton-box" style={{ width: 68, height: 13, justifySelf: "end" }} />
                      <span className="skeleton-box" style={{ width: 64, height: 18, borderRadius: 9999 }} />
                      <span className="skeleton-box" style={{ width: 48, height: 16, justifySelf: "end" }} />
                    </div>
                  ))}
                </div>
              ) : statements.length > 0 ? (
                <>
                  {/* Desktop Statements Table with internal scrolling */}
                  <div className="tx-table-desktop table-scroll-container table-scroll-compact">
                    <table style={{ width: "100%", fontSize: "0.85rem" }}>
                      <thead>
                        <tr style={{ borderBottom: "1px solid var(--line)" }}>
                          <th
                            style={{ textAlign: "left", padding: "8px 6px", cursor: "pointer", userSelect: "none" }}
                            onClick={() => handleStmtSort("period")}
                            title="Sort by Period"
                          >
                            <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <span>Period</span>
                              <span style={{ fontSize: "0.72rem", opacity: stmtSortField === "period" ? 1 : 0.3 }}>
                                {stmtSortField === "period" ? (stmtSortDir === "asc" ? "▲" : "▼") : "⇅"}
                              </span>
                            </div>
                          </th>
                          <th
                            style={{ textAlign: "left", padding: "8px 6px", cursor: "pointer", userSelect: "none" }}
                            onClick={() => handleStmtSort("date")}
                            title="Sort by Statement Date"
                          >
                            <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <span>Statement Date</span>
                              <span style={{ fontSize: "0.72rem", opacity: stmtSortField === "date" ? 1 : 0.3 }}>
                                {stmtSortField === "date" ? (stmtSortDir === "asc" ? "▲" : "▼") : "⇅"}
                              </span>
                            </div>
                          </th>
                          <th
                            style={{ textAlign: "left", padding: "8px 6px", cursor: "pointer", userSelect: "none" }}
                            onClick={() => handleStmtSort("received")}
                            title="Sort by Date Statement Email Was Received"
                          >
                            <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <span>Received On</span>
                              <span style={{ fontSize: "0.72rem", opacity: stmtSortField === "received" ? 1 : 0.3 }}>
                                {stmtSortField === "received" ? (stmtSortDir === "asc" ? "▲" : "▼") : "⇅"}
                              </span>
                            </div>
                          </th>
                          <th style={{ textAlign: "right", padding: "8px 6px" }}>Due / Payment</th>
                          <th style={{ textAlign: "left", padding: "8px 6px" }}>Status</th>
                          <th style={{ textAlign: "right", padding: "8px 6px" }}>Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {sortedStatements.map((stmt) => {
                          const dueAmt = stmt.summary?.total_due ?? stmt.total_amount_due ?? null;
                          const matched = stmt.matched_payments || [];
                          return (
                          <tr
                            key={stmt.id}
                            style={{ borderBottom: "1px solid var(--line)", cursor: "pointer" }}
                            onClick={() => onOpenStatementDetail(stmt)}
                          >
                            <td style={{ padding: "10px 6px", fontWeight: 500 }}>
                              {formatPeriod(stmt.statement_period_start, stmt.statement_period_end)}
                            </td>
                            <td style={{ padding: "10px 6px", color: "var(--ink-muted)" }}>
                              {formatDate(stmt.statement_date)}
                            </td>
                            <td style={{ padding: "10px 6px", color: "var(--ink-muted)", fontSize: "0.82rem" }}>
                              {formatDate(stmt.email_received_at || stmt.discovered_at)}
                            </td>
                            <td style={{ padding: "10px 6px", textAlign: "right" }}>
                              {dueAmt !== null ? (
                                <div>
                                  <div style={{ fontWeight: 600 }}>{formatMoney(dueAmt, account.currency)}</div>
                                  {stmt.payment_status && (
                                    <div style={{ fontSize: "0.74rem", marginTop: 2, color: stmt.payment_status === "PAID" ? "var(--credit)" : stmt.payment_status === "UNPAID" ? "var(--danger)" : "var(--ink-muted)" }}>
                                      {stmt.payment_status === "PAID"
                                        ? `Paid${matched[0] ? ` (${formatDate(matched[0].transaction_date)})` : ""}`
                                        : stmt.payment_status === "PARTIAL"
                                        ? `Paid ${formatMoney(stmt.paid_amount || 0, account.currency)}`
                                        : stmt.payment_status === "NO_DUE"
                                        ? "No due"
                                        : "Unpaid"}
                                    </div>
                                  )}
                                </div>
                              ) : (
                                <span style={{ color: "var(--ink-muted)" }}>—</span>
                              )}
                            </td>
                            <td style={{ padding: "10px 6px" }}>
                              {getStatusBadge(stmt.status)}
                            </td>
                            <td style={{ padding: "10px 6px", textAlign: "right" }} onClick={(e) => e.stopPropagation()}>
                              <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                                <a
                                  href={api.statementOriginalUrl(stmt.id, false)}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="btn quiet"
                                  style={{ fontSize: "0.76rem", padding: "3px 8px" }}
                                >
                                  Original
                                </a>
                                {stmt.has_unlocked_file ? (
                                  <a
                                    href={api.statementUnlockedUrl(stmt.id, false)}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="btn quiet"
                                    style={{ fontSize: "0.76rem", padding: "3px 8px" }}
                                  >
                                    Unlocked
                                  </a>
                                ) : (
                                  <button
                                    type="button"
                                    className="btn primary"
                                    style={{ fontSize: "0.76rem", padding: "3px 8px" }}
                                    onClick={() => onOpenStatementDetail(stmt)}
                                  >
                                    Unlock
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {/* Mobile Statements Cards */}
                  <div className="tx-cards-mobile" style={{ marginTop: 8 }}>
                    {sortedStatements.map((stmt) => (
                      <article
                        key={stmt.id}
                        className="tx-card"
                        style={{ cursor: "pointer", padding: "10px 12px" }}
                        onClick={() => onOpenStatementDetail(stmt)}
                      >
                        <div className="tx-card-header" style={{ alignItems: "flex-start", gap: 8 }}>
                          <div>
                            <div style={{ fontWeight: 600, fontSize: "0.88rem" }}>
                              {formatPeriod(stmt.statement_period_start, stmt.statement_period_end)}
                            </div>
                            <div style={{ fontSize: "0.76rem", color: "var(--ink-muted)", marginTop: 2 }}>
                              Date: {formatDate(stmt.statement_date)} · Rcvd: {formatDate(stmt.email_received_at || stmt.discovered_at)}
                            </div>
                          </div>
                          <div>
                            {getStatusBadge(stmt.status)}
                          </div>
                        </div>
                        <div className="tx-card-footer" style={{ borderTop: "1px solid var(--line)", paddingTop: 8, marginTop: 8, display: "flex", justifyContent: "flex-end", gap: 6 }} onClick={(e) => e.stopPropagation()}>
                          <a
                            href={api.statementOriginalUrl(stmt.id, false)}
                            target="_blank"
                            rel="noreferrer"
                            className="btn quiet"
                            style={{ fontSize: "0.78rem", padding: "4px 10px" }}
                          >
                            Original
                          </a>
                          {stmt.has_unlocked_file ? (
                            <a
                              href={api.statementUnlockedUrl(stmt.id, false)}
                              target="_blank"
                              rel="noreferrer"
                              className="btn quiet"
                              style={{ fontSize: "0.78rem", padding: "4px 10px" }}
                            >
                              Unlocked
                            </a>
                          ) : (
                            <button
                              type="button"
                              className="btn primary"
                              style={{ fontSize: "0.78rem", padding: "4px 10px" }}
                              onClick={() => onOpenStatementDetail(stmt)}
                            >
                              Unlock
                            </button>
                          )}
                        </div>
                      </article>
                    ))}
                  </div>
                </>
              ) : (
                <div className="empty" style={{ padding: 20 }}>
                  No statements discovered for this credit card yet.
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function AccountsPage() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [validHandles, setValidHandles] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  // Account editing modal
  const [modalOpen, setModalOpen] = useState(false);
  const [editingAccount, setEditingAccount] = useState<Partial<Account> | null>(null);
  const [deleteTargetAccount, setDeleteTargetAccount] = useState<Account | null>(null);

  // Statement & Password modals
  const [selectedStatement, setSelectedStatement] = useState<CreditCardStatement | null>(null);
  const [statementDetailOpen, setStatementDetailOpen] = useState(false);
  const [passwordProfileAccount, setPasswordProfileAccount] = useState<Account | null>(null);
  const [passwordProfileOpen, setPasswordProfileOpen] = useState(false);
  const [uploadAccount, setUploadAccount] = useState<Account | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [statementRefreshKey, setStatementRefreshKey] = useState(0);
  const [syncingCards, setSyncingCards] = useState(false);

  const { showToast } = useToast();

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const accRes = await api.accounts();
      setAccounts(accRes.accounts);
    } catch (err: any) {
      showToast(err.message, "error");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    void loadData();
    api
      .system()
      .then((sysRes) => {
        if (sysRes.app?.upi_handles) {
          setValidHandles(sysRes.app.upi_handles);
        }
      })
      .catch(() => {
        // UPI handle hints are non-blocking for initial accounts render.
      });
  }, [loadData]);

  const handleSave = async (data: Partial<Account>) => {
    try {
      if (data.id) {
        await api.updateAccount(data.id, data);
        showToast("Account updated successfully", "success");
      } else {
        await api.createAccount(data);
        showToast("Account created successfully", "success");
      }
      setModalOpen(false);
      loadData();
    } catch (err: any) {
      showToast(err.message, "error");
    }
  };

  const performDelete = async (id: string) => {
    try {
      await api.deleteAccount(id);
      showToast("Account deleted", "success");
      loadData();
    } catch (err: any) {
      showToast(err.message, "error");
    }
  };

  const handleSyncCardCycles = async () => {
    setSyncingCards(true);
    try {
      const res = await api.reconcileCreditCards();
      await loadData();
      setStatementRefreshKey((k) => k + 1);
      showToast(
        res.core_records_updated > 0
          ? `Synced ${res.core_records_updated} card record(s) from statements & payments`
          : "All credit card records are up to date",
        "success"
      );
    } catch (err: any) {
      showToast(err.message || "Failed to sync credit card records", "error");
    } finally {
      setSyncingCards(false);
    }
  };

  const isInitialLoading = loading && accounts.length === 0;
  const activeAccounts = accounts.filter(a => a.status !== "closed");
  const closedAccounts = accounts.filter(a => a.status === "closed");
  const assets = activeAccounts.filter(a => a.is_asset);
  const liabilities = activeAccounts.filter(a => a.is_liability);

  const totalAssetBalance = assets.reduce((sum, a) => sum + (a.balance || 0), 0);
  const totalLiabilityBalance = liabilities.reduce((sum, a) => sum + (a.balance || 0), 0);

  return (
    <div className="accounts-page-container" style={{ width: "100%", animation: "rise 0.3s ease both" }}>
      <div className="subpage-pill-strip" role="navigation" aria-label="Bank views">
        <NavLink to="/accounts" className="subpage-pill-link">
          Accounts
        </NavLink>
        <NavLink to="/statements" className="subpage-pill-link">
          Statements Vault
        </NavLink>
      </div>

      <PageHeader
        title="Accounts"
        subtitle={
          <>
            Manage your bank accounts, credit cards, and wallets.
            <span style={{ opacity: 0.4, margin: "0 6px" }}>·</span>
            <span style={{ color: "var(--ink-muted)" }}>
              {isInitialLoading
                ? "Loading balances & cards…"
                : `${assets.length} ${assets.length === 1 ? "asset account" : "asset accounts"} · ${liabilities.length} credit ${liabilities.length === 1 ? "card" : "cards"}${closedAccounts.length > 0 ? ` · ${closedAccounts.length} closed` : ""}`}
            </span>
          </>
        }
        actions={
          <>
            <Link
              to="/statements"
              className="btn quiet"
              style={{
                height: 38,
                minHeight: 38,
                padding: "0 14px",
                borderRadius: "var(--radius-md)",
                fontSize: "0.85rem",
                fontWeight: 600,
                border: "1px solid var(--line)",
                background: "var(--surface)",
                color: "var(--ink-muted)",
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                textDecoration: "none",
                boxSizing: "border-box",
              }}
            >
              <span>Statements Vault</span>
              <span>→</span>
            </Link>
            <button
              className="btn primary"
              type="button"
              style={{
                height: 38,
                minHeight: 38,
                padding: "0 14px",
                borderRadius: "var(--radius-md)",
                fontSize: "0.85rem",
                fontWeight: 600,
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                boxSizing: "border-box",
              }}
              onClick={() => {
                setEditingAccount(null);
                setModalOpen(true);
              }}
            >
              Add Account
            </button>
          </>
        }
      />

      {isInitialLoading ? (
        <AccountsSkeleton />
      ) : (
      <>
      {/* Financial Position Metric Grid */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
          gap: 16,
          marginBottom: 24,
        }}
      >
        <MetricCard
          label="Total Asset Balance"
          value={formatMoney(totalAssetBalance)}
          hint={`${assets.length} active asset accounts`}
          valueColor="var(--accent-teal)"
        />
        <MetricCard
          label="Credit Liabilities"
          value={formatMoney(totalLiabilityBalance)}
          hint={`${liabilities.length} credit obligations`}
          valueColor="var(--accent-orange)"
        />
        <MetricCard
          label="Net Liquid Position"
          value={formatMoney(totalAssetBalance - totalLiabilityBalance)}
          hint="Liquid assets minus credit obligations"
          valueColor={totalAssetBalance - totalLiabilityBalance >= 0 ? "var(--accent-teal)" : "var(--accent-orange)"}
          variant="hero"
        />
      </div>

      {/* Assets Section */}
      <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 24 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14, flexWrap: "wrap", gap: 8 }}>
          <div>
            <h2 className="card-title">Bank Accounts & Assets</h2>
            <div className="card-subtitle">
              {assets.length} {assets.length === 1 ? "account" : "accounts"}
            </div>
          </div>
          <div style={{ textAlign: "right" }}>
            <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em", fontWeight: 600 }}>Total Balance</div>
            <div className={`tx-amount ${totalAssetBalance >= 0 ? "credit" : "debit"}`} style={{ fontWeight: 700, fontSize: "1.15rem" }}>
              {formatMoney(totalAssetBalance)}
            </div>
          </div>
        </div>

        {/* Desktop Table View (>= 768px) with internal scrolling and sticky headers */}
        <SurfaceCard padding="none" style={{ overflow: "hidden" }}>
        <div className="tx-table-desktop table-scroll-container table-scroll-with-metrics">
          <table>
            <thead>
              <tr>
                <th>Account</th>
                <th>Type</th>
                <th>Identifier</th>
                <th className="num">Current Balance</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {assets.map(a => {
                const maskedNum = a.account_number_masked ? formatMaskedNumber(a.account_number_masked) : null;
                const upiList = a.upi_identifier_masked ? a.upi_identifier_masked.split(",").map(s => s.trim()).filter(Boolean) : [];

                return (
                  <tr key={a.id}>
                    <td style={{ fontWeight: 600 }}>
                      <Link
                        to={`/transactions?account=${encodeURIComponent(a.name)}`}
                        style={{ textDecoration: "none", color: "inherit", display: "inline-flex", alignItems: "center", gap: 4 }}
                        title={`View transactions for ${a.name}`}
                      >
                        <AccountBadge
                          accountName={a.name}
                          accountType={a.account_type}
                          accountNumberMasked={a.account_number_masked}
                          cardLast4={a.card_last4}
                          logoSize={22}
                          showIdentifiers={false}
                        />
                        <span style={{ fontSize: "0.75rem", opacity: 0.5 }}>↗</span>
                      </Link>
                    </td>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <span className="badge" style={{ fontWeight: 500, textTransform: "none", fontSize: "0.78rem" }}>
                          {formatAccountType(a.account_type)}
                        </span>
                        {(a.resolved_cash_role || a.cash_role) === "savings" && (
                          <span
                            className="badge"
                            style={{
                              fontWeight: 600,
                              textTransform: "none",
                              fontSize: "0.72rem",
                              background: "var(--credit-soft)",
                              color: "var(--credit)",
                              borderColor: "rgba(22, 163, 74, 0.24)",
                            }}
                          >
                            Savings Reserve
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                        <span style={{ fontFamily: "var(--font-mono, monospace)", fontSize: "0.84rem", color: "var(--ink)" }}>
                          {maskedNum || "—"}
                        </span>
                        {upiList.length > 0 && (
                          <span style={{ color: "var(--ink-muted)", fontSize: "0.76rem" }}>
                            {upiList.join(" · ")}
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="num">
                      <Link
                        to={`/transactions?account=${encodeURIComponent(a.name)}`}
                        style={{ textDecoration: "none" }}
                        title={`View transactions for ${a.name}`}
                      >
                        <span className={`tx-amount ${a.balance >= 0 ? "credit" : "debit"}`} style={{ fontWeight: 600 }}>
                          {formatMoney(a.balance, a.currency)}
                        </span>
                      </Link>
                    </td>
                    <td className="row-actions">
                      <button className="icon-action" type="button" title="Edit Account" aria-label={`Edit ${a.name}`} onClick={() => { setEditingAccount(a); setModalOpen(true); }}>
                        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>
                      </button>
                      <button className="icon-action danger" type="button" title="Delete Account" aria-label={`Delete ${a.name}`} onClick={() => setDeleteTargetAccount(a)} style={{ color: "var(--danger)" }}>
                        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>
                      </button>
                    </td>
                  </tr>
                );
              })}
              {assets.length === 0 && <tr><td colSpan={5} className="empty">No assets recorded.</td></tr>}
            </tbody>
          </table>
        </div>

        {/* Mobile Card Layout (< 768px) */}
        <div className="tx-cards-mobile" style={{ marginTop: 0 }}>
          {assets.map(a => {
            const maskedNum = a.account_number_masked ? formatMaskedNumber(a.account_number_masked) : null;
            const upiList = a.upi_identifier_masked ? a.upi_identifier_masked.split(",").map(s => s.trim()).filter(Boolean) : [];

            return (
              <article key={a.id} className="tx-card">
                <div className="tx-card-header">
                  <div>
                    <Link
                      to={`/transactions?account=${encodeURIComponent(a.name)}`}
                      style={{ textDecoration: "none", color: "inherit" }}
                    >
                      <AccountBadge
                        accountName={a.name}
                        accountType={a.account_type}
                        accountNumberMasked={a.account_number_masked}
                        cardLast4={a.card_last4}
                        logoSize={24}
                        showIdentifiers={false}
                      />
                    </Link>
                    <div style={{ color: "var(--ink-muted)", fontSize: "0.78rem", marginTop: 4, display: "flex", flexWrap: "wrap", gap: "4px 8px" }}>
                      {maskedNum && <span style={{ fontFamily: "var(--font-mono, monospace)" }}>{maskedNum}</span>}
                      {upiList.map(u => <span key={u}>{u}</span>)}
                      {!maskedNum && upiList.length === 0 && <span>No identifiers</span>}
                    </div>
                  </div>
                  <Link
                    to={`/transactions?account=${encodeURIComponent(a.name)}`}
                    style={{ textDecoration: "none" }}
                  >
                    <div className={`tx-card-amount ${a.balance >= 0 ? "credit" : "debit"}`}>{formatMoney(a.balance, a.currency)}</div>
                  </Link>
                </div>
                <div className="tx-card-footer" style={{ borderTop: "1px solid var(--line)", paddingTop: 8 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                    <span className="badge" style={{ textTransform: "none", fontSize: "0.78rem" }}>
                      {formatAccountType(a.account_type)}
                    </span>
                    {(a.resolved_cash_role || a.cash_role) === "savings" && (
                      <span
                        className="badge"
                        style={{
                          textTransform: "none",
                          fontSize: "0.72rem",
                          fontWeight: 600,
                          background: "var(--credit-soft)",
                          color: "var(--credit)",
                        }}
                      >
                        Savings Reserve
                      </span>
                    )}
                  </div>
                  <div className="tx-card-actions">
                    <button className="btn quiet icon-btn" type="button" title="Edit Account" aria-label={`Edit ${a.name}`} onClick={() => { setEditingAccount(a); setModalOpen(true); }} style={{ width: 34, height: 34 }}>
                      <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>
                    </button>
                    <button className="btn quiet icon-btn" type="button" title="Delete Account" aria-label={`Delete ${a.name}`} onClick={() => setDeleteTargetAccount(a)} style={{ width: 34, height: 34, color: "var(--danger)" }}>
                      <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
          {assets.length === 0 && <div className="empty" style={{ padding: 16 }}>No assets recorded.</div>}
        </div>
        </SurfaceCard>
      </SurfaceCard>

      {/* Credit Cards & Liabilities Section (lazy-mounted when near viewport) */}
      <LazyVisibleSection fallback={<CreditCardsSectionSkeleton />} rootMargin="200px 0px">
      <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 24 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14, flexWrap: "wrap", gap: 8 }}>
          <div>
            <h2 className="card-title">Credit Cards & Liabilities</h2>
            <div className="card-subtitle">
              {liabilities.length} {liabilities.length === 1 ? "card" : "cards"}
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
            {liabilities.length > 0 && (
              <button
                type="button"
                className="btn quiet"
                onClick={handleSyncCardCycles}
                disabled={syncingCards}
                style={{
                  fontSize: "0.8rem",
                  padding: "5px 12px",
                  height: 32,
                  border: "1px solid var(--line)",
                  background: "var(--surface)",
                  borderRadius: "var(--radius-sm)",
                }}
                title="Populate billing cycles, statement release dates, and last payment dates from statements and reconciled payments"
              >
                {syncingCards ? "Syncing..." : "Sync Card Cycles"}
              </button>
            )}
            <div style={{ textAlign: "right" }}>
              <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em", fontWeight: 600 }}>Total Outstanding</div>
              <div className="tx-amount debit" style={{ fontWeight: 700, fontSize: "1.15rem" }}>
                {formatMoney(totalLiabilityBalance)}
              </div>
            </div>
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          {liabilities.map((acc) => (
            <CreditCardAccountItem
              key={acc.id}
              account={acc}
              statementRefreshKey={statementRefreshKey}
              onEdit={() => {
                setEditingAccount(acc);
                setModalOpen(true);
              }}
              onDelete={() => setDeleteTargetAccount(acc)}
              onOpenStatementDetail={(stmt) => {
                setSelectedStatement(stmt);
                setStatementDetailOpen(true);
              }}
              onOpenPasswordProfile={(a) => {
                setPasswordProfileAccount(a);
                setPasswordProfileOpen(true);
              }}
              onOpenUploadStatement={(a) => {
                setUploadAccount(a);
                setUploadOpen(true);
              }}
            />
          ))}
          {liabilities.length === 0 && (
            <EmptyState
              title="No Credit Cards"
              description="No liabilities or credit cards recorded."
            />
          )}
        </div>
      </SurfaceCard>
      </LazyVisibleSection>

      {closedAccounts.length > 0 && (
        <LazyVisibleSection fallback={<ClosedAccountsSectionSkeleton />} rootMargin="160px 0px">
        <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 24, opacity: 0.9 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14, flexWrap: "wrap", gap: 8 }}>
            <div>
              <h2 className="card-title">Closed Accounts</h2>
              <div className="card-subtitle">
                Historical transactions preserved; excluded from active balances and net worth.
              </div>
            </div>
            <span className="badge" style={{ fontWeight: 600, fontSize: "0.75rem", color: "var(--ink-muted)" }}>
              {closedAccounts.length} closed
            </span>
          </div>

          <SurfaceCard padding="none" style={{ overflow: "hidden" }}>
            <div className="tx-table-desktop">
              <table>
                <thead>
                  <tr>
                    <th>Account</th>
                    <th>Type</th>
                    <th>Identifier</th>
                    <th>Status</th>
                    <th className="num">Last Ledger Balance</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {closedAccounts.map(a => {
                    const maskedNum = a.account_number_masked ? formatMaskedNumber(a.account_number_masked) : null;
                    return (
                      <tr key={a.id}>
                        <td style={{ fontWeight: 600 }}>
                          <Link
                            to={`/transactions?account=${encodeURIComponent(a.name)}`}
                            style={{ textDecoration: "none", color: "inherit", display: "inline-flex", alignItems: "center", gap: 4 }}
                            title={`View historical transactions for ${a.name}`}
                          >
                            <AccountBadge
                              accountName={a.name}
                              accountType={a.account_type}
                              accountNumberMasked={a.account_number_masked}
                              cardLast4={a.card_last4}
                              logoSize={22}
                              showIdentifiers={false}
                            />
                            <span style={{ fontSize: "0.75rem", opacity: 0.5 }}>↗</span>
                          </Link>
                        </td>
                        <td>
                          <span className="badge" style={{ fontWeight: 500, textTransform: "none", fontSize: "0.78rem" }}>
                            {formatAccountType(a.account_type)}
                          </span>
                        </td>
                        <td>
                          <span style={{ fontFamily: "var(--font-mono, monospace)", fontSize: "0.84rem", color: "var(--ink-muted)" }}>
                            {maskedNum || (a.card_last4 ? `•••• ${a.card_last4}` : "—")}
                          </span>
                        </td>
                        <td>
                          <span
                            className="badge"
                            style={{
                              fontWeight: 600,
                              fontSize: "0.74rem",
                              background: "var(--surface-muted)",
                              color: "var(--ink-muted)",
                              border: "1px solid var(--border)",
                            }}
                          >
                            Closed
                          </span>
                        </td>
                        <td className="num">
                          <span style={{ color: "var(--ink-muted)", fontWeight: 500 }}>
                            {formatMoney(a.balance, a.currency)}
                          </span>
                        </td>
                        <td className="row-actions">
                          <button
                            className="btn quiet"
                            type="button"
                            style={{ height: 28, padding: "0 10px", fontSize: "0.76rem" }}
                            onClick={() => void handleSave({ ...a, status: "active" })}
                            title={`Reopen ${a.name}`}
                          >
                            Reopen
                          </button>
                          <button className="icon-action" type="button" title="Edit Account" aria-label={`Edit ${a.name}`} onClick={() => { setEditingAccount(a); setModalOpen(true); }}>
                            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="tx-cards-mobile" style={{ marginTop: 0 }}>
              {closedAccounts.map(a => {
                const maskedNum = a.account_number_masked ? formatMaskedNumber(a.account_number_masked) : null;
                return (
                  <article key={a.id} className="tx-card">
                    <div className="tx-card-header">
                      <div>
                        <Link to={`/transactions?account=${encodeURIComponent(a.name)}`} style={{ textDecoration: "none", color: "inherit" }}>
                          <AccountBadge
                            accountName={a.name}
                            accountType={a.account_type}
                            accountNumberMasked={a.account_number_masked}
                            cardLast4={a.card_last4}
                            logoSize={22}
                            showIdentifiers={false}
                          />
                        </Link>
                        <div style={{ color: "var(--ink-muted)", fontSize: "0.78rem", marginTop: 4 }}>
                          {maskedNum || (a.card_last4 ? `•••• ${a.card_last4}` : "No identifiers")}
                        </div>
                      </div>
                      <span className="badge" style={{ fontSize: "0.72rem", color: "var(--ink-muted)" }}>Closed</span>
                    </div>
                    <div className="tx-card-footer" style={{ borderTop: "1px solid var(--line)", paddingTop: 8 }}>
                      <span style={{ color: "var(--ink-muted)", fontSize: "0.82rem" }}>{formatMoney(a.balance, a.currency)}</span>
                      <div className="tx-card-actions">
                        <button className="btn quiet" type="button" style={{ height: 30, padding: "0 10px", fontSize: "0.76rem" }} onClick={() => void handleSave({ ...a, status: "active" })}>
                          Reopen
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          </SurfaceCard>
        </SurfaceCard>
        </LazyVisibleSection>
      )}
      </>
      )}

      <AccountModal
        open={modalOpen}
        account={editingAccount}
        onClose={() => setModalOpen(false)}
        onSave={handleSave}
        showToast={showToast}
        validHandles={validHandles}
      />

      {/* Delete Account Safe Confirmation Modal */}
      {deleteTargetAccount && (
        <div className="modal-backdrop" role="presentation" onClick={() => setDeleteTargetAccount(null)}>
          <div
            className="modal-panel"
            role="dialog"
            aria-modal="true"
            style={{ width: "min(480px, 100%)", padding: 24, boxSizing: "border-box" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 12 }}>
              <div
                style={{
                  width: 40,
                  height: 40,
                  borderRadius: "50%",
                  background: "rgba(239, 68, 68, 0.12)",
                  color: "var(--danger)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>
              </div>
              <div>
                <h3 style={{ margin: 0, fontSize: "1.1rem" }}>Delete Account?</h3>
                <div style={{ color: "var(--ink-muted)", fontSize: "0.85rem", marginTop: 2 }}>{deleteTargetAccount.name}</div>
              </div>
            </div>
            <p style={{ fontSize: "0.88rem", color: "var(--ink)", lineHeight: 1.5, margin: "16px 0" }}>
              This will not delete existing imported transactions, but the account will no longer be available for new classifications and statements.
            </p>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
              <button type="button" className="btn quiet" onClick={() => setDeleteTargetAccount(null)}>
                Cancel
              </button>
              <button
                type="button"
                className="btn"
                style={{ background: "var(--danger)", color: "#fff", border: "none", padding: "6px 14px" }}
                onClick={() => {
                  const id = deleteTargetAccount.id;
                  setDeleteTargetAccount(null);
                  void performDelete(id);
                }}
              >
                Delete Account
              </button>
            </div>
          </div>
        </div>
      )}

      <Suspense fallback={null}>
        {statementDetailOpen && (
          <StatementDetailModal
            open={statementDetailOpen}
            statement={selectedStatement}
            onClose={() => setStatementDetailOpen(false)}
            onStatementUpdated={(updated) => {
              if (updated.status === "NOT_A_STATEMENT") {
                setSelectedStatement(null);
                setStatementRefreshKey((k) => k + 1);
                void loadData();
                return;
              }
              setSelectedStatement(updated);
              setStatementRefreshKey((k) => k + 1);
            }}
          />
        )}

        {passwordProfileOpen && (
          <PasswordProfileModal
            open={passwordProfileOpen}
            account={passwordProfileAccount}
            onClose={() => setPasswordProfileOpen(false)}
            onSaved={() => {
              showToast("Password profile updated", "success");
            }}
          />
        )}

        {uploadOpen && (
          <UploadStatementModal
            open={uploadOpen}
            accounts={accounts}
            defaultAccountId={uploadAccount?.id}
            onClose={() => setUploadOpen(false)}
            onUploaded={(stmt) => {
              setSelectedStatement(stmt);
              setStatementDetailOpen(true);
            }}
          />
        )}
      </Suspense>
    </div>
  );
}

