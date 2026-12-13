import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  api,
  type Account,
  type Bill,
  type CashflowRunway,
  type CategoryTree,
  type DataIssueType,
  type FinancialTrends,
  type GmailMessageView,
  type Overview,
  type StatementReleaseSchedule,
  type Subscription,
  type Transaction,
} from "../api";
import FinancialTrendModal, { type TrendMetricType } from "../components/FinancialTrendModal";
import LedgerIntelligencePanel from "../components/LedgerIntelligencePanel";
import TransactionDetailModal from "../components/TransactionDetailModal";
import ClassifyPanel from "../components/ClassifyPanel";
import EmailViewerModal from "../components/EmailViewerModal";
import FlagIssueModal from "../components/FlagIssueModal";
import AccountBadge from "../components/common/AccountBadge";
import SurfaceCard from "../components/common/SurfaceCard";
import RecurringCalendarCard from "../components/overview/RecurringCalendarCard";
import BalanceHeroCard from "../components/overview/BalanceHeroCard";
import BankDetailCards from "../components/overview/BankDetailCards";
import RecentTransactionsFeed from "../components/overview/RecentTransactionsFeed";
import { useToast } from "../hooks/useToast";
import { formatCompactMoney, formatDate, formatMoney } from "../format";
import { computeDerivedRunway, type RunwayMode } from "../utils/cashflowRunway";

function getGreetingStrings() {
  const now = new Date();
  const hour = now.getHours();
  const greeting = hour < 12 ? "GOOD MORNING" : hour < 17 ? "GOOD AFTERNOON" : "GOOD EVENING";

  const day = now.getDate();
  const rem100 = day % 100;
  let suffix = "TH";
  if (rem100 < 11 || rem100 > 13) {
    if (day % 10 === 1) suffix = "ST";
    else if (day % 10 === 2) suffix = "ND";
    else if (day % 10 === 3) suffix = "RD";
  }
  const monthName = now.toLocaleDateString("en-US", { month: "long" }).toUpperCase();
  const weekday = now.toLocaleDateString("en-US", { weekday: "long" }).toUpperCase();

  return {
    greeting,
    dateLine: `IT'S ${day}${suffix} OF ${monthName}, A ${weekday}`,
  };
}

function OverviewSkeleton() {
  return (
    <div className="overview-page" aria-hidden="true">
      <div className="fold-bento-grid">
        {/* Left column dark calendar skeleton */}
        <div className="fold-bento-left">
          <aside className="recurring-bento-card">
            <div className="recurring-cal-dark" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="skeleton-box" style={{ width: 130, height: 12, opacity: 0.25 }} />
                <span className="skeleton-box" style={{ width: 24, height: 24, borderRadius: 8, opacity: 0.25 }} />
              </div>
              <span className="skeleton-box" style={{ width: "100%", height: 34, borderRadius: 10, opacity: 0.2 }} />
              <div style={{ display: "grid", gridTemplateColumns: "repeat(7, 1fr)", gap: 6, marginTop: 4 }}>
                {Array.from({ length: 28 }).map((_, i) => (
                  <span key={i} className="skeleton-box" style={{ height: 24, borderRadius: 7, opacity: 0.16 }} />
                ))}
              </div>
            </div>
            <div className="recurring-list-body" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <span className="skeleton-box" style={{ width: "100%", height: 52, borderRadius: 12 }} />
              <span className="skeleton-box" style={{ width: "100%", height: 52, borderRadius: 12 }} />
            </div>
          </aside>
        </div>

        {/* Center column skeleton */}
        <div className="fold-bento-center">
          <div className="fold-greeting-row">
            <div>
              <span className="skeleton-box" style={{ display: "block", width: 96, height: 11, marginBottom: 6 }} />
              <span className="skeleton-box" style={{ display: "block", width: 240, height: 18 }} />
            </div>
          </div>
          <div className="overview-center-kpis">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="flow-metric-card" style={{ gap: 8 }}>
                <span className="skeleton-box" style={{ width: 88, height: 11 }} />
                <span className="skeleton-box" style={{ width: 120, height: 24 }} />
                <span className="skeleton-box" style={{ width: 110, height: 11 }} />
              </div>
            ))}
          </div>
          <div className="skeleton-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between" }}>
              <span className="skeleton-box" style={{ width: 110, height: 12 }} />
              <span className="skeleton-box" style={{ width: 130, height: 24, borderRadius: 10 }} />
            </div>
            <span className="skeleton-box" style={{ width: 180, height: 32 }} />
            <span className="skeleton-box" style={{ width: "100%", height: 126, borderRadius: 12 }} />
          </div>
          <div className="bank-accounts-bar">
            <span className="skeleton-box" style={{ width: 160, height: 12 }} />
            <div className="bank-liquidity-split-grid">
              <span className="skeleton-box" style={{ height: 54, borderRadius: 12 }} />
              <span className="skeleton-box" style={{ height: 54, borderRadius: 12 }} />
            </div>
          </div>
        </div>

        {/* Right column recent tx skeleton */}
        <div className="fold-bento-right">
          <aside className="recent-tx-panel">
            <div className="recent-tx-header">
              <span className="skeleton-box" style={{ width: 130, height: 12 }} />
              <span className="skeleton-box" style={{ width: 44, height: 12 }} />
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 8 }}>
              {Array.from({ length: 6 }).map((_, i) => (
                <div key={i} className="recent-tx-card" style={{ cursor: "default", gap: 8 }}>
                  <div className="recent-tx-top">
                    <span className="skeleton-box" style={{ width: "58%", height: 13 }} />
                    <span className="skeleton-box" style={{ width: 42, height: 11 }} />
                  </div>
                  <div className="recent-tx-bottom">
                    <span className="skeleton-box" style={{ width: 68, height: 14 }} />
                    <span className="skeleton-box" style={{ width: 54, height: 18, borderRadius: 9999 }} />
                  </div>
                </div>
              ))}
            </div>
          </aside>
        </div>
      </div>
    </div>
  );
}

export default function OverviewPage() {
  const navigate = useNavigate();
  const { showToast } = useToast();

  const currentYear = new Date().getFullYear();
  const currentMonth = new Date().getMonth() + 1;
  const [date, setDate] = useState({ year: currentYear, month: currentMonth });

  const [overview, setOverview] = useState<Overview | null>(null);
  const [runway, setRunway] = useState<CashflowRunway | null>(null);
  const [runwayMode, setRunwayMode] = useState<RunwayMode>("carryover");
  const [simulatedTransfer, setSimulatedTransfer] = useState<number>(0);
  const [cardPreSalaryOverrides, setCardPreSalaryOverrides] = useState<Record<string, boolean>>({});
  const [applyAuditPreview, setApplyAuditPreview] = useState<boolean>(false);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [selectedAccountIds, setSelectedAccountIds] = useState<Set<string>>(new Set());
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([]);
  const [bills, setBills] = useState<Bill[]>([]);
  const [statementReleases, setStatementReleases] = useState<StatementReleaseSchedule[]>([]);
  const [categories, setCategories] = useState<CategoryTree[]>([]);
  const [recentTransactions, setRecentTransactions] = useState<Transaction[]>([]);
  const [txLoading, setTxLoading] = useState(false);

  const [txTypeFilter, setTxTypeFilter] = useState<"all" | "debit" | "credit" | "needs_review">("all");
  const [txAccountFilter, setTxAccountFilter] = useState<string>("");

  const [loading, setLoading] = useState(true);
  const [runwayLoading, setRunwayLoading] = useState(true);
  const [accountsLoading, setAccountsLoading] = useState(true);
  const [recurringLoading, setRecurringLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const loadSeqRef = useRef(0);
  const [showAllLiving, setShowAllLiving] = useState(false);
  const [hoveredDay, setHoveredDay] = useState<{ day: number; dateStr: string; spent: number; count: number } | null>(null);

  // Financial trend modal & inline hero chart trends
  const [trendModalOpen, setTrendModalOpen] = useState(false);
  const [trendMetric, setTrendMetric] = useState<TrendMetricType>("spent");
  const [financialTrends, setFinancialTrends] = useState<FinancialTrends | null>(null);
  const [trendsLoading, setTrendsLoading] = useState(false);
  const [trendsError, setTrendsError] = useState<string | null>(null);

  // Transaction Detail / Classify / Email / Flag Modals
  const [detailTx, setDetailTx] = useState<Transaction | null>(null);
  const [classifyTx, setClassifyTx] = useState<Transaction | null>(null);
  const [classifySaving, setClassifySaving] = useState(false);
  const [classifyError, setClassifyError] = useState<string | null>(null);

  const [emailModalOpen, setEmailModalOpen] = useState(false);
  const [emailLoading, setEmailLoading] = useState(false);
  const [emailError, setEmailError] = useState<string | null>(null);
  const [emailMessage, setEmailMessage] = useState<GmailMessageView | null>(null);
  const [emailTxId, setEmailTxId] = useState<string | null>(null);

  const [flagTx, setFlagTx] = useState<Transaction | null>(null);
  const [flagSaving, setFlagSaving] = useState(false);
  const [flagError, setFlagError] = useState<string | null>(null);

  const loadRecentTransactions = useCallback(async () => {
    setTxLoading(true);
    try {
      const res = await api.transactions({
        limit: 12,
        sort_by: "date",
        sort_dir: "desc",
        direction: txTypeFilter === "debit" || txTypeFilter === "credit" ? txTypeFilter : undefined,
        needs_review: txTypeFilter === "needs_review" ? true : undefined,
        account: txAccountFilter || undefined,
      });
      setRecentTransactions(res.items || []);
    } catch {
      // keep existing items on transient failure
    } finally {
      setTxLoading(false);
    }
  }, [txTypeFilter, txAccountFilter]);

  const loadDashboardData = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setRunwayLoading(true);
    setAccountsLoading(true);
    setRecurringLoading(true);
    setShowAllLiving(false);

    // Tier 1: Fast core metrics & chart data (~35ms) renders page immediately
    const corePromise = Promise.all([
      api.overview(date.year, date.month),
      api.financialTrends(6, date.year, date.month).catch(() => null),
      api.categories().catch(() => ({ items: [] as CategoryTree[] })),
    ])
      .then(([overviewRes, trendsRes, catsRes]) => {
        if (loadSeqRef.current !== seq) return;
        setOverview(overviewRes);
        if (trendsRes) setFinancialTrends(trendsRes);
        setCategories(catsRes.items || []);
        setError(null);
      })
      .catch((err) => {
        if (loadSeqRef.current !== seq) return;
        setError(err instanceof Error ? err.message : "Failed to load dashboard");
      })
      .finally(() => {
        if (loadSeqRef.current === seq) setLoading(false);
      });

    // Tier 2: Heavier ledger/CC/recurring rails stream in progressively without blocking first paint
    const runwayPromise = api
      .cashflowRunway(date.year, date.month)
      .catch(() => null)
      .then((runwayRes) => {
        if (loadSeqRef.current !== seq) return;
        setRunway(runwayRes);
      })
      .finally(() => {
        if (loadSeqRef.current === seq) setRunwayLoading(false);
      });

    const accountsPromise = api
      .accounts()
      .catch(() => ({ net_worth: 0, assets: 0, liabilities: 0, accounts: [] as Account[] }))
      .then((accountsRes) => {
        if (loadSeqRef.current !== seq) return;
        setAccounts(accountsRes.accounts || []);
        setSelectedAccountIds((prev) => {
          if (prev.size > 0) return prev;
          const activeAccounts = (accountsRes.accounts || []).filter((a) => a.status !== "closed");
          const assets = activeAccounts.filter((a) => a.is_asset);
          const pool = assets.length > 0 ? assets : activeAccounts;
          return new Set(pool.map((a) => a.id));
        });
      })
      .finally(() => {
        if (loadSeqRef.current === seq) setAccountsLoading(false);
      });

    const recurringPromise = api
      .getRecurring(date.year, date.month)
      .catch(() => ({
        subscriptions: [],
        bills: [],
        statement_releases: [],
        detected: [],
      }))
      .then((recurringRes) => {
        if (loadSeqRef.current !== seq) return;
        setSubscriptions(recurringRes.subscriptions || []);
        setBills(recurringRes.bills || []);
        setStatementReleases(recurringRes.statement_releases || []);
      })
      .finally(() => {
        if (loadSeqRef.current === seq) setRecurringLoading(false);
      });

    await Promise.all([corePromise, runwayPromise, accountsPromise, recurringPromise]);
  }, [date.year, date.month]);

  useEffect(() => {
    void loadDashboardData();
  }, [loadDashboardData]);

  useEffect(() => {
    void loadRecentTransactions();
  }, [loadRecentTransactions]);

  useEffect(() => {
    const handleSync = () => {
      void loadDashboardData();
      void loadRecentTransactions();
    };
    window.addEventListener("mymonee:sync-completed", handleSync);
    return () => window.removeEventListener("mymonee:sync-completed", handleSync);
  }, [loadDashboardData, loadRecentTransactions]);

  function openTrend(metric: TrendMetricType) {
    setTrendMetric(metric);
    setTrendModalOpen(true);
    setTrendsLoading(true);
    setTrendsError(null);
    api
      .financialTrends(12, date.year, date.month)
      .then((t) => setFinancialTrends(t))
      .catch((err: Error) => setTrendsError(err.message))
      .finally(() => setTrendsLoading(false));
  }

  const handleToggleAccount = (id: string) => {
    setSelectedAccountIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        if (next.size > 1) next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const handleToggleCardPreSalary = useCallback((accountId: string, preSalary: boolean) => {
    setCardPreSalaryOverrides((prev) => ({ ...prev, [accountId]: preSalary }));
  }, []);

  const derivedRunway = useMemo(
    () =>
      computeDerivedRunway(runway, {
        mode: runwayMode,
        simulatedTransfer,
        cardPreSalaryOverrides,
        applyAuditPreview,
      }),
    [runway, runwayMode, simulatedTransfer, cardPreSalaryOverrides, applyAuditPreview]
  );

  const handleViewEmail = async (tx: Transaction) => {
    if (!tx.source_email_id) return;
    setEmailTxId(tx.id);
    setEmailModalOpen(true);
    setEmailLoading(true);
    setEmailError(null);
    setEmailMessage(null);
    try {
      const msg = await api.fetchGmailMessage(tx.source_email_id);
      setEmailMessage(msg);
    } catch (err) {
      setEmailError(err instanceof Error ? err.message : "Could not load email");
    } finally {
      setEmailLoading(false);
    }
  };

  const daysInMonth = new Date(date.year, date.month, 0).getDate();
  const prevMonthName = new Date(date.year, date.month - 2, 1).toLocaleDateString("en-GB", { month: "short" });
  const { greeting, dateLine } = useMemo(() => getGreetingStrings(), []);

  const dailyMap = useMemo(() => {
    const map = new Map<string, number>();
    if (overview?.daily_spending) {
      for (const d of overview.daily_spending) {
        map.set(d.date, d.spent);
      }
    }
    return map;
  }, [overview]);

  const dailyCountMap = useMemo(() => {
    const map = new Map<string, number>();
    if (overview?.daily_spending) {
      for (const d of overview.daily_spending) {
        map.set(d.date, d.count || (d.spent > 0 ? 1 : 0));
      }
    }
    return map;
  }, [overview]);

  const fullDailyData = useMemo(() => {
    const data: Array<{ day: number; dateStr: string; spent: number; count: number }> = [];
    for (let day = 1; day <= daysInMonth; day++) {
      const padM = String(date.month).padStart(2, "0");
      const padD = String(day).padStart(2, "0");
      const dateStr = `${date.year}-${padM}-${padD}`;
      data.push({
        day,
        dateStr,
        spent: dailyMap.get(dateStr) || 0,
        count: dailyCountMap.get(dateStr) || 0,
      });
    }
    return data;
  }, [daysInMonth, date.year, date.month, dailyMap, dailyCountMap]);

  if (error) return <p className="error">Could not load overview: {error}</p>;
  if (!overview && loading) {
    return <OverviewSkeleton />;
  }
  if (!overview) return null;

  const maxDaily = fullDailyData.length > 0 ? Math.max(1, ...fullDailyData.map((d) => d.spent)) : 1;
  const avgDaily = daysInMonth > 0 ? overview.summary.spent / daysInMonth : 0;

  const commitmentCategories = overview.category_breakdown.filter(
    (c) =>
      ["essential", "financial", "commitment"].includes(c.expense_type || "") ||
      ["loans", "loan", "fees & interest", "fees-interest", "emi", "family"].includes(c.category.toLowerCase())
  );
  const livingCategories = overview.category_breakdown.filter(
    (c) => !commitmentCategories.some((cc) => cc.category_id === c.category_id) && c.total > 0
  );

  const livingTotal = livingCategories.reduce((acc, c) => acc + c.total, 0);
  const commitmentTotal = commitmentCategories.reduce((acc, c) => acc + c.total, 0);
  const breakdownSum = Math.max(1, livingTotal + commitmentTotal);
  const livingPct = (livingTotal / breakdownSum) * 100;
  const commitmentPct = (commitmentTotal / breakdownSum) * 100;
  const selectedMonthShort = new Date(date.year, date.month - 1, 1).toLocaleDateString("en-IN", { month: "short" });
  const savingsRatePct =
    overview.summary.income > 0
      ? (overview.summary.net_cash_flow / overview.summary.income) * 100
      : null;
  const topMerchantsSlice = overview.top_merchants.slice(0, 5);
  const maxMerchantTotal = Math.max(1, ...topMerchantsSlice.map((m) => m.total));
  const accountSlice = overview.account_breakdown.slice(0, 5);
  const accountPalette = ["var(--accent-navy)", "var(--accent-teal)", "var(--accent-orange)", "#6366F1", "var(--ink-muted)"];
  const top2AccountPct = accountSlice.slice(0, 2).reduce((acc, a) => acc + a.percentage, 0);

  const monthParamFrom = `${date.year}-${String(date.month).padStart(2, "0")}-01`;
  const monthParamTo = `${date.year}-${String(date.month).padStart(2, "0")}-${String(daysInMonth).padStart(2, "0")}`;

  function renderCategoryList(cats: Overview["category_breakdown"], totalSum: number, isLivingGroup = false) {
    if (cats.length === 0) {
      return (
        <p className="empty" style={{ fontSize: "0.85rem", padding: "12px 0" }}>
          None recorded
        </p>
      );
    }
    const maxCat = Math.max(1, ...cats.map((c) => c.total));
    const displayCats = isLivingGroup && !showAllLiving ? cats.slice(0, 5) : cats;

    return (
      <div className="category-list" style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
        {displayCats.map((c) => {
          const groupPct = totalSum > 0 ? (c.total / totalSum) * 100 : 0;
          return (
            <div
              key={c.category_id}
              className="overview-category-row"
              title={`View ${c.category} deep dive analytics`}
              onClick={() => {
                navigate(`/analytics/category/${encodeURIComponent(c.category_id)}?year=${date.year}&month=${date.month}&range=6m`);
              }}
            >
              <div
                className="category-name"
                style={{
                  fontWeight: 600,
                  fontSize: "0.86rem",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  color: "var(--ink)",
                }}
              >
                {c.category}
              </div>
              <div
                className="bar-track"
                style={{
                  height: "7px",
                  backgroundColor: "var(--surface-subtle)",
                  borderRadius: "var(--radius-pill)",
                  overflow: "hidden",
                }}
              >
                <div
                  className="bar-fill"
                  style={{
                    width: `${Math.min(100, (c.total / maxCat) * 100)}%`,
                    height: "100%",
                    borderRadius: "var(--radius-pill)",
                    backgroundColor: isLivingGroup ? "var(--accent-navy)" : "var(--accent-orange)",
                    transition: "width 0.3s ease",
                  }}
                />
              </div>
              <div
                className="category-total"
                style={{
                  display: "flex",
                  gap: "10px",
                  alignItems: "baseline",
                  justifyContent: "flex-end",
                  fontVariantNumeric: "tabular-nums",
                  whiteSpace: "nowrap",
                }}
              >
                <span style={{ color: "var(--ink-muted)", fontSize: "0.76rem", fontWeight: 500 }}>
                  {groupPct.toFixed(1)}%
                </span>
                <span style={{ fontWeight: 700, fontSize: "0.88rem", color: "var(--ink)" }}>
                  {formatMoney(c.total, overview!.currency)}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    );
  }

  return (
    <div className="overview-page" style={{ animation: "rise 0.35s ease both" }}>
      {/* ─────────────────────────────────────────────────────────────────── */}
      {/* 3-COLUMN FOLD-STYLE DESKTOP BENTO GRID                              */}
      {/* ─────────────────────────────────────────────────────────────────── */}
      <div className="fold-bento-grid">
        {/* Left Column: Dark Navy Calendar + Integrated Month Scroll Picker */}
        <div className="fold-bento-left">
          <RecurringCalendarCard
            subscriptions={subscriptions}
            bills={bills}
            statementReleases={statementReleases}
            salaryReset={
              runway
                ? {
                    date: runway.salary_cycle.next_salary_date,
                    amount: runway.salary_cycle.expected_next_salary,
                    daysRemaining: runway.salary_cycle.days_remaining,
                  }
                : null
            }
            remainingPreSalaryDue={derivedRunway?.remainingPreSalaryDue ?? null}
            currency={overview.currency}
            year={date.year}
            month={date.month}
            onChangeMonth={(y, m) => setDate({ year: y, month: m })}
            loading={recurringLoading}
          />
        </div>

        {/* Center Column: Greeting + Total Balance Hero + Bank Cards */}
        <div className="fold-bento-center">
          <div className="fold-greeting-row">
            <div>
              <div className="fold-greeting-eyebrow">{greeting},</div>
              <h1 className="fold-greeting-date">{dateLine}</h1>
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              {runway && runway.audit_notes.length > 0 && (
                <button
                  type="button"
                  className={`overview-audit-pill ${applyAuditPreview ? "applied" : ""}`}
                  onClick={() => setApplyAuditPreview((v) => !v)}
                  title={runway.audit_notes.map((n) => n.detail).join(" | ")}
                >
                  <span>{applyAuditPreview ? "✓" : "⚠"}</span>
                  <span>
                    {applyAuditPreview
                      ? `Previewing +${formatMoney(derivedRunway?.auditBonusApplied || 0, overview.currency)} cheque fix`
                      : `${runway.audit_notes.length} cheque direction note (+${formatCompactMoney(
                          runway.audit_notes.reduce((s, n) => s + n.balance_impact, 0),
                          overview.currency
                        )})`}
                  </span>
                </button>
              )}

              {overview.review.needs_review_count > 0 && (
                <Link
                  to={`/review?date_from=${monthParamFrom}&date_to=${monthParamTo}`}
                  className="overview-review-pill"
                  role="status"
                  title="Review transactions needing classification"
                >
                  <span aria-hidden="true">⚠</span>
                  <span>
                    <strong>{overview.review.needs_review_count}</strong> to classify (
                    {formatMoney(overview.review.needs_review_amount, overview.currency)})
                  </span>
                  <span className="overview-review-pill-cta">Review →</span>
                </Link>
              )}

              {(date.year !== currentYear || date.month !== currentMonth) && (
                <button
                  type="button"
                  className="btn quiet"
                  onClick={() => setDate({ year: currentYear, month: currentMonth })}
                  style={{
                    fontSize: "var(--text-2xs)",
                    fontWeight: 600,
                    padding: "4px 10px",
                    borderRadius: "var(--radius-full)",
                    border: "1px solid var(--border)",
                    background: "var(--surface)",
                    color: "var(--ink-secondary)",
                  }}
                  title="Jump back to current month"
                >
                  Viewing{" "}
                  {new Date(date.year, date.month - 1, 1).toLocaleDateString("en-IN", {
                    month: "short",
                    year: "numeric",
                  })}{" "}
                  · Reset
                </button>
              )}
            </div>
          </div>

          {/* 3-Up KPI Strip inside Center Column */}
          {runwayLoading && !runway ? (
            <div className="overview-center-kpis" aria-hidden="true">
              {Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="flow-metric-card" style={{ gap: 8 }}>
                  <span className="skeleton-box" style={{ width: 88, height: 11 }} />
                  <span className="skeleton-box" style={{ width: 120, height: 24 }} />
                  <span className="skeleton-box" style={{ width: 110, height: 11 }} />
                </div>
              ))}
            </div>
          ) : runway && derivedRunway ? (
            <div className="overview-center-kpis">
              <div className="flow-metric-card runway-primary-kpi">
                <div className="flow-metric-header">
                  <span className="flow-metric-label">Safe to Spend</span>
                  <div className="runway-mini-switch" role="group" aria-label="Safe to spend horizon">
                    <button
                      type="button"
                      className={runwayMode === "carryover" ? "active" : ""}
                      onClick={() => setRunwayMode("carryover")}
                      title="Hold back reserve so next salary isn't squeezed by post-salary CC bills"
                    >
                      Jan-Safe
                    </button>
                    <button
                      type="button"
                      className={runwayMode === "cashonly" ? "active" : ""}
                      onClick={() => setRunwayMode("cashonly")}
                      title="Pure operating cash minus remaining pre-salary bills"
                    >
                      This-Mo
                    </button>
                  </div>
                </div>
                <div
                  className="flow-metric-amount"
                  style={{
                    color:
                      derivedRunway.headlineSafe < 0
                        ? "var(--debit)"
                        : derivedRunway.headlineSafe >= 20000
                          ? "var(--credit)"
                          : "var(--ink)",
                  }}
                >
                  {formatMoney(derivedRunway.headlineSafe, overview.currency)}
                </div>
                <div className="flow-metric-hint">
                  {formatMoney(derivedRunway.dailySafe, overview.currency)}/day
                  {runwayMode === "carryover" && derivedRunway.carryoverHoldback > 0
                    ? ` · holds ${formatCompactMoney(derivedRunway.carryoverHoldback, overview.currency)}`
                    : ` · ${derivedRunway.daysRemaining}d to reset`}
                </div>
              </div>

              <div className="flow-metric-card">
                <div className="flow-metric-header">
                  <span className="flow-metric-label">Operating Cash</span>
                  <span className="runway-kpi-tag navy">
                    {runway.balances.operating_accounts[0]?.name.replace(/\s+Bank$/i, "") || "Checking"}
                  </span>
                </div>
                <div className="flow-metric-amount">
                  {formatMoney(derivedRunway.operatingCash, overview.currency)}
                </div>
                <div className="flow-metric-hint">
                  −{formatMoney(derivedRunway.remainingPreSalaryDue, overview.currency)} bills before reset
                </div>
              </div>

              <div className="flow-metric-card savings-reserve-kpi">
                <div className="flow-metric-header">
                  <span className="flow-metric-label">Savings Reserve</span>
                  <span className={`runway-kpi-tag ${simulatedTransfer > 0 ? "warn" : "green"}`}>
                    {simulatedTransfer > 0
                      ? `−${formatCompactMoney(simulatedTransfer, overview.currency)} sim`
                      : "Untouched"}
                  </span>
                </div>
                <div className="flow-metric-amount" style={{ color: "var(--credit)" }}>
                  {formatMoney(derivedRunway.savingsReserve, overview.currency)}
                </div>
                <div className="flow-metric-hint">
                  {runway.balances.savings_accounts.length > 0
                    ? `${runway.balances.savings_accounts.map((a) => a.name).join(" + ")} · Excluded`
                    : "Tag ICICI in Accounts → Reserve"}
                </div>
              </div>
            </div>
          ) : (
            <div className="overview-center-kpis">
              <button type="button" className="flow-metric-card" onClick={() => openTrend("spent")}>
                <div className="flow-metric-header">
                  <span className="flow-metric-label">Monthly Spend</span>
                  <span style={{ fontSize: "var(--text-2xs)", color: "var(--ink-muted)" }}>Trend ↗</span>
                </div>
                <div className="flow-metric-amount">{formatMoney(overview.summary.spent, overview.currency)}</div>
                <div className="flow-metric-hint">
                  {overview.month_comparison.spent_change_pct != null ? (
                    <span className={overview.month_comparison.spent_change_pct <= 0 ? "metric-delta up" : "metric-delta down"}>
                      {overview.month_comparison.spent_change_pct > 0 ? "↑" : "↓"}{" "}
                      {Math.abs(overview.month_comparison.spent_change_pct).toFixed(1)}% vs {prevMonthName}
                    </span>
                  ) : (
                    `${overview.summary.transaction_count} transactions`
                  )}
                </div>
              </button>

              <button type="button" className="flow-metric-card" onClick={() => openTrend("income")}>
                <div className="flow-metric-header">
                  <span className="flow-metric-label">Monthly Income</span>
                  <span style={{ fontSize: "var(--text-2xs)", color: "var(--ink-muted)" }}>Trend ↗</span>
                </div>
                <div className="flow-metric-amount" style={{ color: "var(--credit)" }}>
                  {formatMoney(overview.summary.income, overview.currency)}
                </div>
                <div className="flow-metric-hint">
                  {overview.month_comparison.income_change_pct != null ? (
                    <span className={overview.month_comparison.income_change_pct >= 0 ? "metric-delta up" : "metric-delta down"}>
                      {overview.month_comparison.income_change_pct >= 0 ? "↑" : "↓"}{" "}
                      {Math.abs(overview.month_comparison.income_change_pct).toFixed(1)}% vs {prevMonthName}
                    </span>
                  ) : (
                    "Pay-period attributed"
                  )}
                </div>
              </button>

              <button type="button" className="flow-metric-card" onClick={() => openTrend("cash_flow")}>
                <div className="flow-metric-header">
                  <span className="flow-metric-label">Net Cash Flow</span>
                  <span style={{ fontSize: "var(--text-2xs)", color: overview.summary.net_cash_flow >= 0 ? "var(--credit)" : "var(--debit)", fontWeight: 600 }}>
                    {overview.summary.net_cash_flow >= 0 ? "Healthy" : "Deficit"}
                  </span>
                </div>
                <div
                  className="flow-metric-amount"
                  style={{ color: overview.summary.net_cash_flow >= 0 ? "var(--credit)" : "var(--debit)" }}
                >
                  {overview.summary.net_cash_flow >= 0 ? "+" : ""}
                  {formatMoney(overview.summary.net_cash_flow, overview.currency)}
                </div>
                <div className="flow-metric-hint">
                  {savingsRatePct != null
                    ? `${savingsRatePct.toFixed(1)}% savings rate`
                    : "Income minus total spending"}
                </div>
              </button>
            </div>
          )}

          <BalanceHeroCard
            currency={overview.currency}
            overview={overview}
            trends={financialTrends}
            runway={runway}
            derivedRunway={derivedRunway}
            runwayMode={runwayMode}
            onToggleCardPreSalary={handleToggleCardPreSalary}
            onOpenTrendModal={openTrend}
          />

          <BankDetailCards
            accounts={accounts}
            selectedIds={selectedAccountIds}
            onToggleAccount={handleToggleAccount}
            currency={overview.currency}
            runway={runway}
            derivedRunway={derivedRunway}
            simulatedTransfer={simulatedTransfer}
            onSimulatedTransferChange={setSimulatedTransfer}
            loading={accountsLoading}
          />

          {runway && derivedRunway && (
            <section className="runway-bridge-card" aria-label="Cross-Cycle Horizon Bridge">
              <div className="runway-bridge-top">
                <span className="hero-col-eyebrow" style={{ margin: 0 }}>
                  2-Cycle Carryover Bridge ({derivedRunway.horizonDays}d Horizon)
                </span>
                <span className="runway-bridge-pace">
                  Horizon free: {formatMoney(derivedRunway.freeTwoMonths, overview.currency)} (~
                  {formatMoney(derivedRunway.twoMonthMonthlyPace, overview.currency)}/mo pace)
                </span>
              </div>
              <div className="runway-bridge-grid">
                <div className="runway-bridge-cell">
                  <span className="runway-bridge-lbl">Operating Now</span>
                  <span className="runway-bridge-val">{formatMoney(derivedRunway.operatingCash, overview.currency)}</span>
                </div>
                <div className="runway-bridge-cell">
                  <span className="runway-bridge-lbl">+ Next Salary</span>
                  <span className="runway-bridge-val" style={{ color: "var(--credit)" }}>
                    +{formatMoney(derivedRunway.expectedNextSalary, overview.currency)}
                  </span>
                </div>
                <div className="runway-bridge-cell">
                  <span className="runway-bridge-lbl">− CC + Pre-Reset</span>
                  <span className="runway-bridge-val" style={{ color: "var(--debit)" }}>
                    −{formatMoney(derivedRunway.remainingPreSalaryDue + derivedRunway.postSalaryCcCarryover, overview.currency)}
                  </span>
                </div>
                <div className="runway-bridge-cell">
                  <span className="runway-bridge-lbl">− Next Mo Fixed</span>
                  <span className="runway-bridge-val" style={{ color: "var(--debit)" }}>
                    −{formatMoney(derivedRunway.nextMonthFixedBaseline, overview.currency)}
                  </span>
                </div>
                <div className="runway-bridge-cell result">
                  <span className="runway-bridge-lbl">2-Mo Free Pool</span>
                  <span
                    className="runway-bridge-val"
                    style={{ color: derivedRunway.freeTwoMonths < 0 ? "var(--debit)" : "var(--credit)" }}
                  >
                    {formatMoney(derivedRunway.freeTwoMonths, overview.currency)}
                  </span>
                </div>
              </div>
            </section>
          )}
        </div>

        {/* Right Column: Recent Transactions Feed */}
        <div className="fold-bento-right">
          <RecentTransactionsFeed
            transactions={recentTransactions}
            accounts={accounts}
            loading={txLoading}
            currency={overview.currency}
            typeFilter={txTypeFilter}
            accountFilter={txAccountFilter}
            onTypeFilterChange={setTxTypeFilter}
            onAccountFilterChange={setTxAccountFilter}
            onSelectTransaction={(tx) => setDetailTx(tx)}
            onTagTransaction={(tx) => {
              setClassifyError(null);
              setClassifyTx(tx);
            }}
          />
        </div>
      </div>

      {/* Ledger Intelligence Signals */}
      <div style={{ marginBottom: "24px" }}>
        <LedgerIntelligencePanel
          onTransactionClick={(txId) => {
            navigate(`/transactions?q=${encodeURIComponent(txId)}`);
          }}
        />
      </div>

      {/* ─────────────────────────────────────────────────────────────────── */}
      {/* ANALYTICAL REGION: SPENDING BREAKDOWN & DAILY PATTERN               */}
      {/* ─────────────────────────────────────────────────────────────────── */}
      <div className="overview-analytical-grid">
        <SurfaceCard variant="standard" padding="md" style={{ display: "flex", flexDirection: "column" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: "16px" }}>
            <h2 className="card-title">Spending Breakdown</h2>
            <span style={{ fontSize: "0.8rem", color: "var(--ink-muted)", fontVariantNumeric: "tabular-nums" }}>
              {formatMoney(overview.summary.spent, overview.currency)} total
            </span>
          </div>

          {overview.category_breakdown.length === 0 ? (
            <p className="empty">No spending recorded for this month.</p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "16px", flex: 1 }}>
              {/* Slim 2-segment proportional bar */}
              <div>
                <div
                  style={{
                    display: "flex",
                    height: 9,
                    width: "100%",
                    gap: 3,
                    borderRadius: "var(--radius-full)",
                    overflow: "hidden",
                    background: "var(--surface-subtle)",
                  }}
                >
                  {livingTotal > 0 && (
                    <div
                      style={{
                        width: `${livingPct}%`,
                        background: "var(--accent-navy)",
                        borderRadius: commitmentTotal > 0 ? "9999px 0 0 9999px" : "9999px",
                      }}
                      title={`Consumer & Living: ${livingPct.toFixed(1)}% (${formatMoney(livingTotal, overview.currency)})`}
                    />
                  )}
                  {commitmentTotal > 0 && (
                    <div
                      style={{
                        width: `${commitmentPct}%`,
                        background: "var(--accent-orange)",
                        borderRadius: livingTotal > 0 ? "0 9999px 9999px 0" : "9999px",
                      }}
                      title={`Commitments & Loans: ${commitmentPct.toFixed(1)}% (${formatMoney(commitmentTotal, overview.currency)})`}
                    />
                  )}
                </div>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: 8,
                    marginTop: 7,
                    fontSize: "var(--text-2xs)",
                    fontVariantNumeric: "tabular-nums",
                    color: "var(--ink-secondary)",
                    fontWeight: 500,
                  }}
                >
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <span style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--accent-navy)" }} />
                    {livingPct.toFixed(1)}% Consumer &amp; Living ({formatMoney(livingTotal, overview.currency)})
                  </span>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <span style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--accent-orange)" }} />
                    {commitmentPct.toFixed(1)}% Commitments &amp; Loans ({formatMoney(commitmentTotal, overview.currency)})
                  </span>
                </div>
              </div>

              {/* 2-Column Split */}
              <div className="overview-breakdown-split">
                <div style={{ display: "flex", flexDirection: "column", justifyContent: "space-between", minWidth: 0 }}>
                  <div>
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        fontSize: "0.7rem",
                        fontWeight: 700,
                        letterSpacing: "0.08em",
                        textTransform: "uppercase",
                        color: "var(--ink-muted)",
                        marginBottom: "10px",
                      }}
                    >
                      <span>Consumer &amp; Living</span>
                      <span style={{ fontVariantNumeric: "tabular-nums" }}>{formatMoney(livingTotal, overview.currency)}</span>
                    </div>
                    {renderCategoryList(livingCategories, livingTotal, true)}
                  </div>
                  {livingCategories.length > 5 && (
                    <div style={{ marginTop: "10px" }}>
                      <button
                        type="button"
                        className="btn quiet"
                        onClick={() => setShowAllLiving((prev) => !prev)}
                        style={{ fontSize: "0.8rem", padding: "4px 8px" }}
                      >
                        {showAllLiving ? "Show top living categories ↑" : `View all ${livingCategories.length} categories →`}
                      </button>
                    </div>
                  )}
                </div>

                {commitmentCategories.length > 0 && (
                  <div className="overview-breakdown-commitments" style={{ display: "flex", flexDirection: "column", justifyContent: "space-between", minWidth: 0 }}>
                    <div>
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          fontSize: "0.7rem",
                          fontWeight: 700,
                          letterSpacing: "0.08em",
                          textTransform: "uppercase",
                          color: "var(--ink-muted)",
                          marginBottom: "10px",
                        }}
                      >
                        <span>Commitments &amp; Loans</span>
                        <span style={{ fontVariantNumeric: "tabular-nums" }}>{formatMoney(commitmentTotal, overview.currency)}</span>
                      </div>
                      {renderCategoryList(commitmentCategories, commitmentTotal, false)}
                    </div>
                    <div
                      style={{
                        marginTop: 12,
                        padding: "9px 11px",
                        borderRadius: "var(--radius-sm)",
                        background: "var(--accent-orange-soft)",
                        fontSize: "var(--text-2xs)",
                        lineHeight: 1.45,
                        color: "var(--ink-secondary)",
                      }}
                    >
                      <strong style={{ color: "var(--ink)" }}>{commitmentPct.toFixed(1)}%</strong> of {selectedMonthShort} spend is in fixed commitments, EMIs, and transfers.
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}
        </SurfaceCard>

        <SurfaceCard variant="standard" padding="md" style={{ display: "flex", flexDirection: "column" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: "16px" }}>
            <h2 className="card-title">Daily Spending</h2>
            <div style={{ fontSize: "0.8rem", color: "var(--ink-muted)", textAlign: "right", fontVariantNumeric: "tabular-nums" }}>
              Avg {formatCompactMoney(avgDaily, overview.currency)} / day · Peak {formatCompactMoney(maxDaily, overview.currency)}
            </div>
          </div>

          <div style={{ display: "flex", gap: "8px", height: "220px", marginTop: "8px" }}>
            <div
              style={{
                width: "48px",
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                alignItems: "flex-end",
                paddingRight: "8px",
                fontSize: "0.72rem",
                color: "var(--ink-muted)",
                userSelect: "none",
                fontVariantNumeric: "tabular-nums",
                paddingTop: "2px",
                paddingBottom: "2px",
                borderRight: "1px solid var(--border)",
              }}
            >
              <span>{formatCompactMoney(maxDaily, overview.currency)}</span>
              <span>{formatCompactMoney(maxDaily / 2, overview.currency)}</span>
              <span>{formatCompactMoney(0, overview.currency)}</span>
            </div>

            <div style={{ flex: 1, position: "relative", display: "flex", alignItems: "flex-end", gap: "2px", paddingTop: "8px", paddingBottom: "2px" }}>
              <div style={{ position: "absolute", left: 0, right: 0, top: "2px", borderTop: "1px dashed var(--border)", opacity: 0.6, pointerEvents: "none" }} />
              <div style={{ position: "absolute", left: 0, right: 0, top: "50%", borderTop: "1px dashed var(--border)", opacity: 0.6, pointerEvents: "none" }} />
              <div style={{ position: "absolute", left: 0, right: 0, bottom: "2px", borderTop: "1px solid var(--border)", pointerEvents: "none" }} />

              {avgDaily > 0 && maxDaily > 0 && (
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    right: 0,
                    bottom: `${Math.min(100, (avgDaily / maxDaily) * 100)}%`,
                    borderTop: "1px dashed var(--accent-teal)",
                    opacity: 0.7,
                    pointerEvents: "none",
                    zIndex: 2,
                  }}
                  title={`Daily average: ${formatMoney(avgDaily, overview.currency)}`}
                />
              )}

              {fullDailyData.map((d) => {
                const heightPct = maxDaily > 0 ? (d.spent / maxDaily) * 100 : 0;
                const hasSpend = d.spent > 0;
                const isHovered = hoveredDay?.day === d.day;
                return (
                  <div
                    key={d.day}
                    onMouseEnter={() => setHoveredDay(d)}
                    onMouseLeave={() => setHoveredDay(null)}
                    onClick={() => {
                      if (hasSpend) {
                        navigate(`/transactions?date_from=${d.dateStr}&date_to=${d.dateStr}`);
                      }
                    }}
                    style={{
                      flex: 1,
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "center",
                      justifyContent: "flex-end",
                      height: "100%",
                      position: "relative",
                      zIndex: isHovered ? 40 : 1,
                      cursor: hasSpend ? "pointer" : "default",
                    }}
                  >
                    {isHovered && hasSpend && (
                      <div
                        style={{
                          position: "absolute",
                          bottom: `calc(${Math.max(6, heightPct)}% + 8px)`,
                          background: "var(--surface)",
                          color: "var(--ink)",
                          border: "1px solid var(--border-strong)",
                          padding: "8px 12px",
                          borderRadius: "var(--radius-md)",
                          fontSize: "0.75rem",
                          fontVariantNumeric: "tabular-nums",
                          whiteSpace: "nowrap",
                          pointerEvents: "none",
                          zIndex: 50,
                          boxShadow: "var(--shadow-overlay)",
                          textAlign: "center",
                        }}
                      >
                        <div style={{ fontWeight: 600, color: "var(--ink)" }}>{formatDate(d.dateStr)}</div>
                        <div style={{ fontSize: "0.92rem", fontWeight: 700, color: "var(--accent-teal)", marginTop: 2, fontVariantNumeric: "tabular-nums" }}>
                          {formatMoney(d.spent, overview.currency)}
                        </div>
                        {d.count > 0 && (
                          <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)", marginTop: 2 }}>
                            {d.count} {d.count === 1 ? "transaction" : "transactions"} · click to view
                          </div>
                        )}
                      </div>
                    )}

                    <div
                      style={{
                        width: "100%",
                        height: hasSpend ? `${Math.max(4, heightPct)}%` : "0%",
                        backgroundColor: isHovered ? "var(--ink)" : "var(--accent-teal)",
                        borderRadius: "3px 3px 0 0",
                        opacity: hasSpend ? (isHovered ? 1 : 0.82) : 0.15,
                        transition: "height 0.2s ease, opacity 0.15s ease, background-color 0.15s ease",
                      }}
                    />
                  </div>
                );
              })}
            </div>
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              fontSize: "0.72rem",
              color: "var(--ink-muted)",
              paddingTop: "8px",
              marginLeft: "56px",
              userSelect: "none",
            }}
          >
            <span>Day 1</span>
            <span>Day 7</span>
            <span>Day 14</span>
            <span>Day 21</span>
            <span>Day 28</span>
            <span>Day {daysInMonth}</span>
          </div>
        </SurfaceCard>
      </div>

      {/* Outflow Details (Top Payees & Payment Methods) */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))", gap: "24px", marginBottom: "28px" }}>
        <SurfaceCard variant="standard" padding="md">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: "14px" }}>
            <h2 className="card-title">Top Outflows</h2>
            <span style={{ fontSize: "0.8rem", color: "var(--ink-muted)" }}>Top payees by volume</span>
          </div>
          {topMerchantsSlice.length === 0 ? (
            <p className="empty">No merchants recorded this month.</p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {topMerchantsSlice.map((m, i) => {
                const fillPct = Math.min(100, (m.total / maxMerchantTotal) * 100);
                return (
                  <div
                    key={m.merchant || i}
                    className="panel-hover"
                    style={{
                      position: "relative",
                      overflow: "hidden",
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      padding: "10px 12px",
                      border: "1px solid var(--border)",
                      cursor: "pointer",
                      borderRadius: "var(--radius-md)",
                    }}
                    onClick={() => {
                      navigate(`/transactions?date_from=${monthParamFrom}&date_to=${monthParamTo}&q=${encodeURIComponent(m.merchant || "")}`);
                    }}
                  >
                    <div
                      aria-hidden="true"
                      style={{
                        position: "absolute",
                        inset: "0 auto 0 0",
                        width: `${fillPct}%`,
                        background: "var(--surface-subtle)",
                        pointerEvents: "none",
                      }}
                    />
                    <div style={{ position: "relative", overflow: "hidden", textOverflow: "ellipsis", paddingRight: "16px" }}>
                      <div style={{ fontWeight: 600, fontSize: "0.9rem", color: "var(--ink)" }}>
                        {m.merchant || "Unidentified payee"}
                      </div>
                      <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)", marginTop: 2 }}>
                        {m.count} {m.count === 1 ? "transaction" : "transactions"}
                      </div>
                    </div>
                    <div style={{ position: "relative", fontWeight: 700, textAlign: "right", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", color: "var(--ink)" }}>
                      {formatMoney(m.total, overview.currency)}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </SurfaceCard>

        <SurfaceCard variant="standard" padding="md" style={{ display: "flex", flexDirection: "column", justifyContent: "space-between" }}>
          <div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: "14px" }}>
              <h2 className="card-title">Payment Methods</h2>
              <span style={{ fontSize: "0.8rem", color: "var(--ink-muted)" }}>Distribution of spend</span>
            </div>
            {accountSlice.length === 0 ? (
              <p className="empty">No account breakdown data available.</p>
            ) : (
              <>
                <div style={{ marginBottom: 12 }}>
                  <div
                    style={{
                      display: "flex",
                      height: 10,
                      width: "100%",
                      gap: 3,
                      borderRadius: "var(--radius-full)",
                      overflow: "hidden",
                      background: "var(--surface-subtle)",
                    }}
                  >
                    {accountSlice.map((a, idx) => (
                      <div
                        key={a.account || idx}
                        style={{
                          width: `${Math.max(2, a.percentage)}%`,
                          background: accountPalette[idx % accountPalette.length],
                        }}
                        title={`${a.account || "Unknown"}: ${a.percentage.toFixed(1)}%`}
                      />
                    ))}
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 9 }}>
                    {accountSlice.slice(0, 3).map((a, idx) => (
                      <span
                        key={a.account || idx}
                        style={{
                          display: "inline-flex",
                          alignItems: "center",
                          gap: 5,
                          padding: "2px 8px",
                          borderRadius: "var(--radius-full)",
                          background: "var(--surface-subtle)",
                          border: "1px solid var(--border)",
                          fontSize: "var(--text-2xs)",
                          fontVariantNumeric: "tabular-nums",
                          color: "var(--ink-secondary)",
                          fontWeight: 500,
                        }}
                      >
                        <span style={{ width: 7, height: 7, borderRadius: "50%", background: accountPalette[idx % accountPalette.length] }} />
                        <span>{a.account || "Unknown"}</span>
                        <strong style={{ color: "var(--ink)" }}>{a.percentage.toFixed(1)}%</strong>
                      </span>
                    ))}
                  </div>
                </div>

                <div style={{ display: "flex", flexDirection: "column" }}>
                  {accountSlice.map((a, i) => {
                    const isUnknown = !a.account || a.account === "Unknown";
                    return (
                      <div
                        key={a.account || i}
                        className="panel-hover"
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          padding: "10px 8px",
                          borderBottom: "1px solid var(--border)",
                          cursor: "pointer",
                          borderRadius: "var(--radius-sm)",
                        }}
                        onClick={() => {
                          navigate(`/transactions?date_from=${monthParamFrom}&date_to=${monthParamTo}&q=${encodeURIComponent(a.account || "")}`);
                        }}
                      >
                        <div>
                          <div style={{ fontWeight: 600, fontSize: "0.9rem", display: "flex", alignItems: "center", gap: "6px" }}>
                            {isUnknown ? (
                              <span style={{ color: "var(--warn)", fontSize: "var(--text-sm)", fontWeight: 600 }}>
                                ⚠ Unknown / Unlinked
                              </span>
                            ) : (
                              <AccountBadge accountName={a.account} logoSize={20} />
                            )}
                          </div>
                          <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)", marginTop: 2, fontVariantNumeric: "tabular-nums" }}>
                            {a.percentage.toFixed(1)}% of spending
                          </div>
                        </div>
                        <div style={{ fontWeight: 700, textAlign: "right", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", color: "var(--ink)" }}>
                          {formatMoney(a.total, overview.currency)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>
          {overview.account_breakdown.length > 0 && (
            <div
              style={{
                marginTop: 12,
                padding: "8px 12px",
                borderRadius: "var(--radius-sm)",
                background: "var(--surface-subtle)",
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                fontSize: "var(--text-2xs)",
                color: "var(--ink-muted)",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              <span>
                {overview.account_breakdown.length} active payment{" "}
                {overview.account_breakdown.length === 1 ? "instrument" : "instruments"}
              </span>
              {accountSlice.length >= 2 && (
                <strong style={{ color: "var(--ink-secondary)" }}>
                  {top2AccountPct.toFixed(1)}% concentrated in top 2
                </strong>
              )}
            </div>
          )}
        </SurfaceCard>
      </div>

      {/* Modals */}
      <FinancialTrendModal
        open={trendModalOpen}
        loading={trendsLoading}
        error={trendsError}
        trends={financialTrends}
        overview={overview}
        initialMetric={trendMetric}
        onClose={() => setTrendModalOpen(false)}
      />

      <TransactionDetailModal
        open={Boolean(detailTx)}
        transaction={detailTx}
        onClose={() => setDetailTx(null)}
        onClassify={(tx) => {
          setDetailTx(null);
          setClassifyError(null);
          setClassifyTx(tx);
        }}
        onViewEmail={(tx) => {
          void handleViewEmail(tx);
        }}
        onFlagIssue={(tx) => {
          setDetailTx(null);
          setFlagError(null);
          setFlagTx(tx);
        }}
      />

      <ClassifyPanel
        open={Boolean(classifyTx)}
        transactions={classifyTx ? [classifyTx] : []}
        categories={categories}
        saving={classifySaving}
        error={classifyError}
        onClose={() => setClassifyTx(null)}
        onSave={async (catId, subId, createRule, applyToPast) => {
          if (!classifyTx) return;
          setClassifySaving(true);
          setClassifyError(null);
          try {
            await api.classifyTransaction(classifyTx.id, {
              category_id: catId,
              subcategory_id: subId,
              create_rule: createRule,
              apply_to_past: applyToPast,
            });
            setClassifyTx(null);
            showToast("Transaction classified", "success");
            await Promise.all([loadRecentTransactions(), loadDashboardData()]);
          } catch (err) {
            setClassifyError(err instanceof Error ? err.message : "Failed to classify");
          } finally {
            setClassifySaving(false);
          }
        }}
        onExclude={async () => {
          if (!classifyTx) return;
          setClassifySaving(true);
          try {
            await api.excludeTransactions([classifyTx.id]);
            setClassifyTx(null);
            showToast("Excluded from spending", "success");
            await Promise.all([loadRecentTransactions(), loadDashboardData()]);
          } catch (err) {
            setClassifyError(err instanceof Error ? err.message : "Failed to exclude");
          } finally {
            setClassifySaving(false);
          }
        }}
        onReimburse={async () => {
          if (!classifyTx) return;
          setClassifySaving(true);
          try {
            await api.markReimbursed([classifyTx.id]);
            setClassifyTx(null);
            showToast("Marked as reimbursed", "success");
            await Promise.all([loadRecentTransactions(), loadDashboardData()]);
          } catch (err) {
            setClassifyError(err instanceof Error ? err.message : "Failed to mark reimbursed");
          } finally {
            setClassifySaving(false);
          }
        }}
        onFlag={(tx) => {
          setClassifyTx(null);
          setFlagError(null);
          setFlagTx(tx);
        }}
      />

      <EmailViewerModal
        open={emailModalOpen}
        loading={emailLoading}
        error={emailError}
        message={emailMessage}
        transactionId={emailTxId}
        onClose={() => setEmailModalOpen(false)}
      />

      <FlagIssueModal
        open={Boolean(flagTx)}
        transactions={flagTx ? [flagTx] : []}
        saving={flagSaving}
        error={flagError}
        onClose={() => setFlagTx(null)}
        onSubmit={async (body: {
          issue_type: DataIssueType;
          field_name?: string | null;
          suggested_value?: string | null;
          note?: string | null;
        }) => {
          if (!flagTx) return;
          setFlagSaving(true);
          setFlagError(null);
          try {
            await api.flagIssue(flagTx.id, body);
            setFlagTx(null);
            showToast("Data issue flagged", "success");
          } catch (err) {
            setFlagError(err instanceof Error ? err.message : "Failed to flag issue");
          } finally {
            setFlagSaving(false);
          }
        }}
      />
    </div>
  );
}
