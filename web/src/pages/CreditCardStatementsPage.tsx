import { useCallback, useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import { api, type Account, type CreditCardStatement } from "../api";
import { useToast } from "../hooks/useToast";
import { formatMoney } from "../format";
import { StatementDetailModal } from "../components/StatementDetailModal";
import { UploadStatementModal } from "../components/UploadStatementModal";
import { PasswordProfileModal } from "../components/PasswordProfileModal";
import { DownloadIcon } from "../components/DownloadIcon";
import Badge from "../components/common/Badge";
import PageHeader from "../components/common/PageHeader";
import AccountBadge from "../components/common/AccountBadge";
import SurfaceCard from "../components/common/SurfaceCard";
import MetricCard from "../components/common/MetricCard";
import EmptyState from "../components/common/EmptyState";
import { IconCheck, IconAlertTriangle, IconLock, IconSparkles, IconFileOff } from "../components/common/Icons";

function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return "—";
  try {
    const d = new Date(dateStr);
    return d.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
  } catch {
    return dateStr;
  }
}

function formatPeriod(startStr: string | null | undefined, endStr: string | null | undefined): string {
  if (!startStr && !endStr) return "—";
  if (startStr && endStr) {
    return `${formatDate(startStr)} – ${formatDate(endStr)}`;
  }
  return formatDate(startStr || endStr);
}

function getStatusBadge(status: string, validationStatus?: string | null) {
  if (status === "VALIDATED" || validationStatus === "VALIDATED") {
    return <Badge variant="credit" icon={<IconCheck size={11} />}>Extracted</Badge>;
  }
  if (status === "REVIEW_REQUIRED" || validationStatus === "REVIEW_REQUIRED") {
    return <Badge variant="warn" icon={<IconAlertTriangle size={11} />}>Needs Review</Badge>;
  }
  switch (status) {
    case "READY_FOR_EXTRACTION":
    case "UNLOCKED":
      return <Badge variant="info" icon={<IconSparkles size={11} />}>Ready to Extract</Badge>;
    case "PASSWORD_REQUIRED":
      return <Badge variant="warn" icon={<IconLock size={11} />}>Needs Unlocking</Badge>;
    case "PASSWORD_FAILED":
      return <Badge variant="danger" icon={<IconAlertTriangle size={11} />}>Password Failed</Badge>;
    case "INVALID_PDF":
    case "DOWNLOAD_FAILED":
    case "UNLOCK_FAILED":
    case "VALIDATION_FAILED":
    case "EXTRACTION_FAILED":
      return <Badge variant="danger">Failed</Badge>;
    default:
      return <Badge variant="neutral">{status}</Badge>;
  }
}


export default function CreditCardStatementsPage() {
  const [statements, setStatements] = useState<CreditCardStatement[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [discovering, setDiscovering] = useState(false);
  const [dismissingId, setDismissingId] = useState<string | null>(null);
  const [confirmNotStatementTarget, setConfirmNotStatementTarget] = useState<CreditCardStatement | null>(null);

  // Filters
  const [selectedAccountId, setSelectedAccountId] = useState<string>("all");
  const [selectedType, setSelectedType] = useState<string>("all");
  const [selectedStatus, setSelectedStatus] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");

  // Modals
  const [selectedStatement, setSelectedStatement] = useState<CreditCardStatement | null>(null);
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [passwordProfileModalOpen, setPasswordProfileModalOpen] = useState(false);
  const [passwordProfileAccount, setPasswordProfileAccount] = useState<Account | null>(null);

  const [sortField, setSortField] = useState<"account" | "period" | "date" | "received">("received");
  const [sortDirection, setSortDirection] = useState<"asc" | "desc">("desc");

  const { showToast } = useToast();

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [stmtsRes, accsRes] = await Promise.all([
        api.statements({ limit: 500 }),
        api.accounts(),
      ]);
      setStatements(stmtsRes.statements);
      setAccounts(accsRes.accounts.filter((a) => a.account_type === "CREDIT_CARD" || a.account_type === "BANK" || a.is_liability));
    } catch (err: any) {
      showToast(err.message || "Failed to load statements", "error");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleSort = (field: "account" | "period" | "date" | "received") => {
    if (sortField === field) {
      setSortDirection((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortField(field);
      setSortDirection("desc");
    }
  };

  const [batchExtracting, setBatchExtracting] = useState(false);

  const handleBatchExtract = async () => {
    setBatchExtracting(true);
    try {
      const res = await api.batchExtractStatements(150);
      showToast(
        `Batch Extracted: ${res.total_processed} processed (${res.validated_count} validated, ${res.review_count} review required)`,
        "success"
      );
      await loadData();
    } catch (err: any) {
      showToast(err.message || "Batch statement extraction failed", "error");
    } finally {
      setBatchExtracting(false);
    }
  };

  const handleDiscover = async () => {
    setDiscovering(true);
    try {
      const res = await api.discoverStatements(150);
      showToast(`Discovered ${res.discovered_count} statement(s) from Gmail`, "success");
      await loadData();
    } catch (err: any) {
      showToast(err.message || "Statement discovery failed", "error");
    } finally {
      setDiscovering(false);
    }
  };

  const handleDismissNotStatement = async (stmt: CreditCardStatement) => {
    setDismissingId(stmt.id);
    try {
      await api.flagNotAStatement(stmt.id);
      setStatements((prev) => prev.filter((s) => s.id !== stmt.id));
      if (selectedStatement?.id === stmt.id) {
        setDetailModalOpen(false);
        setSelectedStatement(null);
      }
      setConfirmNotStatementTarget(null);
      showToast("Dismissed — flagged as not a statement", "success");
    } catch (err: any) {
      showToast(err.message || "Failed to dismiss entry", "error");
    } finally {
      setDismissingId(null);
    }
  };

  const filteredStatements = statements.filter((s) => {
    if (selectedAccountId !== "all" && s.account_id !== selectedAccountId) {
      return false;
    }
    if (selectedType !== "all") {
      if (selectedType === "CREDIT_CARD" && s.statement_type !== "CREDIT_CARD") return false;
      if (selectedType === "BANK_ACCOUNT" && s.statement_type !== "BANK_ACCOUNT") return false;
    }
    if (selectedStatus !== "all") {
      if (selectedStatus === "EXTRACTED") {
        if (s.status !== "VALIDATED" && s.validation_status !== "VALIDATED") return false;
      } else if (selectedStatus === "READY") {
        if (s.status !== "READY_FOR_EXTRACTION" && s.status !== "UNLOCKED") return false;
        if (s.validation_status === "VALIDATED") return false;
      } else if (selectedStatus === "LOCKED") {
        if (s.status !== "PASSWORD_REQUIRED" && s.status !== "PASSWORD_FAILED") return false;
      } else if (selectedStatus === "REVIEW") {
        if (s.status !== "REVIEW_REQUIRED" && s.validation_status !== "VALIDATION_FAILED" && !s.status.includes("FAILED")) return false;
      }
    }
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      const text = `${s.issuer} ${s.account_name || ""} ${s.card_last4 || ""} ${s.original_filename} ${s.statement_type || ""}`.toLowerCase();
      if (!text.includes(q)) return false;
    }
    return true;
  });

  const sortedStatements = [...filteredStatements].sort((a, b) => {
    let cmp = 0;
    if (sortField === "account") {
      const nameA = (a.account_name || a.issuer || "").toLowerCase();
      const nameB = (b.account_name || b.issuer || "").toLowerCase();
      cmp = nameA.localeCompare(nameB);
    } else if (sortField === "received") {
      const recA = a.email_received_at || a.statement_date || a.discovered_at || a.created_at || "";
      const recB = b.email_received_at || b.statement_date || b.discovered_at || b.created_at || "";
      cmp = recA.localeCompare(recB);
    } else if (sortField === "period") {
      const dateA = a.statement_period_start || a.statement_period_end || "";
      const dateB = b.statement_period_start || b.statement_period_end || "";
      cmp = dateA.localeCompare(dateB);
    } else if (sortField === "date") {
      const dateA = a.statement_date || "";
      const dateB = b.statement_date || "";
      cmp = dateA.localeCompare(dateB);
    }
    return sortDirection === "asc" ? cmp : -cmp;
  });

  const extractedCount = statements.filter((s) => s.status === "VALIDATED" || s.validation_status === "VALIDATED").length;
  const readyCount = statements.filter((s) => (s.status === "READY_FOR_EXTRACTION" || s.status === "UNLOCKED") && s.validation_status !== "VALIDATED").length;
  const lockedCount = statements.filter((s) => s.status === "PASSWORD_REQUIRED" || s.status === "PASSWORD_FAILED").length;
  const reviewCount = statements.filter((s) => s.status === "REVIEW_REQUIRED" || s.validation_status === "VALIDATION_FAILED" || s.status.includes("FAILED")).length;


  return (
    <div className="statements-page-container" style={{ width: "100%", animation: "rise 0.3s ease both" }}>
      <div className="subpage-pill-strip" role="navigation" aria-label="Bank views">
        <NavLink to="/accounts" className="subpage-pill-link">
          Accounts
        </NavLink>
        <NavLink to="/statements" className="subpage-pill-link">
          Statements Vault
        </NavLink>
      </div>

      <PageHeader
        title="Statements Vault"
        subtitle="Discover, unlock, and manage immutable bank and credit card statement PDFs."
        actions={
          <>
            <button
              type="button"
              className="btn quiet"
              onClick={() => {
                setPasswordProfileAccount(accounts[0] || null);
                setPasswordProfileModalOpen(true);
              }}
            >
              ⚙ Password Profiles
            </button>
            <button
              type="button"
              className="btn quiet"
              onClick={handleDiscover}
              disabled={discovering}
            >
              {discovering ? "Scanning Gmail..." : "Discover from Gmail"}
            </button>
            {readyCount > 0 && (
              <button
                type="button"
                className="btn quiet"
                onClick={handleBatchExtract}
                disabled={batchExtracting}
                title="Run deterministic parser and validation on all ready statements"
              >
                {batchExtracting ? "Extracting..." : `⚡ Batch Extract (${readyCount})`}
              </button>
            )}
            <button
              type="button"
              className="btn primary"
              onClick={() => setUploadModalOpen(true)}
            >
              Upload Statement
            </button>
          </>
        }
      />

      {/* Summary Stat Cards (Interactive Clickable Filters) */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
          gap: 14,
          marginBottom: 24,
        }}
      >
        <MetricCard
          label="Total Statements"
          value={statements.length}
          hint="Click to view all statements"
          onClick={() => setSelectedStatus("all")}
          variant={selectedStatus === "all" ? "hero" : "standard"}
        />

        <MetricCard
          label="Extracted & Validated"
          value={extractedCount}
          hint="Parsed into ledger"
          valueColor="var(--accent-teal)"
          onClick={() => setSelectedStatus(selectedStatus === "EXTRACTED" ? "all" : "EXTRACTED")}
          variant={selectedStatus === "EXTRACTED" ? "hero" : "standard"}
        />

        <MetricCard
          label="Ready to Extract"
          value={readyCount}
          hint="Unlocked, ready for extraction"
          valueColor="var(--info)"
          onClick={() => setSelectedStatus(selectedStatus === "READY" ? "all" : "READY")}
          variant={selectedStatus === "READY" ? "hero" : "standard"}
        />

        <MetricCard
          label="Needs Unlocking"
          value={lockedCount}
          hint="Password profile required"
          valueColor="var(--accent-orange)"
          onClick={() => setSelectedStatus(selectedStatus === "LOCKED" ? "all" : "LOCKED")}
          variant={selectedStatus === "LOCKED" ? "hero" : "standard"}
        />

        {reviewCount > 0 && (
          <MetricCard
            label="Needs Review / Failed"
            value={reviewCount}
            hint="Extraction anomalies"
            valueColor="var(--danger)"
            onClick={() => setSelectedStatus(selectedStatus === "REVIEW" ? "all" : "REVIEW")}
            variant={selectedStatus === "REVIEW" ? "hero" : "standard"}
          />
        )}
      </div>

      {/* Filters & Search Controls */}
      <SurfaceCard variant="standard" padding="sm" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
          <input
            type="text"
            className="input"
            placeholder="Search statements..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            style={{ maxWidth: 240 }}
          />

          <select
            className="input"
            value={selectedType}
            onChange={(e) => setSelectedType(e.target.value)}
            style={{ maxWidth: 180 }}
          >
            <option value="all">All Types</option>
            <option value="CREDIT_CARD">💳 Credit Card</option>
            <option value="BANK_ACCOUNT">🏦 Bank Statement</option>
          </select>

          <select
            className="input"
            value={selectedAccountId}
            onChange={(e) => setSelectedAccountId(e.target.value)}
            style={{ maxWidth: 220 }}
          >
            <option value="all">All Accounts</option>
            {accounts.map((acc) => (
              <option key={acc.id} value={acc.id}>
                {acc.name} {acc.card_last4 ? `(•••• ${acc.card_last4})` : acc.account_number_masked ? `(${acc.account_number_masked})` : ""}
              </option>
            ))}
          </select>

          <select
            className="input"
            value={selectedStatus}
            onChange={(e) => setSelectedStatus(e.target.value)}
            style={{ maxWidth: 200 }}
          >
            <option value="all">All Statuses</option>
            <option value="EXTRACTED">✓ Extracted & Validated</option>
            <option value="READY">⚡ Ready to Extract</option>
            <option value="LOCKED">🔒 Needs Unlocking</option>
            <option value="REVIEW">⚠ Needs Review / Failed</option>
          </select>
        </div>
      </SurfaceCard>

      {/* Main Statements Table */}
      <SurfaceCard padding="none" style={{ overflow: "hidden", marginBottom: 24 }}>
        {loading && statements.length === 0 ? (
          <div className="empty" style={{ padding: 40 }}>Loading statements from vault...</div>
        ) : (
          <>
            {/* Desktop Table View with internal scrolling and sticky headers */}
            <div className="tx-table-desktop table-scroll-container table-scroll-with-metrics">
              <table>
                <thead>
                  <tr>
                    <th
                      style={{ cursor: "pointer", userSelect: "none" }}
                      onClick={() => handleSort("account")}
                      title="Sort by Account"
                    >
                      <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <span>Account</span>
                        <span style={{ fontSize: "0.75rem", opacity: sortField === "account" ? 1 : 0.3 }}>
                          {sortField === "account" ? (sortDirection === "asc" ? "▲" : "▼") : "⇅"}
                        </span>
                      </div>
                    </th>
                    <th
                      style={{ cursor: "pointer", userSelect: "none" }}
                      onClick={() => handleSort("period")}
                      title="Sort by Statement Period"
                    >
                      <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <span>Statement Period</span>
                        <span style={{ fontSize: "0.75rem", opacity: sortField === "period" ? 1 : 0.3 }}>
                          {sortField === "period" ? (sortDirection === "asc" ? "▲" : "▼") : "⇅"}
                        </span>
                      </div>
                    </th>
                    <th
                      style={{ cursor: "pointer", userSelect: "none" }}
                      onClick={() => handleSort("date")}
                      title="Sort by Statement Date"
                    >
                      <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <span>Statement Date</span>
                        <span style={{ fontSize: "0.75rem", opacity: sortField === "date" ? 1 : 0.3 }}>
                          {sortField === "date" ? (sortDirection === "asc" ? "▲" : "▼") : "⇅"}
                        </span>
                      </div>
                    </th>
                    <th
                      style={{ cursor: "pointer", userSelect: "none" }}
                      onClick={() => handleSort("received")}
                      title="Sort by Date Statement Email Was Received"
                    >
                      <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <span>Received On</span>
                        <span style={{ fontSize: "0.75rem", opacity: sortField === "received" ? 1 : 0.3 }}>
                          {sortField === "received" ? (sortDirection === "asc" ? "▲" : "▼") : "⇅"}
                        </span>
                      </div>
                    </th>
                    <th>Due & Payment</th>
                    <th>Status</th>
                    <th>Original</th>
                    <th>Unlocked</th>
                    <th style={{ textAlign: "right" }}>Dismiss</th>
                  </tr>
                </thead>
                <tbody>
                  {sortedStatements.map((stmt) => {
                    const dueAmt = stmt.summary?.total_due ?? stmt.total_amount_due ?? null;
                    const matched = stmt.matched_payments || [];
                    return (
                    <tr
                      key={stmt.id}
                      style={{ cursor: "pointer" }}
                      onClick={() => {
                        setSelectedStatement(stmt);
                        setDetailModalOpen(true);
                      }}
                    >
                      <td>
                        <AccountBadge
                          accountName={stmt.account_name || stmt.issuer}
                          accountType={stmt.statement_type === "BANK_ACCOUNT" ? "BANK" : "CREDIT_CARD"}
                          cardLast4={stmt.card_last4}
                          logoSize={22}
                        />
                        <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)", marginTop: 2, paddingLeft: 30 }}>
                          {stmt.original_filename}
                        </div>
                      </td>
                      <td style={{ fontSize: "0.9rem", fontWeight: 600 }}>
                        {formatPeriod(stmt.statement_period_start, stmt.statement_period_end)}
                      </td>
                      <td style={{ fontSize: "0.85rem", color: "var(--ink-muted)" }}>
                        {formatDate(stmt.statement_date)}
                      </td>
                      <td style={{ fontSize: "0.85rem", color: "var(--ink-muted)" }}>
                        {formatDate(stmt.email_received_at)}
                      </td>
                      <td style={{ fontSize: "0.85rem" }}>
                        {stmt.statement_type === "CREDIT_CARD" && dueAmt !== null ? (
                          <div className="num-tabular">
                            <div style={{ fontWeight: 600 }}>{formatMoney(dueAmt)}</div>
                            {stmt.payment_status && (
                              <div style={{ fontSize: "var(--text-2xs)", marginTop: 2, color: stmt.payment_status === "PAID" ? "var(--credit)" : stmt.payment_status === "UNPAID" ? "var(--danger)" : "var(--ink-muted)" }}>
                                {stmt.payment_status === "PAID"
                                  ? `✓ Paid${matched[0]?.account_name ? ` via ${matched[0].account_name}` : ""}${matched[0] ? ` · ${formatDate(matched[0].transaction_date)}` : ""}`
                                  : stmt.payment_status === "PARTIAL"
                                  ? `Partial · ${formatMoney(stmt.paid_amount || 0)}${matched[0]?.account_name ? ` via ${matched[0].account_name}` : ""}`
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
                      <td>
                        {getStatusBadge(stmt.status, stmt.validation_status)}
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <a
                          href={api.statementOriginalUrl(stmt.id, false)}
                          target="_blank"
                          rel="noreferrer"
                          className="btn quiet icon-btn"
                          style={{ width: 28, height: 28, padding: 0, display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                          title="Download original statement as received (Immutable source)"
                          aria-label="Download original statement as received"
                        >
                          <DownloadIcon size={14} />
                        </a>
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        {stmt.has_unlocked_file ? (
                          <a
                            href={api.statementUnlockedUrl(stmt.id, false)}
                            target="_blank"
                            rel="noreferrer"
                            className="btn quiet icon-btn"
                            style={{ width: 28, height: 28, padding: 0, display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                            title="Download password-unlocked PDF copy (Used for extraction)"
                            aria-label="Download password-unlocked PDF copy"
                          >
                            <DownloadIcon size={14} />
                          </a>
                        ) : (
                          <span style={{ fontSize: "0.78rem", color: "var(--ink-muted)" }}>—</span>
                        )}
                      </td>
                      <td style={{ textAlign: "right" }} onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className="btn quiet icon-btn"
                          disabled={dismissingId === stmt.id}
                          onClick={() => setConfirmNotStatementTarget(stmt)}
                          style={{ width: 28, height: 28, padding: 0, display: "inline-flex", alignItems: "center", justifyContent: "center", color: "var(--ink-muted)" }}
                          title="Flag as Not a Statement & dismiss"
                          aria-label={`Flag ${stmt.original_filename} as not a statement`}
                        >
                          <IconFileOff size={14} />
                        </button>
                      </td>
                    </tr>
                    );
                  })}
                  {filteredStatements.length === 0 && (
                    <tr>
                      <td colSpan={9} className="empty" style={{ padding: 32 }}>
                        No statements found matching criteria.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            {/* Mobile Card Layout */}
            <div className="tx-cards-mobile" style={{ marginTop: 8 }}>
              {sortedStatements.map((stmt) => (
                <article
                  key={stmt.id}
                  className="tx-card"
                  onClick={() => {
                    setSelectedStatement(stmt);
                    setDetailModalOpen(true);
                  }}
                >
                  <div className="tx-card-header">
                    <div>
                      <AccountBadge
                        accountName={stmt.account_name || stmt.issuer}
                        accountType={stmt.statement_type === "BANK_ACCOUNT" ? "BANK" : "CREDIT_CARD"}
                        cardLast4={stmt.card_last4}
                        logoSize={22}
                      />
                      <div style={{ color: "var(--ink-muted)", fontSize: "0.76rem", marginTop: 2, paddingLeft: 30 }}>
                        {stmt.statement_period_start ? formatPeriod(stmt.statement_period_start, stmt.statement_period_end) : stmt.original_filename}
                      </div>
                    </div>
                    <div>{getStatusBadge(stmt.status)}</div>
                  </div>
                  <div className="tx-card-footer" style={{ borderTop: "1px solid var(--line)", paddingTop: 8, marginTop: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span style={{ fontSize: "0.78rem", color: "var(--ink-muted)" }}>
                      Received: {formatDate(stmt.email_received_at || stmt.discovered_at)}
                    </span>
                    <div className="tx-card-actions" onClick={(e) => e.stopPropagation()} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <a
                        href={api.statementOriginalUrl(stmt.id, false)}
                        target="_blank"
                        rel="noreferrer"
                        className="btn quiet icon-btn"
                        style={{ width: 28, height: 28, padding: 0, display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                        title="Download Original PDF"
                        aria-label="Download Original PDF"
                      >
                        <DownloadIcon size={14} />
                      </a>
                      {stmt.has_unlocked_file && (
                        <a
                          href={api.statementUnlockedUrl(stmt.id, false)}
                          target="_blank"
                          rel="noreferrer"
                          className="btn quiet icon-btn"
                          style={{ width: 28, height: 28, padding: 0, display: "inline-flex", alignItems: "center", justifyContent: "center" }}
                          title="Download Unlocked PDF"
                          aria-label="Download Unlocked PDF"
                        >
                          <DownloadIcon size={14} />
                        </a>
                      )}
                      <button
                        type="button"
                        className="btn quiet icon-btn"
                        disabled={dismissingId === stmt.id}
                        onClick={() => setConfirmNotStatementTarget(stmt)}
                        style={{ width: 28, height: 28, padding: 0, display: "inline-flex", alignItems: "center", justifyContent: "center", color: "var(--ink-muted)" }}
                        title="Flag as Not a Statement & dismiss"
                        aria-label={`Flag ${stmt.original_filename} as not a statement`}
                      >
                        <IconFileOff size={14} />
                      </button>
                    </div>
                  </div>
                </article>
              ))}
              {filteredStatements.length === 0 && (
                <EmptyState
                  title="No statements found"
                  description="No credit card or bank statements matched the selected criteria."
                />
              )}
            </div>
          </>
        )}
      </SurfaceCard>

      <StatementDetailModal
        open={detailModalOpen}
        statement={selectedStatement}
        onClose={() => setDetailModalOpen(false)}
        onStatementUpdated={(updated) => {
          if (updated.status === "NOT_A_STATEMENT") {
            setStatements((prev) => prev.filter((s) => s.id !== updated.id));
            setSelectedStatement(null);
            return;
          }
          setSelectedStatement(updated);
          setStatements((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
        }}
      />

      <UploadStatementModal
        open={uploadModalOpen}
        accounts={accounts}
        defaultAccountId={selectedAccountId !== "all" ? selectedAccountId : undefined}
        onClose={() => setUploadModalOpen(false)}
        onUploaded={(newStmt) => {
          setStatements((prev) => [newStmt, ...prev]);
        }}
      />

      <PasswordProfileModal
        open={passwordProfileModalOpen}
        account={passwordProfileAccount}
        accounts={accounts}
        onClose={() => setPasswordProfileModalOpen(false)}
        onSaved={() => loadData()}
      />

      {confirmNotStatementTarget && (
        <div
          className="modal-backdrop"
          role="presentation"
          onClick={() => {
            if (!dismissingId) setConfirmNotStatementTarget(null);
          }}
        >
          <div
            className="modal-panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="not-stmt-confirm-title"
            style={{ width: "min(460px, 100%)", padding: 24, boxSizing: "border-box" }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 12 }}>
              <div
                style={{
                  width: 38,
                  height: 38,
                  borderRadius: "50%",
                  background: "rgba(239, 68, 68, 0.12)",
                  color: "var(--danger)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                <IconFileOff size={18} />
              </div>
              <div style={{ minWidth: 0 }}>
                <h3 id="not-stmt-confirm-title" className="card-title">
                  Flag as Not a Statement?
                </h3>
                <div
                  style={{
                    color: "var(--ink-muted)",
                    fontSize: "0.82rem",
                    marginTop: 2,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {confirmNotStatementTarget.original_filename || confirmNotStatementTarget.account_name || confirmNotStatementTarget.issuer}
                </div>
              </div>
            </div>
            <p style={{ fontSize: "0.88rem", color: "var(--ink)", lineHeight: 1.5, margin: "12px 0 8px" }}>
              This will mark this entry as <strong>Not a Statement</strong> and dismiss it from the statements view.
            </p>
            <p style={{ fontSize: "0.8rem", color: "var(--ink-muted)", lineHeight: 1.4, margin: "0 0 18px" }}>
              Its source metadata stays preserved so statement discovery will not re-add it later.
            </p>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
              <button
                type="button"
                className="btn quiet"
                disabled={!!dismissingId}
                onClick={() => setConfirmNotStatementTarget(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn"
                disabled={!!dismissingId}
                style={{ background: "var(--danger)", color: "#fff", border: "none", padding: "6px 14px" }}
                onClick={() => handleDismissNotStatement(confirmNotStatementTarget)}
              >
                {dismissingId === confirmNotStatementTarget.id ? "Dismissing..." : "Dismiss Entry"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
