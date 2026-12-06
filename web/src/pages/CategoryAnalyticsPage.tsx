import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, NavLink, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  api,
  type CategoryAnalytics,
  type CategoryTree,
} from "../api";
import { formatMoney, formatCompactMoney, formatDate } from "../format";
import { getCategoryIcon } from "../utils/categoryIcons";
import PageHeader from "../components/common/PageHeader";
import SurfaceCard from "../components/common/SurfaceCard";
import MetricCard from "../components/common/MetricCard";

const SUBCAT_PALETTE = [
  "#10b981", // Emerald
  "#6366f1", // Indigo
  "#f59e0b", // Amber
  "#ec4899", // Pink
  "#06b6d4", // Cyan
  "#8b5cf6", // Purple
  "#f97316", // Orange
  "#3b82f6", // Blue
  "#14b8a6", // Teal
  "#e11d48", // Rose
  "#64748b", // Slate
];

// Helper to format short month label e.g. "Aug '26" or "Mar '26"
function formatMonthLabelShort(monthStr: string): string {
  if (!monthStr || !monthStr.includes("-")) return monthStr;
  const [yearStr, monthNumStr] = monthStr.split("-");
  const year = parseInt(yearStr, 10);
  const monthNum = parseInt(monthNumStr, 10);
  if (isNaN(year) || isNaN(monthNum)) return monthStr;
  const date = new Date(year, monthNum - 1, 1);
  const monthName = date.toLocaleString("en-IN", { month: "short" });
  return `${monthName} '${yearStr.slice(2)}`;
}

// Helper to format full month label e.g. "Aug 2026"
function formatMonthLabelLong(monthStr: string): string {
  if (!monthStr || !monthStr.includes("-")) return monthStr;
  const [yearStr, monthNumStr] = monthStr.split("-");
  const year = parseInt(yearStr, 10);
  const monthNum = parseInt(monthNumStr, 10);
  if (isNaN(year) || isNaN(monthNum)) return monthStr;
  const date = new Date(year, monthNum - 1, 1);
  const monthName = date.toLocaleString("en-IN", { month: "short" });
  return `${monthName} ${yearStr}`;
}

// Helper to compute clean rounded Y-axis bounds & 4 evenly spaced ticks
function computeNiceScale(rawMax: number): { max: number; ticks: number[] } {
  const safeMax = Math.max(100, rawMax * 1.14);
  const targetStep = safeMax / 3;
  const pow10 = Math.pow(10, Math.floor(Math.log10(targetStep)));
  const norm = targetStep / pow10;
  const candidates = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
  const niceNorm = candidates.find((c) => c >= norm) ?? 10;
  const step = niceNorm * pow10;
  const max = step * 3;
  return { max, ticks: [0, step, step * 2, max] };
}

// Helper to compute smooth cubic bezier path for SVG line charts
function getSmoothCurvedPath(points: Array<{ x: number; y: number }>): string {
  if (points.length === 0) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  if (points.length === 2) return `M ${points[0].x} ${points[0].y} L ${points[1].x} ${points[1].y}`;

  let path = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[i === 0 ? 0 : i - 1];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[i + 2 < points.length ? i + 2 : i + 1];

    const cp1x = p1.x + (p2.x - p0.x) / 6;
    const cp1y = p1.y + (p2.y - p0.y) / 6;
    const cp2x = p2.x - (p3.x - p1.x) / 6;
    const cp2y = p2.y - (p3.y - p1.y) / 6;

    path += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
  }
  return path;
}

export default function CategoryAnalyticsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { categoryId: paramCatId } = useParams<{ categoryId?: string }>();
  const [searchParams, setSearchParams] = useSearchParams();

  const [categories, setCategories] = useState<CategoryTree[]>([]);
  const [catsLoading, setCatsLoading] = useState(true);

  const range = searchParams.get("range") || "6m";
  const yearParam = searchParams.get("year") ? parseInt(searchParams.get("year")!, 10) : undefined;
  const monthParam = searchParams.get("month") ? parseInt(searchParams.get("month")!, 10) : undefined;

  const [data, setData] = useState<CategoryAnalytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [viewMode, setViewMode] = useState<"stacked" | "line">("stacked");
  const [selectedMonth, setSelectedMonth] = useState<CategoryAnalytics["trend"][number] | null>(null);
  const [hoveredSubcat, setHoveredSubcat] = useState<string | null>(null);
  const [pinnedSubcat, setPinnedSubcat] = useState<string | null>(null);
  const [showAllMerchants, setShowAllMerchants] = useState(false);

  const activeSubcat = hoveredSubcat ?? pinnedSubcat;

  // Category Picker Modal State
  const [isPickerOpen, setIsPickerOpen] = useState(false);

  // Responsive chart width tracking
  const chartScrollRef = useRef<HTMLDivElement>(null);
  const [containerWidth, setContainerWidth] = useState<number>(() => {
    return typeof window !== "undefined"
      ? Math.min(960, Math.max(300, window.innerWidth - 48))
      : 960;
  });

  useEffect(() => {
    if (!chartScrollRef.current) return;
    const updateWidth = () => {
      if (chartScrollRef.current) {
        const w = chartScrollRef.current.clientWidth;
        if (w > 0) setContainerWidth(w);
      }
    };
    updateWidth();
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.round(entry.contentRect.width);
        if (w > 0) setContainerWidth(w);
      }
    });
    ro.observe(chartScrollRef.current);
    window.addEventListener("resize", updateWidth);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", updateWidth);
    };
  }, [viewMode, loading]);

  // 1. Fetch categories taxonomy
  useEffect(() => {
    let cancelled = false;
    setCatsLoading(true);
    api.categories()
      .then((res) => {
        if (cancelled) return;
        const validCats = res.items.filter((c) => c.slug !== "transfers");
        setCategories(validCats);
        // If no paramCatId in URL, default to first category (e.g. Food)
        if (!paramCatId && validCats.length > 0) {
          navigate(`/analytics/category/${validCats[0].id}?${searchParams.toString()}`, { replace: true });
        }
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setCatsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [paramCatId, navigate, searchParams]);

  // 2. Fetch Category Analytics
  useEffect(() => {
    if (!paramCatId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setSelectedMonth(null);

    api.categoryAnalytics(paramCatId, {
      range,
      year: yearParam,
      month: monthParam,
    })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        // Default selected month to latest month in trend
        if (res.trend.length > 0) {
          setSelectedMonth(res.trend[res.trend.length - 1]);
        }
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [paramCatId, range, yearParam, monthParam]);

  const activeCategory = useMemo(() => {
    return categories.find((c) => c.id === paramCatId) || (data ? {
      id: data.category.id,
      name: data.category.name,
      slug: data.category.slug,
      expense_type: data.category.expense_type || undefined,
      subcategories: [],
    } : null);
  }, [categories, paramCatId, data]);

  // Subcategory color map
  const subcatColors = useMemo(() => {
    const map = new Map<string, string>();
    if (!data) return map;
    data.subcategories.forEach((sub, idx) => {
      map.set(sub.id, SUBCAT_PALETTE[idx % SUBCAT_PALETTE.length]);
    });
    map.set("unassigned", "#94a3b8");
    return map;
  }, [data]);

  // Reset pinned subcategory if category changes
  useEffect(() => {
    setPinnedSubcat(null);
    setHoveredSubcat(null);
  }, [paramCatId]);

  // Trend scale, period average, and active series (total or focused subcategory)
  const periodAvg = useMemo(() => {
    if (!data || data.trend.length === 0) return 0;
    return data.trend.reduce((acc, m) => acc + m.total, 0) / data.trend.length;
  }, [data]);

  const focusedSubcatMeta = useMemo(() => {
    if (!data || !activeSubcat) return null;
    return data.subcategories.find((s) => s.id === activeSubcat) || null;
  }, [data, activeSubcat]);

  const trajectorySeries = useMemo(() => {
    if (!data) return [];
    const showSubSeries = viewMode === "line" && activeSubcat;
    return data.trend.map((m) => {
      if (!showSubSeries) return { month: m.month, value: m.total };
      const match = m.subcategories.find((s) => s.id === activeSubcat);
      return { month: m.month, value: match ? match.spend : 0 };
    });
  }, [data, viewMode, activeSubcat]);

  const rawStackedMax = data?.trend.length ? Math.max(100, ...data.trend.map((t) => t.total)) : 100;
  const rawSeriesMax =
    viewMode === "line" && trajectorySeries.length > 0
      ? Math.max(100, ...trajectorySeries.map((p) => p.value))
      : rawStackedMax;

  const stackedScale = useMemo(() => computeNiceScale(rawStackedMax), [rawStackedMax]);
  const lineScale = useMemo(() => computeNiceScale(rawSeriesMax), [rawSeriesMax]);

  // Comparison period label
  const comparisonLabel = useMemo(() => {
    if (!data) return "vs previous period";
    if (range === "1m" || data.period.months === 1) return "vs previous month";
    if (range === "3m") return "vs previous 3 months";
    if (range === "6m") return "vs previous 6 months";
    if (range === "12m") return "vs previous 12 months";
    if (range === "ytd") return "vs previous period";
    return `vs previous ${data.period.months} months`;
  }, [data, range]);

  // SVG Line Chart coordinates for line view mode with non-clipping left Y-axis & smooth curves
  const linePoints = useMemo(() => {
    if (!data || trajectorySeries.length === 0) {
      return {
        path: "",
        areaPath: "",
        dots: [],
        gridTicks: [],
        avgY: null as number | null,
        width: 960,
        height: 256,
        paddingLeft: 60,
        paddingRight: 34,
        paddingBottom: 34,
        isCompact: false,
      };
    }
    const count = trajectorySeries.length;
    const baseW =
      containerWidth > 0
        ? containerWidth
        : typeof window !== "undefined"
          ? Math.min(960, window.innerWidth - 48)
          : 960;
    const isCompact = baseW < 520;
    const minPointSpacing = isCompact ? 44 : 82;
    const width = Math.max(baseW, count * minPointSpacing);
    const height = 256;
    const paddingLeft = isCompact ? 50 : 62;
    const paddingRight = isCompact ? 26 : 44;
    const paddingTop = 40;
    const paddingBottom = 34;
    const usableW = Math.max(1, width - paddingLeft - paddingRight);
    const usableH = height - paddingTop - paddingBottom;

    const step = count > 1 ? usableW / (count - 1) : 0;
    const yMax = lineScale.max;

    const dots = trajectorySeries.map((item, idx) => {
      const x = count > 1 ? paddingLeft + idx * step : paddingLeft + usableW / 2;
      const clampedVal = Math.max(0, item.value);
      const y = height - paddingBottom - (yMax > 0 ? (clampedVal / yMax) * usableH : 0);
      return { x, y, month: item.month, total: item.value };
    });

    const path = getSmoothCurvedPath(dots);
    const lastDot = dots[dots.length - 1];
    const firstDot = dots[0];
    const baselineY = height - paddingBottom;
    const areaPath =
      dots.length > 1
        ? `${path} L ${lastDot.x.toFixed(1)} ${baselineY.toFixed(1)} L ${firstDot.x.toFixed(1)} ${baselineY.toFixed(1)} Z`
        : "";

    const gridTicks = lineScale.ticks.map((amount) => ({
      y: baselineY - (yMax > 0 ? (amount / yMax) * usableH : 0),
      amount,
    }));

    const showTotalAvg = !(viewMode === "line" && activeSubcat);
    const avgY =
      showTotalAvg && periodAvg > 0 && yMax > 0
        ? baselineY - (Math.min(yMax, periodAvg) / yMax) * usableH
        : null;

    return {
      path,
      areaPath,
      dots,
      gridTicks,
      avgY,
      width,
      height,
      paddingLeft,
      paddingRight,
      paddingBottom,
      isCompact,
    };
  }, [data, trajectorySeries, lineScale, periodAvg, viewMode, activeSubcat, containerWidth]);

  const handleRangeChange = (newRange: string) => {
    const next = new URLSearchParams(searchParams);
    next.set("range", newRange);
    setSearchParams(next);
  };

  const handleCategoryChange = (catId: string) => {
    setIsPickerOpen(false);
    navigate(`/analytics/category/${catId}?${searchParams.toString()}`);
  };

  // Group categories by expense type for the modal picker
  const groupedCategories = useMemo(() => {
    const groups: { [key: string]: CategoryTree[] } = {
      living: [],
      discretionary: [],
      investment: [],
      other: [],
    };
    categories.forEach((c) => {
      const type = c.expense_type || "other";
      if (groups[type]) {
        groups[type].push(c);
      } else {
        groups.other.push(c);
      }
    });
    return groups;
  }, [categories]);

  if (catsLoading && !activeCategory) {
    return <div className="empty" style={{ padding: "48px 0" }}>Loading category taxonomy…</div>;
  }

  if (error && !data) {
    return (
      <div style={{ maxWidth: 1060, margin: "0 auto", padding: "24px 0" }}>
        <p className="error">Failed to load category analytics: {error}</p>
        <Link to="/" className="btn quiet" style={{ marginTop: 12 }}>
          ← Back to Overview
        </Link>
      </div>
    );
  }

  // Drilldown date filters for Ledger
  const drilldownFrom = data?.period.start ? data.period.start.slice(0, 10) : "";
  const drilldownTo = data?.period.end ? data.period.end.slice(0, 10) : "";

  const displayedMerchants = data?.merchants
    ? (showAllMerchants ? data.merchants : data.merchants.slice(0, 5))
    : [];

  const subcategoriesCount = activeCategory?.subcategories.length || data?.subcategories.length || 0;
  const expenseTypeLabel = activeCategory?.expense_type || data?.category.expense_type || "Expense";

  const isCategoriesActive =
    location.pathname === "/categories" || location.pathname.startsWith("/analytics");

  return (
    <div className="category-analytics-page" style={{ width: "100%", animation: "rise 0.3s ease both" }}>
      <div className="subpage-pill-strip" role="navigation" aria-label="Cash flow views">
        <NavLink
          to="/categories"
          className={`subpage-pill-link ${isCategoriesActive ? "active" : ""}`}
        >
          Categories Deep Dive
        </NavLink>
        <NavLink to="/recurring" className="subpage-pill-link">
          Recurring &amp; Subscriptions
        </NavLink>
        <NavLink to="/merchants" className="subpage-pill-link">
          Merchants
        </NavLink>
      </div>

      {/* ───────────────────────────────────────────────────────────── */}
      {/* 1. PAGE HEADER & MATCHED CATEGORY / PERIOD CONTROLS           */}
      {/* ───────────────────────────────────────────────────────────── */}
      <PageHeader
        title="Category Deep Dive"
        subtitle={
          data ? (
            <>
              Breakdown across {activeCategory?.name || data.category.name}
              <span style={{ opacity: 0.4, margin: "0 6px" }}>·</span>
              <span>
                {formatDate(data.period.start)} – {formatDate(data.period.end)}
              </span>
            </>
          ) : (
            "Detailed category trend, subcategory split, and merchant breakdown."
          )
        }
        actions={
          <Link
            to="/"
            className="btn quiet"
            style={{
              height: 36,
              minHeight: 36,
              padding: "0 14px",
              borderRadius: "var(--radius-md)",
              fontSize: "0.84rem",
              fontWeight: 600,
              border: "1px solid var(--border)",
              background: "var(--surface)",
              color: "var(--ink-secondary)",
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              textDecoration: "none",
            }}
          >
            <span>←</span>
            <span>Overview</span>
          </Link>
        }
      />

      <header className="category-analytics-header">
        {/* Category Selector Pill (height-matched with range selector) */}
        <button
          type="button"
          className="category-selector-btn"
          onClick={() => setIsPickerOpen(true)}
          aria-label={`Change Category, current: ${activeCategory?.name || "Category"}`}
        >
          <span className="category-selector-main">
            <span className="category-selector-icon-badge" aria-hidden="true">
              {getCategoryIcon(activeCategory?.name || "", activeCategory?.expense_type)}
            </span>
            <span className="category-selector-title">
              {activeCategory?.name || "Select Category"}
            </span>
            <span className="category-selector-meta">
              <span className="category-type-tag">{expenseTypeLabel}</span>
              <span className="category-meta-dot">·</span>
              <span>{subcategoriesCount} {subcategoriesCount === 1 ? "subcategory" : "subcategories"}</span>
            </span>
          </span>
          <span className="category-selector-chevron" aria-hidden="true">
            ▾
          </span>
        </button>

        {/* Period Range Selector Pill (height-matched with category selector) */}
        <div
          className="category-range-segmented"
          role="group"
          aria-label="Select Period"
        >
          {(["1m", "3m", "6m", "12m", "ytd"] as const).map((r) => (
            <button
              key={r}
              type="button"
              className={`category-range-btn ${range === r ? "active" : ""}`}
              onClick={() => handleRangeChange(r)}
            >
              {r.toUpperCase()}
            </button>
          ))}
        </div>
      </header>

      {loading && !data ? (
        <div className="empty" style={{ padding: "48px 0" }}>
          Aggregating ledger insights for {activeCategory?.name}…
        </div>
      ) : data ? (
        <>
          {/* ───────────────────────────────────────────────────────────── */}
          {/* 3. SUMMARY METRICS (3 COMPACT CARDS)                          */}
          {/* ───────────────────────────────────────────────────────────── */}
          <section
            aria-label="Category Key Metrics"
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
              gap: 16,
              marginBottom: 24,
            }}
          >
            <MetricCard
              label="Total Spend"
              value={formatMoney(data.summary.period_total_spend)}
              delta={
                data.summary.period_change_pct != null
                  ? {
                      value: `${Math.abs(data.summary.period_change_pct)}%`,
                      isPositive: data.summary.period_change_pct <= 0,
                      label: comparisonLabel,
                    }
                  : undefined
              }
              valueColor="var(--accent-orange)"
            />

            <MetricCard
              label="Average / Median Ticket"
              value={
                <>
                  {formatMoney(data.summary.avg_ticket)}{" "}
                  <span style={{ fontSize: "0.85rem", color: "var(--ink-muted)", fontWeight: 500 }}>
                    / {formatMoney(data.summary.median_ticket)}
                  </span>
                </>
              }
              hint={`${data.summary.transaction_count} qualifying transactions`}
            />

            <MetricCard
              label="Share of Living Spend"
              value={`${(data.summary.share_of_living_spend * 100).toFixed(1)}%`}
              hint="of total living expenses in period"
              valueColor="var(--accent-teal)"
              variant="hero"
            />
          </section>

          {/* ───────────────────────────────────────────────────────────── */}
          {/* 4. CATEGORY INTELLIGENCE                                      */}
          {/* ───────────────────────────────────────────────────────────── */}
          <section className="category-intelligence-section" aria-label="Category Intelligence">
            <div className="category-section-title">
              <span className="category-section-icon" aria-hidden="true">✨</span>
              <span>Category Intelligence</span>
            </div>

            {data.insights.length > 0 ? (
              <div className="category-insights-grid">
                {data.insights.map((ins, idx) => {
                  const isPositive = ins.severity === "positive";
                  const isWarning = ins.severity === "warning";
                  return (
                    <div
                      key={idx}
                      className={`category-insight-card ${isPositive ? "positive" : isWarning ? "warning" : "info"}`}
                    >
                      <div className="category-insight-header">
                        <span className="category-insight-dot" aria-hidden="true" />
                        <span className="category-insight-title">{ins.title}</span>
                      </div>
                      <div className="category-insight-body">{ins.message}</div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="category-insight-card neutral">
                <div className="category-insight-header">
                  <span className="category-insight-dot" aria-hidden="true" />
                  <span className="category-insight-title">No significant spending patterns detected.</span>
                </div>
                <div className="category-insight-body">
                  Spending in {data.category.name} is distributed evenly within expected historical ranges.
                </div>
              </div>
            )}
          </section>

          {/* ───────────────────────────────────────────────────────────── */}
          {/* 5. MONTHLY SPEND TREND & SELECTED MONTH DETAIL                 */}
          {/* ───────────────────────────────────────────────────────────── */}
          <SurfaceCard variant="standard" padding="lg" className="category-trend-panel" style={{ marginBottom: 24 }}>
            <div className="category-trend-header">
              <div className="category-trend-heading">
                <h2 className="category-trend-title">Monthly Spend Trend</h2>
                <p className="category-trend-subtitle">
                  {focusedSubcatMeta ? (
                    <>
                      Focusing <strong>{focusedSubcatMeta.name}</strong> ·{" "}
                      {formatMoney(focusedSubcatMeta.spend)} (
                      {(focusedSubcatMeta.share_of_category * 100).toFixed(0)}% of category)
                    </>
                  ) : (
                    <>
                      Monthly spend distribution across subcategories · Avg{" "}
                      <span className="tabular-nums">{formatMoney(Math.round(periodAvg))}/mo</span>
                    </>
                  )}
                </p>
              </div>

              <div className="category-trend-controls">
                {pinnedSubcat && (
                  <button
                    type="button"
                    className="btn quiet category-filter-reset"
                    onClick={() => {
                      setPinnedSubcat(null);
                      setHoveredSubcat(null);
                    }}
                  >
                    Clear filter ✕
                  </button>
                )}

                {/* View Toggle matching Overview Hero Mode Pills */}
                <div className="hero-mode-pills" role="group" aria-label="Chart view mode">
                  <button
                    type="button"
                    className={`hero-mode-pill ${viewMode === "stacked" ? "active" : ""}`}
                    onClick={() => setViewMode("stacked")}
                  >
                    Stacked
                  </button>
                  <button
                    type="button"
                    className={`hero-mode-pill ${viewMode === "line" ? "active" : ""}`}
                    onClick={() => setViewMode("line")}
                  >
                    Trajectory
                  </button>
                </div>
              </div>
            </div>

            {/* Interactive Subcategory Filter Pills */}
            {data.subcategories.length > 0 && (
              <div className="category-legend-strip" role="list" aria-label="Subcategory breakdown filters">
                {data.subcategories.map((sub) => {
                  const color = subcatColors.get(sub.id) || "#64748b";
                  const isActive = activeSubcat === sub.id;
                  const isPinned = pinnedSubcat === sub.id;
                  const isDimmed = Boolean(activeSubcat && !isActive);
                  const sharePct = Math.round((sub.share_of_category || 0) * 100);

                  return (
                    <button
                      key={sub.id}
                      type="button"
                      className={`category-legend-chip ${isDimmed ? "dimmed" : ""} ${isActive ? "active" : ""} ${isPinned ? "pinned" : ""}`}
                      style={
                        isActive
                          ? {
                              borderColor: color,
                              background: `${color}14`,
                            }
                          : undefined
                      }
                      onMouseEnter={() => setHoveredSubcat(sub.id)}
                      onMouseLeave={() => setHoveredSubcat(null)}
                      onClick={() => setPinnedSubcat(pinnedSubcat === sub.id ? null : sub.id)}
                      title={`Click to ${isPinned ? "clear filter" : `focus ${sub.name}`}`}
                    >
                      <span className="category-legend-dot" style={{ background: color }} />
                      <span className="category-legend-name">{sub.name}</span>
                      <span className="category-legend-share tabular-nums">{sharePct}%</span>
                    </button>
                  );
                })}
              </div>
            )}

            {/* Chart Stage */}
            {data.trend.length === 0 ? (
              <div className="empty" style={{ padding: "36px 0" }}>
                No monthly spend history in this range.
              </div>
            ) : viewMode === "stacked" ? (
              <div className="category-stacked-stage">
                {/* Fixed Left Y-Axis Scale Rail */}
                <div className="category-yaxis-rail" aria-hidden="true">
                  {[...stackedScale.ticks].reverse().map((tick, idx) => (
                    <span key={idx} className="category-yaxis-tick tabular-nums">
                      {formatCompactMoney(tick)}
                    </span>
                  ))}
                </div>

                {/* Horizontally Scrollable Stacked Plot */}
                <div className="category-chart-scroll-wrap category-chart-scroll-flex" ref={chartScrollRef}>
                  <div
                    className="category-stacked-plot"
                    style={{
                      minWidth: data.trend.length > 6 ? data.trend.length * 64 : undefined,
                    }}
                  >
                    {/* Gridlines + Average Reference Layer */}
                    <div className="category-grid-overlay" aria-hidden="true">
                      <div className="category-grid-line" style={{ bottom: "100%" }} />
                      <div className="category-grid-line" style={{ bottom: "66.666%" }} />
                      <div className="category-grid-line" style={{ bottom: "33.333%" }} />
                      <div className="category-grid-line category-grid-baseline" style={{ bottom: "0%" }} />
                      {periodAvg > 0 && stackedScale.max > 0 && (
                        <div
                          className="category-avg-line"
                          style={{
                            bottom: `${Math.min(100, (periodAvg / stackedScale.max) * 100)}%`,
                          }}
                        >
                          <span className="category-avg-pill tabular-nums">
                            Avg {formatCompactMoney(periodAvg)}
                          </span>
                        </div>
                      )}
                    </div>

                    {/* Bar Columns */}
                    <div className="category-bars-row">
                      {data.trend.map((month) => {
                        const monthTotal = month.total;
                        const heightPct = stackedScale.max > 0 ? (monthTotal / stackedScale.max) * 100 : 0;
                        const isSelected = selectedMonth?.month === month.month;
                        const isCompact = containerWidth < 460;
                        const barBadgeText = isCompact
                          ? formatCompactMoney(monthTotal)
                          : formatMoney(monthTotal, "INR").replace(".00", "");

                        return (
                          <button
                            key={month.month}
                            type="button"
                            className={`category-bar-col ${isSelected ? "selected" : ""}`}
                            onClick={() => setSelectedMonth(month)}
                            aria-label={`Month ${formatMonthLabelLong(month.month)}: ${formatMoney(month.total)}`}
                            aria-pressed={isSelected}
                          >
                            <div className="category-bar-plot-area">
                              <div
                                className="category-bar-anchor"
                                style={{ height: monthTotal > 0 ? `${Math.max(3, heightPct)}%` : "4px" }}
                              >
                                <span
                                  className={`category-bar-badge tabular-nums ${isSelected ? "active" : ""}`}
                                >
                                  {barBadgeText}
                                </span>

                                <div
                                  className={`category-bar-pillar ${isSelected ? "active" : ""} ${monthTotal <= 0 ? "empty" : ""}`}
                                >
                                  {monthTotal > 0 &&
                                    month.subcategories.map((sub) => {
                                      const subPct = (sub.spend / monthTotal) * 100;
                                      if (subPct <= 0) return null;
                                      const color = subcatColors.get(sub.id) || "#94a3b8";
                                      const isSubDimmed = activeSubcat && activeSubcat !== sub.id;

                                      return (
                                        <div
                                          key={sub.id}
                                          className="category-bar-segment"
                                          style={{
                                            height: `${subPct}%`,
                                            background: color,
                                            opacity: isSubDimmed ? 0.14 : 1,
                                          }}
                                          title={`${sub.name}: ${formatMoney(sub.spend)}`}
                                        />
                                      );
                                    })}
                                </div>
                              </div>
                            </div>

                            <div className={`category-bar-label ${isSelected ? "active" : ""}`}>
                              <span>
                                {isCompact
                                  ? formatMonthLabelShort(month.month).split(" ")[0]
                                  : formatMonthLabelShort(month.month)}
                              </span>
                              {isSelected && <span className="category-bar-active-dot" aria-hidden="true" />}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              /* Smooth Line Trajectory Mode aligned to same design tokens & non-clipping Y-axis */
              <div className="category-chart-scroll-wrap" ref={chartScrollRef}>
                {(() => {
                  const seriesColor =
                    activeSubcat ? subcatColors.get(activeSubcat) || "var(--accent)" : "var(--accent)";
                  const baselineY = linePoints.height - linePoints.paddingBottom;

                  return (
                    <div
                      className="category-line-chart-wrap"
                      style={{
                        width: linePoints.width,
                        minWidth: "100%",
                        height: linePoints.height,
                      }}
                    >
                      <svg
                        viewBox={`0 0 ${linePoints.width} ${linePoints.height}`}
                        className="category-line-svg"
                        style={{
                          width: linePoints.width,
                          height: linePoints.height,
                          display: "block",
                        }}
                      >
                        <defs>
                          <linearGradient id="catTrendAreaGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor={seriesColor} stopOpacity="0.24" />
                            <stop offset="100%" stopColor={seriesColor} stopOpacity="0.01" />
                          </linearGradient>
                        </defs>

                        {/* Horizontal Reference Gridlines */}
                        {linePoints.gridTicks.map((tick, idx) => (
                          <g key={idx}>
                            <line
                              x1={linePoints.paddingLeft - 6}
                              y1={tick.y}
                              x2={linePoints.width - 14}
                              y2={tick.y}
                              stroke="var(--line)"
                              strokeWidth="1"
                              strokeDasharray={idx === 0 ? undefined : "4 4"}
                              opacity={idx === 0 ? "1" : "0.75"}
                            />
                            <text
                              x={linePoints.paddingLeft - 12}
                              y={tick.y + 3.5}
                              textAnchor="end"
                              fontSize="11"
                              fontWeight="500"
                              fill="var(--ink-muted)"
                              style={{ fontVariantNumeric: "tabular-nums" }}
                            >
                              {formatCompactMoney(tick.amount)}
                            </text>
                          </g>
                        ))}

                        {/* Period Average Reference Line */}
                        {linePoints.avgY !== null && (
                          <g>
                            <line
                              x1={linePoints.paddingLeft - 6}
                              y1={linePoints.avgY}
                              x2={linePoints.width - 14}
                              y2={linePoints.avgY}
                              stroke="var(--ink-secondary)"
                              strokeWidth="1.25"
                              strokeDasharray="5 4"
                              opacity="0.45"
                            />
                            <text
                              x={linePoints.width - 16}
                              y={linePoints.avgY - 5}
                              textAnchor="end"
                              fontSize="10"
                              fontWeight="600"
                              fill="var(--ink-secondary)"
                              opacity="0.85"
                              style={{ display: linePoints.isCompact ? "none" : undefined }}
                            >
                              Avg {formatCompactMoney(periodAvg)}
                            </text>
                          </g>
                        )}

                        {/* Area Fill & Spline */}
                        {linePoints.dots.length > 1 && (
                          <path d={linePoints.areaPath} fill="url(#catTrendAreaGrad)" />
                        )}
                        <path
                          d={linePoints.path}
                          fill="none"
                          stroke={seriesColor}
                          strokeWidth="2.75"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />

                        {/* Data Points & Interactive Columns */}
                        {linePoints.dots.map((dot, idx) => {
                          const isSelected = selectedMonth?.month === dot.month;
                          const labelText = linePoints.isCompact
                            ? formatCompactMoney(dot.total)
                            : formatMoney(dot.total, "INR").replace(".00", "");
                          const badgeW = Math.max(linePoints.isCompact ? 42 : 54, labelText.length * 6.8 + 14);
                          const badgeH = 20;
                          const badgeY = Math.max(4, dot.y - 31);
                          const monthAxisText = linePoints.isCompact
                            ? formatMonthLabelShort(dot.month).split(" ")[0]
                            : formatMonthLabelShort(dot.month);

                          return (
                            <g
                              key={idx}
                              onClick={() => setSelectedMonth(data.trend[idx])}
                              style={{ cursor: "pointer" }}
                              tabIndex={0}
                              role="button"
                              aria-label={`Month ${formatMonthLabelLong(dot.month)}: ${formatMoney(dot.total)}`}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === " ") {
                                  e.preventDefault();
                                  setSelectedMonth(data.trend[idx]);
                                }
                              }}
                            >
                              {/* Wide hit target column */}
                              <rect
                                x={dot.x - 28}
                                y={0}
                                width={56}
                                height={linePoints.height}
                                fill="transparent"
                              />

                              {/* Vertical guide line on selected month */}
                              {isSelected && (
                                <line
                                  x1={dot.x}
                                  y1={dot.y + 6}
                                  x2={dot.x}
                                  y2={baselineY}
                                  stroke={seriesColor}
                                  strokeWidth="1.25"
                                  strokeDasharray="3 3"
                                  opacity="0.55"
                                />
                              )}

                              {isSelected && (
                                <circle cx={dot.x} cy={dot.y} r="11" fill={seriesColor} opacity="0.16" />
                              )}

                              <circle
                                cx={dot.x}
                                cy={dot.y}
                                r={isSelected ? 5.5 : 4}
                                fill="var(--surface)"
                                stroke={seriesColor}
                                strokeWidth={isSelected ? 2.75 : 2}
                              />

                              <rect
                                x={dot.x - badgeW / 2}
                                y={badgeY}
                                width={badgeW}
                                height={badgeH}
                                rx="6"
                                fill={isSelected ? seriesColor : "var(--surface)"}
                                stroke={isSelected ? seriesColor : "var(--line)"}
                                strokeWidth="1"
                              />
                              <text
                                x={dot.x}
                                y={badgeY + 13.5}
                                textAnchor="middle"
                                fontSize="10.5"
                                fontWeight={isSelected ? "700" : "600"}
                                fill={isSelected ? "#FFFFFF" : "var(--ink)"}
                                style={{ fontVariantNumeric: "tabular-nums" }}
                              >
                                {labelText}
                              </text>

                              <text
                                x={dot.x}
                                y={linePoints.height - 10}
                                textAnchor="middle"
                                fontSize="11"
                                fontWeight={isSelected ? "700" : "500"}
                                fill={isSelected ? "var(--accent)" : "var(--ink-muted)"}
                              >
                                {monthAxisText}
                              </text>
                            </g>
                          );
                        })}
                      </svg>
                    </div>
                  );
                })()}
              </div>
            )}

            {/* 6. Selected Month Detail (Integrated Footer Card) */}
            {selectedMonth &&
              (() => {
                const monthStart = `${selectedMonth.year}-${String(selectedMonth.month_num).padStart(2, "0")}-01`;
                const lastDay = new Date(selectedMonth.year, selectedMonth.month_num, 0).getDate();
                const monthEnd = `${selectedMonth.year}-${String(selectedMonth.month_num).padStart(2, "0")}-${String(lastDay).padStart(2, "0")}`;
                const totalTx = selectedMonth.subcategories.reduce((sum, s) => sum + (s.count || 0), 0);
                const sortedSubs = [...selectedMonth.subcategories].sort((a, b) => b.spend - a.spend);
                const activeSubs = sortedSubs.filter((s) => s.spend > 0);
                const zeroSubs = sortedSubs.filter((s) => s.spend <= 0);
                const deltaPct =
                  periodAvg > 0 ? Math.round(((selectedMonth.total - periodAvg) / periodAvg) * 100) : null;

                return (
                  <div className="category-selected-month-card">
                    <div className="category-selected-month-header">
                      <div className="category-selected-month-left">
                        <span className="category-selected-month-title">
                          {formatMonthLabelLong(selectedMonth.month)} Breakdown
                        </span>
                        <span className="category-selected-meta-pill tabular-nums">
                          {totalTx} {totalTx === 1 ? "tx" : "txs"}
                        </span>
                        {deltaPct !== null && (
                          <span
                            className={`category-selected-delta-pill tabular-nums ${
                              deltaPct <= 0 ? "below" : "above"
                            }`}
                          >
                            {deltaPct > 0 ? `▲ ${deltaPct}%` : `▼ ${Math.abs(deltaPct)}%`} vs avg
                          </span>
                        )}
                      </div>

                      <div className="category-selected-month-right">
                        <Link
                          to={`/transactions?category_id=${encodeURIComponent(data.category.id)}&date_from=${monthStart}&date_to=${monthEnd}`}
                          className="category-subtle-link"
                        >
                          View in ledger →
                        </Link>
                        <span className="category-selected-month-total tabular-nums">
                          {formatMoney(selectedMonth.total)}
                        </span>
                      </div>
                    </div>

                    {activeSubs.length > 0 ? (
                      <div className="category-selected-month-grid">
                        {activeSubs.map((s) => {
                          const color = subcatColors.get(s.id) || "var(--accent)";
                          const pct = selectedMonth.total > 0 ? (s.spend / selectedMonth.total) * 100 : 0;
                          const isFocused = activeSubcat === s.id;
                          const isDimmed = Boolean(activeSubcat && !isFocused);

                          return (
                            <button
                              key={s.id}
                              type="button"
                              className={`category-selected-sub-card ${isFocused ? "active" : ""} ${isDimmed ? "dimmed" : ""}`}
                              onMouseEnter={() => setHoveredSubcat(s.id)}
                              onMouseLeave={() => setHoveredSubcat(null)}
                              onClick={() => setPinnedSubcat(pinnedSubcat === s.id ? null : s.id)}
                            >
                              <div className="category-selected-sub-top">
                                <span className="category-selected-sub-left">
                                  <span className="category-selected-sub-dot" style={{ background: color }} />
                                  <span className="category-selected-sub-name">{s.name}</span>
                                </span>
                                <span className="category-selected-sub-right tabular-nums">
                                  <span className="category-selected-sub-amt">{formatMoney(s.spend)}</span>
                                  <span className="category-selected-sub-pct">({pct.toFixed(0)}%)</span>
                                </span>
                              </div>
                              <div className="category-selected-sub-bar-track" aria-hidden="true">
                                <div
                                  className="category-selected-sub-bar-fill"
                                  style={{
                                    width: `${Math.max(4, pct)}%`,
                                    background: color,
                                  }}
                                />
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="category-selected-empty">
                        No transactions recorded in {formatMonthLabelLong(selectedMonth.month)}.
                      </div>
                    )}

                    {zeroSubs.length > 0 && activeSubs.length > 0 && (
                      <div className="category-selected-zero-note">
                        No spend this month: {zeroSubs.map((z) => z.name).join(", ")}
                      </div>
                    )}
                  </div>
                );
              })()}
          </SurfaceCard>

          {/* ───────────────────────────────────────────────────────────── */}
          {/* 7 & 8. TWO-COLUMN EXPLORATION: SUBCATEGORIES + TOP MERCHANTS */}
          {/* ───────────────────────────────────────────────────────────── */}
          <div className="category-exploration-grid">
            {/* Left: Subcategory Breakdown */}
            <SurfaceCard variant="standard" padding="md" className="category-subcats-panel">
              <div className="category-panel-header">
                <h3 className="category-panel-title">
                  Subcategory Breakdown
                </h3>
                <span className="category-panel-meta">
                  {data.subcategories.length} {data.subcategories.length === 1 ? "subcategory" : "subcategories"}
                </span>
              </div>

              {data.subcategories.length === 0 ? (
                <p className="empty">No subcategory spend recorded.</p>
              ) : (
                <div className="category-subcats-list">
                  {data.subcategories.map((sub) => {
                    const maxSub = Math.max(1, ...data.subcategories.map((s) => s.spend));
                    const color = subcatColors.get(sub.id) || "var(--accent)";
                    const drilldownSubId = sub.id === "unassigned" ? "" : sub.id;
                    const isZero = sub.spend === 0;

                    return (
                      <div
                        key={sub.id}
                        className={`category-subcat-row ${isZero ? "zero-spend" : ""}`}
                      >
                        <div className="category-subcat-top">
                          <div className="category-subcat-left">
                            <span
                              className="category-subcat-dot"
                              style={{ background: isZero ? "var(--ink-muted)" : color }}
                            />
                            <span className="category-subcat-name">
                              {sub.name}
                            </span>
                            <span className="category-subcat-share">
                              ({(sub.share_of_category * 100).toFixed(1)}%)
                            </span>
                          </div>

                          <div className="category-subcat-amt">
                            {formatMoney(sub.spend)}
                          </div>
                        </div>

                        {/* Progress bar */}
                        <div className="bar-track category-subcat-bar">
                          <div
                            className="bar-fill"
                            style={{
                              width: `${Math.min(100, (sub.spend / maxSub) * 100)}%`,
                              background: color,
                            }}
                          />
                        </div>

                        {/* Subcategory metadata row */}
                        <div className="category-subcat-bottom">
                          <div className="category-subcat-stats">
                            {sub.transaction_count} txs · avg {formatMoney(sub.avg_ticket)}
                          </div>
                          <div className="category-subcat-actions">
                            {sub.mom_change_pct != null && (
                              <span className={sub.mom_change_pct >= 0 ? "metric-delta down" : "metric-delta up"}>
                                {sub.mom_change_pct >= 0 ? "↑" : "↓"} {Math.abs(sub.mom_change_pct)}% MoM
                              </span>
                            )}
                            <Link
                              to={`/transactions?category_id=${encodeURIComponent(data.category.id)}${drilldownSubId ? `&subcategory_id=${encodeURIComponent(drilldownSubId)}` : ""}&date_from=${drilldownFrom}&date_to=${drilldownTo}`}
                              className="category-subtle-link"
                            >
                              Ledger →
                            </Link>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* View all in ledger subtle link */}
              <div className="category-panel-footer">
                <Link
                  to={`/transactions?category_id=${encodeURIComponent(data.category.id)}&date_from=${drilldownFrom}&date_to=${drilldownTo}`}
                  className="category-subtle-link"
                >
                  View all subcategories in Ledger →
                </Link>
              </div>
            </SurfaceCard>

            {/* Right: Top Counterparties */}
            <SurfaceCard variant="standard" padding="md" className="category-merchants-panel">
              <div className="category-panel-header">
                <h3 className="category-panel-title">
                  Top Counterparties
                </h3>
                <span className="category-panel-meta">
                  Top 5: {(data.concentration.top_5_share * 100).toFixed(1)}% of spend
                </span>
              </div>

              {/* Concentration summary pills */}
              <div className="category-concentration-strip">
                <div className="category-concentration-item">
                  Top 1: <strong>{(data.concentration.top_1_share * 100).toFixed(1)}%</strong>
                </div>
                <div className="category-concentration-item">
                  Top 3: <strong>{(data.concentration.top_3_share * 100).toFixed(1)}%</strong>
                </div>
                <div className="category-concentration-item">
                  Top 5: <strong>{(data.concentration.top_5_share * 100).toFixed(1)}%</strong>
                </div>
              </div>

              {data.merchants.length === 0 ? (
                <p className="empty">No merchant counterparties recorded.</p>
              ) : (
                <>
                  {/* Desktop Table View with internal scrolling and sticky header */}
                  <div className="category-merchants-desktop table-scroll-container table-scroll-compact">
                    <table className="table category-merchants-table">
                      <thead>
                        <tr>
                          <th style={{ textAlign: "left" }}>Merchant</th>
                          <th style={{ textAlign: "right" }}>Spend</th>
                          <th style={{ textAlign: "right" }}>Share</th>
                          <th style={{ textAlign: "right" }}>Txs</th>
                          <th style={{ textAlign: "right" }}>Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {displayedMerchants.map((m, idx) => (
                          <tr key={idx}>
                            <td className="category-merchant-name">
                              {m.name}
                            </td>
                            <td style={{ textAlign: "right", fontWeight: 600 }}>
                              {formatMoney(m.spend)}
                            </td>
                            <td style={{ textAlign: "right", color: "var(--ink-muted)" }}>
                              {(m.share_of_category * 100).toFixed(1)}%
                            </td>
                            <td style={{ textAlign: "right", color: "var(--ink-muted)" }}>
                              {m.transaction_count}
                            </td>
                            <td style={{ textAlign: "right" }}>
                              <Link
                                to={`/transactions?category_id=${encodeURIComponent(data.category.id)}&q=${encodeURIComponent(m.name)}&date_from=${drilldownFrom}&date_to=${drilldownTo}`}
                                className="category-subtle-link"
                              >
                                View →
                              </Link>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Mobile Cards View */}
                  <div className="category-merchants-mobile">
                    {displayedMerchants.map((m, idx) => (
                      <div key={idx} className="category-merchant-card">
                        <div className="category-merchant-card-top">
                          <div className="category-merchant-name">
                            {idx + 1}. {m.name}
                          </div>
                          <div className="category-merchant-spend">
                            {formatMoney(m.spend)}
                          </div>
                        </div>

                        <div className="category-merchant-card-bottom">
                          <div>
                            {(m.share_of_category * 100).toFixed(1)}% share · {m.transaction_count} txs (avg {formatMoney(m.avg_ticket)})
                          </div>
                          <Link
                            to={`/transactions?category_id=${encodeURIComponent(data.category.id)}&q=${encodeURIComponent(m.name)}&date_from=${drilldownFrom}&date_to=${drilldownTo}`}
                            className="category-subtle-link"
                          >
                            View →
                          </Link>
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Toggle All Merchants */}
                  {data.merchants.length > 5 && (
                    <div className="category-merchants-toggle-wrap">
                      <button
                        type="button"
                        className="btn quiet category-merchants-toggle"
                        onClick={() => setShowAllMerchants((prev) => !prev)}
                      >
                        {showAllMerchants ? "Show Top 5 Counterparties ↑" : `Show All ${data.merchants.length} Counterparties ↓`}
                      </button>
                    </div>
                  )}
                </>
              )}
            </SurfaceCard>
          </div>

          {/* ───────────────────────────────────────────────────────────── */}
          {/* 9. VERIFIED LEDGER AUDIT TRAIL BANNER                         */}
          {/* ───────────────────────────────────────────────────────────── */}
          <SurfaceCard variant="subtle" padding="md" className="category-ledger-banner" style={{ marginTop: 24 }}>
            <div className="category-ledger-banner-left">
              <div className="category-ledger-icon-wrap" aria-hidden="true">
                📋
              </div>
              <div>
                <div className="category-ledger-title">
                  Verified Ledger Audit Trail
                </div>
                <div className="category-ledger-desc">
                  All {data.summary.transaction_count} transactions supporting {formatMoney(data.summary.period_total_spend)} total spend for {data.category.name} are preserved in your local SQLite ledger.
                </div>
              </div>
            </div>

            <Link
              to={`/transactions?category_id=${encodeURIComponent(data.category.id)}&category=${encodeURIComponent(data.category.name)}&date_from=${drilldownFrom}&date_to=${drilldownTo}`}
              className="btn primary category-ledger-btn"
            >
              Open in Transactions Ledger →
            </Link>
          </SurfaceCard>
        </>
      ) : null}

      {/* ───────────────────────────────────────────────────────────── */}
      {/* 10. CATEGORY PICKER MODAL (Portaled to document.body)          */}
      {/* ───────────────────────────────────────────────────────────── */}
      {isPickerOpen &&
        createPortal(
          <div className="modal-backdrop" onClick={() => setIsPickerOpen(false)}>
            <div
              className="modal-panel category-picker-modal"
              onClick={(e) => e.stopPropagation()}
              role="dialog"
              aria-modal="true"
              aria-label="Select Category"
            >
              <div className="modal-header">
                <div>
                  <h3 style={{ margin: 0, fontSize: "1.1rem", fontWeight: 700 }}>Select Category</h3>
                  <p className="metric-hint" style={{ margin: 0, marginTop: 2 }}>
                    Choose a category to explore subcategory trends &amp; merchants
                  </p>
                </div>
                <button
                  type="button"
                  className="btn quiet"
                  onClick={() => setIsPickerOpen(false)}
                  style={{ padding: "4px 8px", fontSize: "1.1rem", lineHeight: 1 }}
                >
                  ✕
                </button>
              </div>

              <div className="modal-body" style={{ padding: "12px 16px 20px", overflowY: "auto", maxHeight: 440 }}>
                {Object.entries(groupedCategories).map(([groupKey, groupCats]) => {
                  if (groupCats.length === 0) return null;
                  const groupTitle =
                    groupKey === "living"
                      ? "Living Expenses"
                      : groupKey === "discretionary"
                      ? "Discretionary & Lifestyle"
                      : groupKey === "investment"
                      ? "Investments & Savings"
                      : "Commitments & Other";

                  return (
                    <div key={groupKey} style={{ marginBottom: 16 }}>
                      <div
                        style={{
                          fontSize: "0.72rem",
                          fontWeight: 700,
                          textTransform: "uppercase",
                          letterSpacing: "0.06em",
                          color: "var(--ink-muted)",
                          padding: "6px 8px",
                        }}
                      >
                        {groupTitle}
                      </div>

                      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        {groupCats.map((cat) => {
                          const isSelected = cat.id === paramCatId;
                          return (
                            <div
                              key={cat.id}
                              className={`category-picker-item ${isSelected ? "active" : ""}`}
                              onClick={() => handleCategoryChange(cat.id)}
                            >
                              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                                <span style={{ fontSize: "1.3rem", lineHeight: 1 }}>
                                  {getCategoryIcon(cat.name, cat.expense_type)}
                                </span>
                                <div>
                                  <div style={{ fontWeight: isSelected ? 700 : 600, color: "var(--ink)", fontSize: "0.92rem" }}>
                                    {cat.name}
                                  </div>
                                  <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>
                                    {cat.subcategories.length} subcategories
                                  </div>
                                </div>
                              </div>

                              {isSelected && (
                                <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: "1rem" }}>
                                  ✓
                                </span>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
