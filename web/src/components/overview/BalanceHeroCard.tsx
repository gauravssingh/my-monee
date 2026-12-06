import { useId, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { Account, FinancialTrends, Overview } from "../../api";
import { formatCompactMoney, formatMoney } from "../../format";
import { getAccountBrandInfo } from "../../utils/accountDisplay";
import AccountBrandLogo from "../common/AccountBrandLogo";

interface BalanceHeroCardProps {
  accounts: Account[];
  selectedIds: Set<string>;
  onToggleAccount: (id: string) => void;
  currency: string;
  overview: Overview;
  trends: FinancialTrends | null;
  onOpenTrendModal: (metric: "spent" | "income" | "cash_flow") => void;
}

type HeroMode = "spent" | "cash_flow" | "daily";

export default function BalanceHeroCard({
  accounts,
  selectedIds,
  onToggleAccount,
  currency,
  overview,
  trends,
  onOpenTrendModal,
}: BalanceHeroCardProps) {
  const [mode, setMode] = useState<HeroMode>("spent");
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const gradId = useId();

  const visibleAccounts = useMemo(() => {
    const activeAccounts = accounts.filter((a) => a.status !== "closed");
    const assets = activeAccounts.filter((a) => a.is_asset);
    const pool = assets.length > 0 ? assets : activeAccounts;
    return [...pool].sort((a, b) => {
      const aNonBank = a.account_type.toUpperCase() !== "BANK" ? 1 : 0;
      const bNonBank = b.account_type.toUpperCase() !== "BANK" ? 1 : 0;
      if (aNonBank !== bNonBank) return aNonBank - bNonBank;
      const aStub = /^\*+\d+/.test(a.name.trim()) ? 1 : 0;
      const bStub = /^\*+\d+/.test(b.name.trim()) ? 1 : 0;
      if (aStub !== bStub) return aStub - bStub;
      return Math.abs(b.balance || 0) - Math.abs(a.balance || 0);
    });
  }, [accounts]);

  const chartSeries = useMemo<Array<{ label: string; value: number; prevValue?: number }>>(() => {
    const byDay = new Map<number, number>();
    for (const d of overview.daily_spending || []) {
      const m = /-(\d{2})$/.exec(d.date);
      if (m) byDay.set(Number(m[1]), (byDay.get(Number(m[1])) || 0) + d.spent);
    }
    const prevByDay = new Map<number, number>();
    for (const d of overview.prev_daily_spending || []) {
      const m = /-(\d{2})$/.exec(d.date);
      if (m) prevByDay.set(Number(m[1]), (prevByDay.get(Number(m[1])) || 0) + d.spent);
    }

    if ((mode === "spent" || mode === "daily") && overview.daily_spending.length > 0) {
      const { year, month } = overview.period;
      const now = new Date();
      const daysInMonth = new Date(year, month, 0).getDate();
      const isCurrent = year === now.getFullYear() && month === now.getMonth() + 1;
      const maxObservedDay = Math.max(
        1,
        ...Array.from(byDay.keys()),
        isCurrent ? now.getDate() : daysInMonth
      );
      const dayCap = isCurrent ? Math.min(daysInMonth, maxObservedDay) : daysInMonth;

      let running = 0;
      let prevRunning = 0;
      const pts: Array<{ label: string; value: number; prevValue?: number }> = [];
      for (let day = 1; day <= dayCap; day++) {
        const daySpent = byDay.get(day) || 0;
        const prevDaySpent = prevByDay.get(day) || 0;
        running += daySpent;
        prevRunning += prevDaySpent;
        const dt = new Date(year, month - 1, day);
        const label = dt.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
        pts.push({
          label,
          value: mode === "spent" ? running : daySpent,
          prevValue: mode === "spent" && (overview.prev_daily_spending?.length || 0) > 0 ? prevRunning : undefined,
        });
      }
      if (pts.length > 0) return pts;
    }

    if (trends && trends.points.length > 1) {
      return trends.points.map((p) => ({
        label: p.label,
        value: mode === "cash_flow" ? p.net_cash_flow : p.spent,
      }));
    }

    return mode === "cash_flow"
      ? [
          { label: "Income", value: overview.summary.income },
          { label: "Net", value: overview.summary.net_cash_flow },
        ]
      : [
          { label: "Start", value: 0 },
          { label: "Current", value: overview.summary.spent },
        ];
  }, [mode, overview, trends]);

  const heroValue =
    mode === "cash_flow" ? overview.summary.net_cash_flow : overview.summary.spent;

  const { deltaText, isNegative } = useMemo(() => {
    if (mode === "spent" || mode === "daily") {
      const pct = overview.month_comparison.spent_change_pct;
      if (pct == null) return { deltaText: `${overview.summary.transaction_count} transactions this month`, isNegative: false };
      if (mode === "daily") {
        const activeDays = Math.max(1, chartSeries.length);
        return {
          deltaText: `Avg ${formatCompactMoney(overview.summary.spent / activeDays, currency)} / day across ${activeDays}d`,
          isNegative: false,
        };
      }
      return {
        deltaText: `${pct >= 0 ? "↑" : "↓"} ${Math.abs(pct).toFixed(1)}% compared to previous month`,
        isNegative: pct > 0,
      };
    }
    const net = overview.summary.net_cash_flow;
    const rate = overview.summary.income > 0 ? ((net / overview.summary.income) * 100).toFixed(1) : null;
    return {
      deltaText: rate
        ? `${rate}% savings rate (${formatCompactMoney(overview.summary.income, currency)} in)`
        : `${net >= 0 ? "Positive" : "Negative"} net flow`,
      isNegative: net < 0,
    };
  }, [mode, overview, currency, chartSeries.length]);

  const svgGeometry = useMemo(() => {
    const w = 520;
    const h = 128;
    const padX = 4;
    const padY = 12;
    const pts: Array<{ label: string; value: number; prevValue?: number }> =
      chartSeries.length > 0 ? chartSeries : [{ label: "Now", value: 0 }];
    const allVals = pts.flatMap((p) =>
      p.prevValue !== undefined ? [p.value, p.prevValue] : [p.value]
    );
    const minV = mode === "daily" ? 0 : Math.min(...allVals);
    const maxV = Math.max(...allVals);
    const span = maxV - minV || Math.max(1, Math.abs(maxV) * 0.25);
    const floorV = mode === "daily" ? 0 : minV - span * 0.18;
    const ceilV = maxV + span * 0.1;

    const toY = (val: number) => {
      const norm = ceilV === floorV ? 0.5 : (val - floorV) / (ceilV - floorV);
      return h - padY - norm * (h - padY * 2);
    };

    const coords = pts.map((p, idx) => {
      const x = pts.length === 1 ? w / 2 : padX + (idx / (pts.length - 1)) * (w - padX * 2);
      const y = toY(p.value);
      const prevY = p.prevValue !== undefined ? toY(p.prevValue) : undefined;
      return { x, y, prevY, ...p };
    });

    const linePath = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(" ");
    const areaPath =
      coords.length > 0
        ? `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${h} L ${coords[0].x.toFixed(1)} ${h} Z`
        : "";
    const prevLinePath = coords.every((c) => c.prevY !== undefined)
      ? coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.prevY!.toFixed(1)}`).join(" ")
      : "";

    return { w, h, coords, linePath, areaPath, prevLinePath };
  }, [chartSeries, mode]);

  const xTicks = useMemo(() => {
    const formatTick = (lbl: string) => lbl.replace(/\s+20(\d{2})$/, " '$1");
    if (chartSeries.length <= 4) return chartSeries.map((c) => formatTick(c.label));
    return [0, Math.floor((chartSeries.length - 1) / 3), Math.floor(((chartSeries.length - 1) * 2) / 3), chartSeries.length - 1].map(
      (i) => formatTick(chartSeries[i]?.label ?? "")
    );
  }, [chartSeries]);

  const activePoint = hoveredIdx != null ? svgGeometry.coords[hoveredIdx] : null;

  return (
    <section className="balance-hero-card" aria-label="Banks and Total Balance">
      {/* Left pane: Banks selector list */}
      <div className="hero-banks-col">
        <div className="hero-col-eyebrow">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <line x1="3" x2="21" y1="22" y2="22" />
              <line x1="6" x2="6" y1="18" y2="11" />
              <line x1="10" x2="10" y1="18" y2="11" />
              <line x1="14" x2="14" y1="18" y2="11" />
              <line x1="18" x2="18" y1="18" y2="11" />
              <polygon points="12 2 20 7 4 7" />
            </svg>
            <span>Banks</span>
          </span>
          <Link to="/accounts" style={{ color: "var(--ink-muted)", fontSize: "0.68rem", textDecoration: "none" }}>
            All →
          </Link>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 7 }}>
          {visibleAccounts.length === 0 ? (
            <div style={{ fontSize: "0.78rem", color: "var(--ink-muted)", padding: "8px 0" }}>
              No bank accounts configured.{" "}
              <Link to="/accounts" style={{ color: "var(--ink)", fontWeight: 700 }}>
                Add account →
              </Link>
            </div>
          ) : (
            visibleAccounts.slice(0, 5).map((acc) => {
              const isSelected = selectedIds.has(acc.id);
              const info = getAccountBrandInfo(acc.name, acc.account_type, acc.card_last4, acc.account_number_masked);
              return (
                <button
                  key={acc.id}
                  type="button"
                  className={`hero-bank-row ${isSelected ? "selected" : ""}`}
                  onClick={() => onToggleAccount(acc.id)}
                  title={`Toggle ${acc.name}`}
                >
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                    <span className="hero-bank-check" aria-hidden="true">
                      ✓
                    </span>
                    <AccountBrandLogo brand={info.brand} size={20} />
                    <span style={{ fontSize: "0.76rem", fontWeight: 600, color: "var(--ink-secondary)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {info.brandName}
                    </span>
                  </span>
                  <span className="hero-bank-bal">{formatMoney(acc.balance, acc.currency || currency)}</span>
                </button>
              );
            })
          )}
        </div>
      </div>

      {/* Right pane: Total Balance / Monthly Metric + Green Area Chart */}
      <div className="hero-balance-col">
        <div>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
            <span className="hero-col-eyebrow" style={{ gap: 6 }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <span
                  style={{
                    width: 16,
                    height: 16,
                    borderRadius: "50%",
                    background: "var(--surface-subtle)",
                    border: "1px solid var(--border)",
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontSize: "0.62rem",
                    fontWeight: 800,
                    color: "var(--ink-secondary)",
                  }}
                >
                  ₹
                </span>
                <span>
                  {mode === "cash_flow"
                    ? "Net Cash Flow"
                    : mode === "daily"
                      ? "Daily Outflow Pace"
                      : "Spend Pace"}
                </span>
              </span>
            </span>

            <div className="hero-mode-pills" role="tablist" aria-label="Hero chart mode">
              <button
                type="button"
                className={`hero-mode-pill ${mode === "spent" ? "active" : ""}`}
                onClick={() => setMode("spent")}
              >
                Spend
              </button>
              <button
                type="button"
                className={`hero-mode-pill ${mode === "cash_flow" ? "active" : ""}`}
                onClick={() => setMode("cash_flow")}
              >
                Net
              </button>
              <button
                type="button"
                className={`hero-mode-pill ${mode === "daily" ? "active" : ""}`}
                onClick={() => setMode("daily")}
              >
                Daily
              </button>
            </div>
          </div>

          <div
            className="hero-balance-figure"
            onClick={() => onOpenTrendModal(mode === "cash_flow" ? "cash_flow" : "spent")}
            style={{ cursor: "pointer" }}
            title="Click for detailed monthly trend"
          >
            {mode === "cash_flow" && heroValue > 0 ? "+" : ""}
            {formatMoney(heroValue, currency)}
          </div>

          <div className={`hero-balance-delta ${isNegative ? "negative" : ""}`} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
            <span>{deltaText}</span>
            {mode === "spent" && svgGeometry.prevLinePath && (
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: "0.7rem", color: "var(--ink-muted)" }}>
                <span style={{ width: 14, borderTop: "1.5px dashed var(--ink-muted)", display: "inline-block" }} />
                vs prev pace
              </span>
            )}
          </div>
        </div>

        <div className="hero-area-chart-wrap">
          {activePoint && (
            <div
              style={{
                position: "absolute",
                top: -4,
                right: 0,
                padding: "3px 8px",
                borderRadius: 8,
                background: "var(--surface-subtle)",
                border: "1px solid var(--border)",
                fontSize: "0.72rem",
                fontWeight: 700,
                fontVariantNumeric: "tabular-nums",
                color: "var(--ink)",
                pointerEvents: "none",
              }}
            >
              {activePoint.label}: {formatMoney(activePoint.value, currency)}
              {activePoint.prevValue !== undefined && (
                <span style={{ color: "var(--ink-muted)", fontWeight: 500, marginLeft: 6 }}>
                  (prev {formatCompactMoney(activePoint.prevValue, currency)})
                </span>
              )}
            </div>
          )}

          <svg
            viewBox={`0 0 ${svgGeometry.w} ${svgGeometry.h}`}
            preserveAspectRatio="none"
            style={{ width: "100%", height: "126px", display: "block", overflow: "visible" }}
            onMouseLeave={() => setHoveredIdx(null)}
          >
            <defs>
              <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={mode === "cash_flow" ? "#22C55E" : "#1D2643"} stopOpacity="0.34" />
                <stop offset="100%" stopColor={mode === "cash_flow" ? "#22C55E" : "#1D2643"} stopOpacity="0.02" />
              </linearGradient>
            </defs>

            {mode === "daily" ? (
              svgGeometry.coords.map((pt, idx) => {
                const slotW = svgGeometry.w / Math.max(1, svgGeometry.coords.length);
                const barW = Math.max(4, Math.min(18, slotW * 0.68));
                const barH = Math.max(pt.value > 0 ? 3 : 0, svgGeometry.h - 12 - pt.y);
                return (
                  <rect
                    key={pt.label + idx}
                    x={pt.x - barW / 2}
                    y={svgGeometry.h - 12 - barH}
                    width={barW}
                    height={barH}
                    rx={3}
                    fill={hoveredIdx === idx ? "var(--ink)" : "var(--accent-teal)"}
                    opacity={pt.value > 0 ? (hoveredIdx === idx ? 1 : 0.85) : 0.15}
                  />
                );
              })
            ) : (
              <>
                {svgGeometry.areaPath && <path d={svgGeometry.areaPath} fill={`url(#${gradId})`} />}
                {svgGeometry.prevLinePath && (
                  <path
                    d={svgGeometry.prevLinePath}
                    fill="none"
                    stroke="var(--ink-muted)"
                    strokeWidth="1.6"
                    strokeDasharray="4 4"
                    strokeOpacity="0.7"
                    strokeLinecap="round"
                  />
                )}
                {svgGeometry.linePath && (
                  <path
                    d={svgGeometry.linePath}
                    fill="none"
                    stroke={mode === "cash_flow" ? "#22C55E" : "var(--ink)"}
                    strokeWidth="2.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                )}
              </>
            )}

            {svgGeometry.coords.map((pt, idx) => (
              <g key={pt.label + idx}>
                <rect
                  x={Math.max(0, pt.x - svgGeometry.w / Math.max(2, svgGeometry.coords.length * 2))}
                  y={0}
                  width={svgGeometry.w / Math.max(1, svgGeometry.coords.length)}
                  height={svgGeometry.h}
                  fill="transparent"
                  onMouseEnter={() => setHoveredIdx(idx)}
                  style={{ cursor: "crosshair" }}
                />
                {mode !== "daily" && hoveredIdx === idx && (
                  <circle
                    cx={pt.x}
                    cy={pt.y}
                    r="4.5"
                    fill="var(--surface)"
                    stroke={mode === "cash_flow" ? "#22C55E" : "var(--ink)"}
                    strokeWidth="2.5"
                  />
                )}
              </g>
            ))}
          </svg>

          <div className="hero-chart-xaxis">
            {xTicks.map((t, i) => (
              <span key={`${t}-${i}`}>{t}</span>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
