import { useMemo } from "react";
import { Link } from "react-router-dom";
import type { Account, CashflowRunway } from "../../api";
import { formatCompactMoney, formatMoney } from "../../format";
import { useToast } from "../../hooks/useToast";
import { getAccountBrandInfo } from "../../utils/accountDisplay";
import type { DerivedRunwayState } from "../../utils/cashflowRunway";
import AccountBrandLogo from "../common/AccountBrandLogo";

interface BankDetailCardsProps {
  accounts: Account[];
  selectedIds: Set<string>;
  onToggleAccount: (id: string) => void;
  currency: string;
  runway?: CashflowRunway | null;
  derivedRunway?: DerivedRunwayState | null;
  simulatedTransfer?: number;
  onSimulatedTransferChange?: (amount: number) => void;
  onUpdateCashRole?: (accountId: string, role: "operating" | "savings") => Promise<void> | void;
}

export default function BankDetailCards({
  accounts,
  selectedIds,
  onToggleAccount,
  currency,
  runway = null,
  derivedRunway = null,
  simulatedTransfer = 0,
  onSimulatedTransferChange,
  onUpdateCashRole,
}: BankDetailCardsProps) {
  const { showToast } = useToast();

  const { visibleAccounts, operatingAccounts, savingsAccounts, otherAssetAccounts } = useMemo(() => {
    const activeAccounts = accounts.filter((a) => a.status !== "closed");
    const assets = activeAccounts.filter((a) => a.is_asset && !a.is_liability);
    const pool = assets.length > 0 ? assets : activeAccounts;
    const sorted = [...pool].sort((a, b) => {
      const aNonBank = a.account_type.toUpperCase() !== "BANK" && a.account_type.toUpperCase() !== "SAVINGS" ? 1 : 0;
      const bNonBank = b.account_type.toUpperCase() !== "BANK" && b.account_type.toUpperCase() !== "SAVINGS" ? 1 : 0;
      if (aNonBank !== bNonBank) return aNonBank - bNonBank;
      const aStub = /^\*+\d+/.test(a.name.trim()) ? 1 : 0;
      const bStub = /^\*+\d+/.test(b.name.trim()) ? 1 : 0;
      if (aStub !== bStub) return aStub - bStub;
      return Math.abs(b.balance || 0) - Math.abs(a.balance || 0);
    });

    const op: Account[] = [];
    const sav: Account[] = [];
    const other: Account[] = [];
    for (const acc of sorted) {
      const role = acc.resolved_cash_role ?? acc.cash_role ?? (
        acc.account_type.toLowerCase() === "savings"
          ? "savings"
          : ["bank", "checking"].includes(acc.account_type.toLowerCase())
            ? "operating"
            : null
      );
      if (role === "operating") op.push(acc);
      else if (role === "savings") sav.push(acc);
      else other.push(acc);
    }

    return {
      visibleAccounts: sorted,
      operatingAccounts: op,
      savingsAccounts: sav,
      otherAssetAccounts: other,
    };
  }, [accounts]);

  const displayAccounts = (() => {
    const activeAccounts = accounts.filter((a) => a.status !== "closed");
    const selected = activeAccounts.filter((a) => selectedIds.has(a.id));
    const preferred = [...operatingAccounts, ...savingsAccounts];
    const pool = selected.length > 0 ? selected : (preferred.length > 0 ? preferred : visibleAccounts);
    return [...pool]
      .sort((a, b) => {
        const aRoleRank = (a.resolved_cash_role || a.cash_role) ? 0 : 1;
        const bRoleRank = (b.resolved_cash_role || b.cash_role) ? 0 : 1;
        if (aRoleRank !== bRoleRank) return aRoleRank - bRoleRank;
        return Math.abs(b.balance || 0) - Math.abs(a.balance || 0);
      })
      .slice(0, 2);
  })();

  const opTotal = derivedRunway
    ? derivedRunway.operatingCash
    : operatingAccounts.reduce((acc, a) => acc + (a.balance || 0), 0);
  const savBaseTotal = runway
    ? runway.balances.savings_reserve
    : savingsAccounts.reduce((acc, a) => acc + (a.balance || 0), 0);
  const savTotal = derivedRunway ? derivedRunway.savingsReserve : savBaseTotal;
  const combinedTotal = opTotal + savTotal;
  const quickTransferSteps = useMemo(() => {
    if (savBaseTotal <= 0) return [];
    const steps: Array<{ label: string; value: number }> = [{ label: "₹0 (Untouched)", value: 0 }];
    if (savBaseTotal >= 25000) steps.push({ label: "+₹25k", value: 25000 });
    if (savBaseTotal >= 50000) steps.push({ label: "+₹50k", value: 50000 });
    steps.push({ label: `All (${formatCompactMoney(savBaseTotal, currency)})`, value: Math.round(savBaseTotal) });
    return steps;
  }, [savBaseTotal, currency]);

  const copyValue = (label: string, val: string) => {
    if (!navigator.clipboard) return;
    navigator.clipboard
      .writeText(val)
      .then(() => showToast(`Copied ${label}`, "success"))
      .catch(() => {});
  };

  if (visibleAccounts.length === 0 && displayAccounts.length === 0) {
    return null;
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {visibleAccounts.length > 0 && (
        <section className="bank-accounts-bar" aria-label="Bank Liquidity Split">
          <div className="bank-accounts-bar-top">
            <span className="hero-col-eyebrow" style={{ gap: 8 }}>
              <span>Bank Liquidity Split</span>
              <span style={{ color: "var(--ink)", fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
                {formatMoney(combinedTotal, currency)} combined
              </span>
            </span>
            <Link to="/accounts" style={{ color: "var(--ink-muted)", fontSize: "var(--text-2xs)", fontWeight: 600, textDecoration: "none" }}>
              Manage Roles →
            </Link>
          </div>

          <div className="bank-liquidity-split-grid">
            {/* Operating Cash Bucket */}
            <div className="bank-role-bucket">
              <div className="bank-role-bucket-head">
                <span>Operating Cash (In Runway)</span>
                <span className="bank-role-chip navy">Operating</span>
              </div>
              <div className="bank-role-bucket-total">{formatMoney(opTotal, currency)}</div>
              {derivedRunway && (derivedRunway.auditBonusApplied > 0 || simulatedTransfer > 0) && (
                <div style={{ fontSize: "0.69rem", color: "var(--ink-secondary)" }}>
                  Includes{" "}
                  {[
                    derivedRunway.auditBonusApplied > 0
                      ? `+${formatCompactMoney(derivedRunway.auditBonusApplied, currency)} cheque preview`
                      : null,
                    simulatedTransfer > 0
                      ? `+${formatCompactMoney(simulatedTransfer, currency)} from Savings`
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" & ")}
                </div>
              )}
              <div className="bank-accounts-pills" style={{ marginTop: 4 }}>
                {operatingAccounts.length === 0 ? (
                  <span style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>No operating bank assigned</span>
                ) : (
                  operatingAccounts.map((acc) => {
                    const isSelected = selectedIds.has(acc.id);
                    const info = getAccountBrandInfo(acc.name, acc.account_type, acc.card_last4, acc.account_number_masked);
                    const label = info.brandName !== "Bank" ? info.brandName : acc.name;
                    return (
                      <button
                        key={acc.id}
                        type="button"
                        className={`bank-account-pill ${isSelected ? "selected" : ""}`}
                        onClick={() => onToggleAccount(acc.id)}
                        title={`Inspect ${acc.name} details`}
                      >
                        <span className="hero-bank-check" aria-hidden="true">✓</span>
                        <AccountBrandLogo brand={info.brand} size={16} />
                        <span className="bank-account-pill-name">{label}</span>
                        <span className="hero-bank-bal">{formatMoney(acc.balance, acc.currency || currency)}</span>
                      </button>
                    );
                  })
                )}
              </div>
            </div>

            {/* Savings Reserve Bucket */}
            <div className="bank-role-bucket savings">
              <div className="bank-role-bucket-head">
                <span>Savings Reserve (Kept Untouched)</span>
                <span className="bank-role-chip green">
                  {simulatedTransfer > 0 ? `−${formatCompactMoney(simulatedTransfer, currency)} sim` : "Untouched"}
                </span>
              </div>
              <div className="bank-role-bucket-total" style={{ color: "var(--credit)" }}>
                {formatMoney(savTotal, currency)}
              </div>
              <div className="bank-accounts-pills" style={{ marginTop: 4 }}>
                {savingsAccounts.length === 0 ? (
                  <span style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>
                    Tag any bank as Savings in{" "}
                    <Link to="/accounts" style={{ color: "var(--ink)", fontWeight: 600 }}>Accounts</Link>
                  </span>
                ) : (
                  savingsAccounts.map((acc) => {
                    const isSelected = selectedIds.has(acc.id);
                    const info = getAccountBrandInfo(acc.name, acc.account_type, acc.card_last4, acc.account_number_masked);
                    const label = info.brandName !== "Bank" ? info.brandName : acc.name;
                    return (
                      <button
                        key={acc.id}
                        type="button"
                        className={`bank-account-pill ${isSelected ? "selected" : ""}`}
                        onClick={() => onToggleAccount(acc.id)}
                        title={`Inspect ${acc.name} details`}
                      >
                        <span className="hero-bank-check" aria-hidden="true">✓</span>
                        <AccountBrandLogo brand={info.brand} size={16} />
                        <span className="bank-account-pill-name">{label}</span>
                        <span className="hero-bank-bal">{formatMoney(acc.balance, acc.currency || currency)}</span>
                      </button>
                    );
                  })
                )}
              </div>

              {onSimulatedTransferChange && quickTransferSteps.length > 0 && (
                <div className="bank-sim-transfer-row">
                  <span>Simulate transfer → Operating:</span>
                  <div className="hero-mode-pills">
                    {quickTransferSteps.map((st) => (
                      <button
                        key={st.label}
                        type="button"
                        className={`hero-mode-pill ${simulatedTransfer === st.value ? "active" : ""}`}
                        onClick={() => onSimulatedTransferChange(st.value)}
                      >
                        {st.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {otherAssetAccounts.length > 0 && (
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", paddingTop: 2 }}>
              <span style={{ fontSize: "0.68rem", fontWeight: 650, color: "var(--ink-muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>
                Wallets / Other:
              </span>
              {otherAssetAccounts.slice(0, 4).map((acc) => {
                const isSelected = selectedIds.has(acc.id);
                const info = getAccountBrandInfo(acc.name, acc.account_type, acc.card_last4, acc.account_number_masked);
                return (
                  <button
                    key={acc.id}
                    type="button"
                    className={`bank-account-pill compact ${isSelected ? "selected" : ""}`}
                    onClick={() => onToggleAccount(acc.id)}
                    title={`Toggle ${acc.name}`}
                  >
                    <AccountBrandLogo brand={info.brand} size={14} />
                    <span className="bank-account-pill-name">{acc.name}</span>
                    <span className="hero-bank-bal">{formatMoney(acc.balance, acc.currency || currency)}</span>
                  </button>
                );
              })}
            </div>
          )}
        </section>
      )}

      {displayAccounts.length > 0 && (
        <section className="bank-detail-grid" aria-label="Account Details">
      {displayAccounts.map((acc) => {
        const info = getAccountBrandInfo(acc.name, acc.account_type, acc.card_last4, acc.account_number_masked);
        const maskedNum = acc.account_number_masked
          ? acc.account_number_masked
          : acc.card_last4
            ? `•••• ${acc.card_last4}`
            : "Local ledger";
        const upiPrimary = acc.upi_identifier_masked ? acc.upi_identifier_masked.split(",")[0].trim() : null;

        return (
          <article key={acc.id} className="bank-detail-card">
            <div>
              <div className="bank-detail-header">
                <div className="bank-detail-title">
                  <AccountBrandLogo brand={info.brand} size={22} />
                  <span>{acc.name}</span>
                </div>
                <span
                  style={{
                    fontSize: "0.65rem",
                    fontWeight: 700,
                    textTransform: "uppercase",
                    letterSpacing: "0.05em",
                    padding: "2px 8px",
                    borderRadius: 6,
                    background: "var(--surface-subtle)",
                    color: "var(--ink-muted)",
                    border: "1px solid var(--border)",
                  }}
                >
                  {acc.account_type === "CREDIT_CARD" ? "Card" : acc.account_type.toLowerCase()}
                </span>
              </div>

              <div className="bank-detail-balance" style={{ marginTop: 12 }}>
                {formatMoney(acc.balance, acc.currency || currency)}
              </div>

              <div className="bank-detail-meta" style={{ marginTop: 14 }}>
                <div className="bank-meta-row">
                  <span className="bank-meta-label">Account Number</span>
                  <span className="bank-meta-val">
                    <span>{maskedNum}</span>
                    {maskedNum !== "Local ledger" && (
                      <button
                        type="button"
                        className="bank-copy-btn"
                        onClick={() => copyValue("account number", maskedNum)}
                        title="Copy account number"
                        aria-label="Copy account number"
                      >
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
                          <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
                        </svg>
                      </button>
                    )}
                  </span>
                </div>

                {upiPrimary ? (
                  <div className="bank-meta-row">
                    <span className="bank-meta-label">UPI Handle</span>
                    <span className="bank-meta-val">
                      <span style={{ maxWidth: 165, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {upiPrimary}
                      </span>
                      <button
                        type="button"
                        className="bank-copy-btn"
                        onClick={() => copyValue("UPI handle", upiPrimary)}
                        title="Copy UPI handle"
                        aria-label="Copy UPI handle"
                      >
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
                          <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
                        </svg>
                      </button>
                    </span>
                  </div>
                ) : acc.credit_limit ? (
                  <div className="bank-meta-row">
                    <span className="bank-meta-label">Credit Limit</span>
                    <span className="bank-meta-val">{formatMoney(acc.credit_limit, acc.currency || currency)}</span>
                  </div>
                ) : (
                  <div className="bank-meta-row">
                    <span className="bank-meta-label">Opening Balance</span>
                    <span className="bank-meta-val">{formatMoney(acc.opening_balance ?? 0, acc.currency || currency)}</span>
                  </div>
                )}

                <div className="bank-meta-row">
                  <span className="bank-meta-label">Currency</span>
                  <span className="bank-meta-val">{acc.currency || currency}</span>
                </div>
              </div>
            </div>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <Link
                to={`/transactions?account=${encodeURIComponent(acc.name)}`}
                className="bank-detail-cta"
              >
                View transactions
              </Link>
              {onUpdateCashRole && acc.is_asset && !acc.is_liability && ["BANK", "SAVINGS", "CHECKING"].includes(acc.account_type.toUpperCase()) && (
                <button
                  type="button"
                  className="bank-detail-cta"
                  style={{ flex: "0 0 auto", padding: "0 12px", cursor: "pointer" }}
                  onClick={() => {
                    const currRole = acc.resolved_cash_role ?? acc.cash_role ?? "operating";
                    const nextRole = currRole === "savings" ? "operating" : "savings";
                    onUpdateCashRole(acc.id, nextRole);
                  }}
                  title="Switch account between Operating Cash and Savings Reserve"
                >
                  {(acc.resolved_cash_role ?? acc.cash_role) === "savings" ? "Use as Operating" : "Mark as Savings"}
                </button>
              )}
              <Link
                to={`/statements?account_id=${encodeURIComponent(acc.id)}`}
                className="bank-detail-cta"
                style={{ width: 42, flexShrink: 0 }}
                title="View statements"
                aria-label={`View statements for ${acc.name}`}
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <polyline points="14 2 14 8 20 8" />
                </svg>
              </Link>
            </div>
          </article>
        );
      })}
        </section>
      )}
    </div>
  );
}
