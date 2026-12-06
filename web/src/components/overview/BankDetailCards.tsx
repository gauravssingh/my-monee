import { Link } from "react-router-dom";
import type { Account } from "../../api";
import { formatMoney } from "../../format";
import { useToast } from "../../hooks/useToast";
import { getAccountBrandInfo } from "../../utils/accountDisplay";
import AccountBrandLogo from "../common/AccountBrandLogo";

interface BankDetailCardsProps {
  accounts: Account[];
  selectedIds: Set<string>;
  currency: string;
}

export default function BankDetailCards({
  accounts,
  selectedIds,
  currency,
}: BankDetailCardsProps) {
  const { showToast } = useToast();

  const displayAccounts = (() => {
    const activeAccounts = accounts.filter((a) => a.status !== "closed");
    const selected = activeAccounts.filter((a) => selectedIds.has(a.id));
    const pool = selected.length > 0 ? selected : activeAccounts;
    return [...pool]
      .sort((a, b) => {
        const aNonBank = a.account_type.toUpperCase() !== "BANK" ? 1 : 0;
        const bNonBank = b.account_type.toUpperCase() !== "BANK" ? 1 : 0;
        if (aNonBank !== bNonBank) return aNonBank - bNonBank;
        const aStub = /^\*+\d+/.test(a.name.trim()) ? 1 : 0;
        const bStub = /^\*+\d+/.test(b.name.trim()) ? 1 : 0;
        if (aStub !== bStub) return aStub - bStub;
        return Math.abs(b.balance || 0) - Math.abs(a.balance || 0);
      })
      .slice(0, 2);
  })();

  const copyValue = (label: string, val: string) => {
    if (!navigator.clipboard) return;
    navigator.clipboard
      .writeText(val)
      .then(() => showToast(`Copied ${label}`, "success"))
      .catch(() => {});
  };

  if (displayAccounts.length === 0) {
    return null;
  }

  return (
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

            <div style={{ display: "flex", gap: 8 }}>
              <Link
                to={`/transactions?account=${encodeURIComponent(acc.name)}`}
                className="bank-detail-cta"
              >
                View transactions
              </Link>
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
  );
}
