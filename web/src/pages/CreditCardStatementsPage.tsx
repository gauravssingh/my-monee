import { useCallback, useEffect, useMemo, useState, type MouseEvent } from "react";
import { createPortal } from "react-dom";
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

type DetectedEmiPlan = {
  key: string;
  accountName: string;
  cardLast4: string | null;
  merchant: string;
  installment: number;
  tenure: number;
  reference: string;
  amount: number;
  principalAmount: number;
  interestAmount: number;
  lastSeen: string;
  statement: CreditCardStatement;
  active: boolean;
  completed: boolean;
  history: Array<{
    installment: number;
    tenure: number;
    principalAmount: number;
    interestAmount: number;
    amount: number;
    lastSeen: string;
    statement: CreditCardStatement;
  }>;
  historyGaps: string[];
};

function detectEmiPlans(statements: CreditCardStatement[]): DetectedEmiPlan[] {
  const plans = new Map<string, Map<string, {
    statement: CreditCardStatement;
    installment: number;
    tenure: number;
    merchant: string;
    reference: string;
    lastSeen: string;
    principalAmount: number;
    interestAmount: number;
  }>>();
  const latestStatementByCard = new Map<string, string>();
  const emiPattern = /EMI\s+(PRINCIPAL|INTEREST)\s*-\s*(\d+)\/(\d+)(?:,?\s*REF#?\s*([A-Za-z0-9]+))?(?:\s+(.*))?/i;

  for (const statement of statements) {
    if (statement.statement_type === "BANK_ACCOUNT") continue;
    const cardKey = statement.account_id || `${statement.issuer}:${statement.card_last4 || "unknown"}`;
    if (statement.transactions?.length) {
      const statementDate = statement.statement_date || statement.statement_period_end || "";
      latestStatementByCard.set(cardKey, statementDate > (latestStatementByCard.get(cardKey) || "")
        ? statementDate
        : latestStatementByCard.get(cardKey) || "");
    }
    for (const transaction of statement.transactions || []) {
      const match = emiPattern.exec(transaction.description || "");
      if (!match) continue;

      const installmentType = match[1].toUpperCase();
      const installment = Number(match[2]);
      const tenure = Number(match[3]);
      const reference = match[4] || "";
      const merchant = (match[5] || "").replace(/\s+/g, " ").trim() || "EMI Plan";
      const planKey = `${cardKey}:${reference || merchant.toLowerCase()}:${tenure}`;
      const cycleKey = `${installment}/${tenure}`;
      const cycles = plans.get(planKey) || new Map();
      const lastSeen = statement.statement_date || statement.statement_period_end || transaction.transaction_date;
      let cycle = cycles.get(cycleKey);
      if (!cycle || lastSeen > cycle.lastSeen) {
        cycle = {
          statement,
          installment,
          tenure,
          merchant,
          reference,
          lastSeen,
          principalAmount: 0,
          interestAmount: 0,
        };
      }
      if (lastSeen >= cycle.lastSeen) {
        cycle.statement = statement;
        cycle.merchant = merchant;
        cycle.lastSeen = lastSeen;
        if (installmentType === "PRINCIPAL") cycle.principalAmount = transaction.amount;
        else cycle.interestAmount = transaction.amount;
      }
      cycles.set(cycleKey, cycle);
      plans.set(planKey, cycles);
    }
  }

  return [...plans.entries()].map(([key, cycles]) => {
    const history = [...cycles.values()]
      .sort((a, b) => a.installment - b.installment)
      .map((cycle) => ({
        ...cycle,
        amount: cycle.principalAmount + cycle.interestAmount,
      }));
    const latest = history[history.length - 1];
    const cardKey = latest.statement.account_id || `${latest.statement.issuer}:${latest.statement.card_last4 || "unknown"}`;
    const latestCardStatement = latestStatementByCard.get(cardKey) || "";
    const completed = latest.installment >= latest.tenure;
    const historyGaps: string[] = [];
    if (history[0].installment > 1) historyGaps.push(`1–${history[0].installment - 1}`);
    for (let index = 1; index < history.length; index += 1) {
      const previous = history[index - 1].installment;
      const current = history[index].installment;
      if (current > previous + 1) historyGaps.push(`${previous + 1}–${current - 1}`);
    }
    return {
      key,
      accountName: latest.statement.account_name || latest.statement.issuer,
      cardLast4: latest.statement.card_last4,
      merchant: latest.merchant,
      installment: latest.installment,
      tenure: latest.tenure,
      reference: latest.reference,
      amount: latest.amount,
      principalAmount: latest.principalAmount,
      interestAmount: latest.interestAmount,
      lastSeen: latest.lastSeen,
      statement: latest.statement,
      active: !completed && !!latestCardStatement && latest.lastSeen >= latestCardStatement,
      completed,
      history,
      historyGaps,
    };
  }).sort((a, b) => b.lastSeen.localeCompare(a.lastSeen));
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
  const [actionMenuStatementId, setActionMenuStatementId] = useState<string | null>(null);
  const [actionMenuPosition, setActionMenuPosition] = useState({ top: 0, left: 0 });
  const [expandedEmiPlanKey, setExpandedEmiPlanKey] = useState<string | null>(null);
  const [showAllEmiPlans, setShowAllEmiPlans] = useState(false);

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

  useEffect(() => {
    if (!actionMenuStatementId) return;

    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      if (target.closest("[data-statement-action-trigger], .statement-actions-popover")) return;
      setActionMenuStatementId(null);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setActionMenuStatementId(null);
    };
    const closeOnScroll = () => setActionMenuStatementId(null);

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("scroll", closeOnScroll, true);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("scroll", closeOnScroll, true);
    };
  }, [actionMenuStatementId]);

  const toggleStatementActions = (stmt: CreditCardStatement, event: MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    if (actionMenuStatementId === stmt.id) {
      setActionMenuStatementId(null);
      return;
    }

    const rect = event.currentTarget.getBoundingClientRect();
    const menuWidth = Math.min(190, window.innerWidth - 16);
    const menuHeight = 132;
    const left = Math.min(Math.max(8, rect.right - menuWidth), window.innerWidth - menuWidth - 8);
    const top = rect.bottom + menuHeight + 8 <= window.innerHeight
      ? rect.bottom + 6
      : Math.max(8, rect.top - menuHeight - 6);
    setActionMenuPosition({ top, left });
    setActionMenuStatementId(stmt.id);
  };

  const renderStatementActionsTrigger = (stmt: CreditCardStatement) => (
    <button
      type="button"
      className="btn quiet icon-btn statement-actions-trigger"
      disabled={dismissingId === stmt.id}
      onClick={(event) => toggleStatementActions(stmt, event)}
      data-statement-action-trigger
      aria-label={`Actions for ${stmt.original_filename}`}
      aria-haspopup="true"
      aria-expanded={actionMenuStatementId === stmt.id}
      aria-controls={`statement-actions-${stmt.id}`}
      title="Statement actions"
    >
      <span aria-hidden="true">⋯</span>
    </button>
  );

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
  const detectedEmiPlans = useMemo(() => detectEmiPlans(statements), [statements]);
  const activeEmiPlans = detectedEmiPlans.filter((plan) => plan.active);
  const visibleEmiPlans = showAllEmiPlans ? detectedEmiPlans : activeEmiPlans;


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

      <SurfaceCard variant="standard" padding="md" style={{ marginBottom: 16 }}>
        <div className="statement-emi-overview-header">
          <div>
            <h2 className="card-title">Credit Card EMIs</h2>
            <p className="statement-emi-overview-caption">
              Active means remaining terms were observed in the latest parsed statement for that card.
            </p>
          </div>
          <div className="statement-emi-overview-actions">
            <Badge variant={activeEmiPlans.length > 0 ? "info" : "neutral"}>
              {activeEmiPlans.length} active · {detectedEmiPlans.length} total
            </Badge>
            {detectedEmiPlans.length > activeEmiPlans.length && (
              <button
                type="button"
                className="btn quiet statement-emi-filter-toggle"
                aria-pressed={showAllEmiPlans}
                onClick={() => {
                  setShowAllEmiPlans((showAll) => !showAll);
                  setExpandedEmiPlanKey(null);
                }}
              >
                {showAllEmiPlans ? "Show active only" : `Show all ${detectedEmiPlans.length}`}
              </button>
            )}
          </div>
        </div>
        {visibleEmiPlans.length > 0 ? (
          <div className="statement-emi-table-wrap">
            <table className="statement-emi-table">
              <thead>
                <tr>
                  <th>Card</th>
                  <th>Plan</th>
                  <th>Status</th>
                  <th>Latest term</th>
                  <th>Terms remaining</th>
                  <th>Latest cycle amount</th>
                  <th>History</th>
                </tr>
              </thead>
              {visibleEmiPlans.map((plan) => {
                const isExpanded = expandedEmiPlanKey === plan.key;
                const remaining = Math.max(plan.tenure - plan.installment, 0);
                return (
                  <tbody key={plan.key}>
                    <tr>
                      <td>
                        <strong>{plan.accountName}</strong>
                        {plan.cardLast4 && <small>•••• {plan.cardLast4}</small>}
                      </td>
                      <td>
                        <strong>{plan.merchant}</strong>
                        {plan.reference && <small>Ref •••{plan.reference.slice(-4)}</small>}
                      </td>
                      <td>
                        <Badge variant={plan.active ? "credit" : plan.completed ? "neutral" : "warn"}>
                          {plan.active ? "Active" : plan.completed ? "Completed" : "Not in latest statement"}
                        </Badge>
                      </td>
                      <td>
                        {plan.installment} of {plan.tenure}
                        <small>as of {formatDate(plan.lastSeen)}</small>
                      </td>
                      <td>
                        <strong>{remaining}</strong>
                        <small>{remaining === 1 ? "installment" : "installments"}</small>
                      </td>
                      <td>
                        <strong>{formatMoney(plan.amount, "INR")}</strong>
                        <small>
                          Principal {formatMoney(plan.principalAmount, "INR")} · Interest {formatMoney(plan.interestAmount, "INR")}
                        </small>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn quiet statement-emi-history-toggle"
                          aria-expanded={isExpanded}
                          onClick={() => setExpandedEmiPlanKey(isExpanded ? null : plan.key)}
                        >
                          {isExpanded ? "Hide" : "View"} {plan.history.length} cycles
                        </button>
                      </td>
                    </tr>
                    {isExpanded && (
                      <tr className="statement-emi-history-row">
                        <td colSpan={7}>
                          {plan.historyGaps.length > 0 && (
                            <p className="statement-emi-history-gap">
                              No parsed installment entries for {plan.historyGaps.join(", ")}. Statement coverage or extraction may be incomplete; remaining terms use the latest recorded installment ({plan.installment}/{plan.tenure}).
                            </p>
                          )}
                          <div className="statement-emi-history-table-wrap">
                            <table className="statement-emi-history-table">
                              <thead>
                                <tr>
                                  <th>Installment</th>
                                  <th>Statement date</th>
                                  <th>Principal</th>
                                  <th>Interest</th>
                                  <th>EMI total</th>
                                  <th>Source</th>
                                </tr>
                              </thead>
                              <tbody>
                                {plan.history.map((cycle) => (
                                  <tr key={`${cycle.installment}/${cycle.tenure}`}>
                                    <td>{cycle.installment} of {cycle.tenure}</td>
                                    <td>{formatDate(cycle.lastSeen)}</td>
                                    <td>{cycle.principalAmount ? formatMoney(cycle.principalAmount, "INR") : "—"}</td>
                                    <td>{cycle.interestAmount ? formatMoney(cycle.interestAmount, "INR") : "—"}</td>
                                    <td><strong>{formatMoney(cycle.amount, "INR")}</strong></td>
                                    <td>
                                      <button
                                        type="button"
                                        className="btn quiet statement-emi-source-link"
                                        onClick={() => {
                                          setSelectedStatement(cycle.statement);
                                          setDetailModalOpen(true);
                                        }}
                                      >
                                        View statement
                                      </button>
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </td>
                      </tr>
                    )}
                  </tbody>
                );
              })}
            </table>
          </div>
        ) : (
          <p className="statement-emi-overview-empty">
            {detectedEmiPlans.length > 0
              ? "No EMI plans with remaining terms were found in the latest parsed statement for their cards. Use Show all to view completed and older history."
              : "No EMI principal or interest entries found in the parsed credit card statements."}
          </p>
        )}
        {visibleEmiPlans.length > 0 && (
          <p className="statement-emi-overview-caption statement-emi-estimate-note">
            Latest cycle amount is principal plus interest reported. Future installment amounts can vary; no total remaining balance is estimated.
          </p>
        )}
      </SurfaceCard>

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
                    <th style={{ textAlign: "right" }}>Actions</th>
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
                      <td style={{ textAlign: "right" }} onClick={(e) => e.stopPropagation()}>
                        {renderStatementActionsTrigger(stmt)}
                      </td>
                    </tr>
                    );
                  })}
                  {filteredStatements.length === 0 && (
                    <tr>
                      <td colSpan={7} className="empty" style={{ padding: 32 }}>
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
                      {renderStatementActionsTrigger(stmt)}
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

      {actionMenuStatementId && createPortal(
        (() => {
          const stmt = statements.find((item) => item.id === actionMenuStatementId);
          if (!stmt) return null;
          return (
            <div
              id={`statement-actions-${stmt.id}`}
              className="statement-actions-popover"
              role="group"
              aria-label={`Actions for ${stmt.original_filename}`}
              style={{ top: actionMenuPosition.top, left: actionMenuPosition.left }}
              onClick={(event) => event.stopPropagation()}
            >
              <a
                href={api.statementOriginalUrl(stmt.id, false)}
                target="_blank"
                rel="noreferrer"
                className="statement-actions-item"
                onClick={() => setActionMenuStatementId(null)}
              >
                <DownloadIcon size={14} />
                <span>Original</span>
              </a>
              {stmt.has_unlocked_file && (
                <a
                  href={api.statementUnlockedUrl(stmt.id, false)}
                  target="_blank"
                  rel="noreferrer"
                  className="statement-actions-item"
                  onClick={() => setActionMenuStatementId(null)}
                >
                  <DownloadIcon size={14} />
                  <span>Unlocked</span>
                </a>
              )}
              <button
                type="button"
                className="statement-actions-item danger"
                onClick={() => {
                  setActionMenuStatementId(null);
                  setConfirmNotStatementTarget(stmt);
                }}
              >
                <IconFileOff size={14} />
                <span>Dismiss</span>
              </button>
            </div>
          );
        })(),
        document.body
      )}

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
