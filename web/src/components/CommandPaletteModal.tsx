import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { api, type Transaction } from "../api";
import { formatDate, formatMoney } from "../format";

interface CommandPaletteModalProps {
  open: boolean;
  onClose: () => void;
  onSync: () => void;
  onToggleTheme: () => void;
}

interface NavShortcut {
  label: string;
  hint: string;
  to: string;
  keywords: string;
}

const NAV_SHORTCUTS: NavShortcut[] = [
  { label: "Home Dashboard", hint: "Overview, balances & recurring", to: "/", keywords: "home overview dashboard balance" },
  { label: "Transactions Ledger", hint: "All classified & synced entries", to: "/transactions", keywords: "transactions ledger expenses" },
  { label: "Needs Review", hint: "Uncategorized transactions queue", to: "/review", keywords: "review untagged classify" },
  { label: "Cash Flow & Categories", hint: "Category deep dive & trends", to: "/categories", keywords: "cash flow categories analytics spending" },
  { label: "Banks & Accounts", hint: "Account balances, cards & UPI", to: "/accounts", keywords: "banks accounts cards net worth" },
  { label: "Credit Card Statements", hint: "Statement vault & reconciliation", to: "/statements", keywords: "statements pdf bills" },
  { label: "Recurring & Subscriptions", hint: "Bills, EMIs & subscriptions", to: "/recurring", keywords: "recurring bills subscriptions rent" },
  { label: "Merchants", hint: "Merchant directory & merges", to: "/merchants", keywords: "merchants payees" },
  { label: "Data Issues", hint: "Flagged extraction anomalies", to: "/data-issues", keywords: "issues flags bugs" },
  { label: "Settings", hint: "Gmail sync, categories & rules", to: "/settings", keywords: "settings gmail oauth rules ai backup" },
];

export default function CommandPaletteModal({
  open,
  onClose,
  onSync,
  onToggleTheme,
}: CommandPaletteModalProps) {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [txResults, setTxResults] = useState<Transaction[]>([]);
  const [searchingTx, setSearchingTx] = useState(false);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setTxResults([]);
      return;
    }
    const timer = setTimeout(() => inputRef.current?.focus(), 20);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (trimmed.length < 2) {
      setTxResults([]);
      setSearchingTx(false);
      return;
    }

    const controller = new AbortController();
    setSearchingTx(true);
    const timer = setTimeout(() => {
      api
        .transactions({ q: trimmed, limit: 6, sort_by: "date", sort_dir: "desc" }, controller.signal)
        .then((res) => setTxResults(res.items || []))
        .catch(() => {
          if (!controller.signal.aborted) setTxResults([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearchingTx(false);
        });
    }, 180);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [open, query]);

  const filteredRoutes = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return NAV_SHORTCUTS;
    return NAV_SHORTCUTS.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.hint.toLowerCase().includes(q) ||
        item.keywords.includes(q)
    );
  }, [query]);

  if (!open) return null;

  return createPortal(
    <div className="cmdk-backdrop" role="presentation" onClick={onClose}>
      <div
        className="cmdk-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Global command search"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="cmdk-input-row">
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            style={{ color: "var(--ink-muted)", flexShrink: 0 }}
            aria-hidden="true"
          >
            <circle cx="11" cy="11" r="8" />
            <path d="m21 21-4.3-4.3" />
          </svg>
          <input
            ref={inputRef}
            type="text"
            className="cmdk-input"
            placeholder="Search transactions, merchants, or jump to a page…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && query.trim().length > 0 && txResults.length === 0 && filteredRoutes.length > 0) {
                navigate(filteredRoutes[0].to);
                onClose();
              } else if (e.key === "Enter" && query.trim().length >= 2 && txResults.length > 0) {
                navigate(`/transactions?q=${encodeURIComponent(query.trim())}`);
                onClose();
              }
            }}
          />
          <button
            type="button"
            className="topbar-kbd"
            style={{ cursor: "pointer" }}
            onClick={onClose}
          >
            ESC
          </button>
        </div>

        <div className="cmdk-results">
          {query.trim().length >= 2 && (
            <>
              <div className="cmdk-group-title">
                {searchingTx ? "Searching Transactions…" : `Matching Transactions (${txResults.length})`}
              </div>
              {txResults.map((tx) => {
                const merchant = tx.merchant_normalized || tx.merchant_raw || "Transaction";
                const isCredit = tx.direction === "credit";
                return (
                  <button
                    key={tx.id}
                    type="button"
                    className="cmdk-item"
                    onClick={() => {
                      navigate(`/transactions?q=${encodeURIComponent(merchant)}`);
                      onClose();
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 600, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                        {merchant}
                      </div>
                      <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>
                        {formatDate(tx.transaction_date)} · {tx.category || "Uncategorized"} {tx.account ? `· ${tx.account}` : ""}
                      </div>
                    </div>
                    <span
                      style={{
                        fontWeight: 700,
                        fontVariantNumeric: "tabular-nums",
                        color: isCredit ? "var(--credit)" : "var(--ink)",
                        flexShrink: 0,
                      }}
                    >
                      {isCredit ? "+" : "−"}
                      {formatMoney(tx.amount ?? 0, tx.currency)}
                    </span>
                  </button>
                );
              })}
              {!searchingTx && txResults.length === 0 && (
                <div style={{ padding: "8px 12px", fontSize: "0.8rem", color: "var(--ink-muted)" }}>
                  No transactions matched "{query.trim()}".
                </div>
              )}
            </>
          )}

          {filteredRoutes.length > 0 && (
            <>
              <div className="cmdk-group-title">Pages &amp; Views</div>
              {filteredRoutes.map((item) => (
                <button
                  key={item.to}
                  type="button"
                  className="cmdk-item"
                  onClick={() => {
                    navigate(item.to);
                    onClose();
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600 }}>{item.label}</div>
                    <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>{item.hint}</div>
                  </div>
                  <span style={{ fontSize: "0.72rem", color: "var(--ink-muted)" }}>→</span>
                </button>
              ))}
            </>
          )}

          <div className="cmdk-group-title">Quick Actions</div>
          <button
            type="button"
            className="cmdk-item"
            onClick={() => {
              onSync();
              onClose();
            }}
          >
            <div>
              <div style={{ fontWeight: 600 }}>Sync Gmail Transactions</div>
              <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>Run incremental ingestion from Gmail</div>
            </div>
            <span className="topbar-kbd">Action</span>
          </button>
          <button
            type="button"
            className="cmdk-item"
            onClick={() => {
              onToggleTheme();
              onClose();
            }}
          >
            <div>
              <div style={{ fontWeight: 600 }}>Toggle Light / Dark Appearance</div>
              <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>Switch between crisp slate and dark mode</div>
            </div>
            <span className="topbar-kbd">Theme</span>
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
