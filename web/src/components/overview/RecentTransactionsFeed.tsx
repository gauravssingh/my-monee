import { Link } from "react-router-dom";
import type { Account, Transaction } from "../../api";
import { formatMoney } from "../../format";
import { getCategoryIcon } from "../../utils/categoryIcons";

interface RecentTransactionsFeedProps {
  transactions: Transaction[];
  accounts: Account[];
  loading: boolean;
  currency: string;
  typeFilter: "all" | "debit" | "credit" | "needs_review";
  accountFilter: string;
  onTypeFilterChange: (val: "all" | "debit" | "credit" | "needs_review") => void;
  onAccountFilterChange: (val: string) => void;
  onSelectTransaction: (tx: Transaction) => void;
  onTagTransaction: (tx: Transaction) => void;
}

function formatRelativeTime(dateStr: string | null): string {
  if (!dateStr) return "—";
  const dt = new Date(dateStr.includes("T") ? dateStr : `${dateStr}T00:00:00`);
  if (Number.isNaN(dt.getTime())) return dateStr;

  const now = new Date();
  const todayMid = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dtMid = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate()).getTime();
  const diffDays = Math.round((todayMid - dtMid) / 86400000);

  const hasTime = dateStr.includes("T") && !dateStr.endsWith("T00:00:00");
  const timePart = hasTime
    ? `, ${dt.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}`
    : "";

  if (diffDays === 0) return `Today${timePart}`;
  if (diffDays === 1) return `Yesterday${timePart}`;
  return dt.toLocaleDateString("en-IN", { month: "short", day: "numeric" });
}

export default function RecentTransactionsFeed({
  transactions,
  accounts,
  loading,
  currency,
  typeFilter,
  accountFilter,
  onTypeFilterChange,
  onAccountFilterChange,
  onSelectTransaction,
  onTagTransaction,
}: RecentTransactionsFeedProps) {
  return (
    <aside className="recent-tx-panel" aria-label="Recent Transactions">
      <div className="recent-tx-header">
        <span className="recent-tx-title">Recent Transactions</span>
        <Link to="/transactions" className="recent-tx-see-all">
          See All
        </Link>
      </div>

      <div className="recent-tx-filters">
        <select
          className="recent-tx-select"
          aria-label="Filter recent transactions by type"
          value={typeFilter}
          onChange={(e) => onTypeFilterChange(e.target.value as "all" | "debit" | "credit" | "needs_review")}
        >
          <option value="all">All transactions</option>
          <option value="debit">Expenses</option>
          <option value="credit">Income &amp; Credits</option>
          <option value="needs_review">Needs Review</option>
        </select>

        <select
          className="recent-tx-select"
          aria-label="Filter recent transactions by bank"
          value={accountFilter}
          onChange={(e) => onAccountFilterChange(e.target.value)}
        >
          <option value="">All banks</option>
          {accounts.map((acc) => (
            <option key={acc.id} value={acc.name}>
              {acc.name}
            </option>
          ))}
        </select>
      </div>

      <div className="recent-tx-list">
        {loading && transactions.length === 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {Array.from({ length: 5 }).map((_, i) => (
              <div key={i} className="recent-tx-card" style={{ cursor: "default", gap: 8 }} aria-hidden="true">
                <div className="recent-tx-top">
                  <span className="skeleton-box" style={{ width: "58%", height: 13 }} />
                  <span className="skeleton-box" style={{ width: 44, height: 11 }} />
                </div>
                <div className="recent-tx-bottom">
                  <span className="skeleton-box" style={{ width: 68, height: 14 }} />
                  <span className="skeleton-box" style={{ width: 52, height: 18, borderRadius: 9999 }} />
                </div>
              </div>
            ))}
          </div>
        ) : transactions.length === 0 ? (
          <div className="recent-tx-card" style={{ cursor: "default", alignItems: "center", textAlign: "center", padding: "24px 16px" }}>
            <div style={{ fontSize: "var(--text-base)", fontWeight: 600, color: "var(--ink)" }}>No matching transactions</div>
            <div style={{ fontSize: "0.76rem", color: "var(--ink-muted)" }}>
              Try clearing the filter or syncing Gmail.
            </div>
          </div>
        ) : (
          transactions.slice(0, 7).map((tx) => {
            const merchant = tx.merchant_normalized || tx.merchant_raw || "Unidentified payee";
            const isCredit = tx.direction === "credit";
            const needsTag = tx.needs_review || !tx.category;

            return (
              <article
                key={tx.id}
                className="recent-tx-card"
                onClick={() => onSelectTransaction(tx)}
              >
                <div className="recent-tx-top">
                  <span className="recent-tx-merchant" title={merchant}>
                    {merchant}
                  </span>
                  <span className="recent-tx-time">{formatRelativeTime(tx.transaction_date)}</span>
                </div>

                <div className="recent-tx-bottom">
                  <span className={`recent-tx-amount ${isCredit ? "credit" : ""}`}>
                    {isCredit ? "+ " : "− "}
                    {formatMoney(tx.amount ?? 0, tx.currency || currency)}
                  </span>

                  {needsTag ? (
                    <button
                      type="button"
                      className="recent-tx-tag-btn"
                      onClick={(e) => {
                        e.stopPropagation();
                        onTagTransaction(tx);
                      }}
                      title="Classify transaction"
                    >
                      Tag
                    </button>
                  ) : (
                    <span className="recent-tx-cat-pill" title={tx.category || undefined}>
                      <span aria-hidden="true">{getCategoryIcon(tx.category || "")}</span>
                      <span>{tx.category}</span>
                    </span>
                  )}
                </div>
              </article>
            );
          })
        )}
      </div>
    </aside>
  );
}
