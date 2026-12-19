import { useId, useMemo, useState } from "react";
import type { CashflowRunway, FinancialTrends, Overview } from "../../api";
import { formatCompactMoney, formatMoney } from "../../format";
import {
  describeSwipeRouting,
  type DerivedRunwayState,
  type RunwayMode,
} from "../../utils/cashflowRunway";

interface BalanceHeroCardProps {
  currency: string;
  overview: Overview;
  trends: FinancialTrends | null;
  runway?: CashflowRunway | null;
  derivedRunway?: DerivedRunwayState | null;
  runwayMode?: RunwayMode;
  onToggleCardPreSalary?: (accountId: string, preSalary: boolean) => void;
  onOpenTrendModal: (metric: "spent" | "income" | "cash_flow") => void;
}

type HeroMode = "runway" | "spent" | "cash_flow" | "daily";

function shortMonthName(year: number, month: number): string {
  return new Date(year, month - 1, 1).toLocaleDateString("en-IN", { month: "short" });
}

function shortDateLabel(iso: string | null | undefined): string {
  if (!iso) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  const dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return dt.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

export default function BalanceHeroCard({
  currency,
  overview,
  trends,
  runway = null,
  derivedRunway = null,
  runwayMode = "carryover",
  onToggleCardPreSalary,
  onOpenTrendModal,
}: BalanceHeroCardProps) {
  const [mode, setMode] = useState<HeroMode>("runway");
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [simSwipeDay, setSimSwipeDay] = useState<number | null>(null);
  const gradId = useId();

  const asOfDay = useMemo(() => {
    if (!runway?.as_of) return new Date().getDate();
    const m = /^\d{4}-\d{2}-(\d{2})/.exec(runway.as_of);
    return m ? Number(m[1]) : new Date().getDate();
  }, [runway]);

  const effectiveSwipeDay = simSwipeDay ?? asOfDay;

  const swipeDayOptions = useMemo(() => {
    const days = new Set<number>([asOfDay]);
    if (runway) {
      const daysInMo = new Date(runway.period.year, runway.period.month, 0).getDate();
      for (const c of runway.card_routes) {
        if (c.cycle_known && c.billing_cycle_end_day != null) {
          const postCutoffDay = Math.min(daysInMo, c.billing_cycle_end_day + 1);
          if (postCutoffDay > asOfDay) days.add(postCutoffDay);
        }
      }
    }
    return Array.from(days).sort((a, b) => a - b).slice(0, 4);
  }, [asOfDay, runway]);

  const effectiveMode: HeroMode =
    mode === "runway" && (!runway || !derivedRunway) ? "spent" : mode;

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

    if ((effectiveMode === "spent" || effectiveMode === "daily") && overview.daily_spending.length > 0) {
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
          value: effectiveMode === "spent" ? running : daySpent,
          prevValue: effectiveMode === "spent" && (overview.prev_daily_spending?.length || 0) > 0 ? prevRunning : undefined,
        });
      }
      if (pts.length > 0) return pts;
    }

    if (trends && trends.points.length > 1) {
      return trends.points.map((p) => ({
        label: p.label,
        value: effectiveMode === "cash_flow" ? p.net_cash_flow : p.spent,
      }));
    }

    return effectiveMode === "cash_flow"
      ? [
          { label: "Income", value: overview.summary.income },
          { label: "Net", value: overview.summary.net_cash_flow },
        ]
      : [
          { label: "Start", value: 0 },
          { label: "Current", value: overview.summary.spent },
        ];
  }, [effectiveMode, overview, trends]);

  const heroValue =
    effectiveMode === "cash_flow" ? overview.summary.net_cash_flow : overview.summary.spent;

  const { deltaText, isNegative } = useMemo(() => {
    if (effectiveMode === "spent" || effectiveMode === "daily") {
      const pct = overview.month_comparison.spent_change_pct;
      if (pct == null) return { deltaText: `${overview.summary.transaction_count} transactions this month`, isNegative: false };
      if (effectiveMode === "daily") {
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
  }, [effectiveMode, overview, currency, chartSeries.length]);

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
    const minV = effectiveMode === "daily" ? 0 : Math.min(...allVals);
    const maxV = Math.max(...allVals);
    const span = maxV - minV || Math.max(1, Math.abs(maxV) * 0.25);
    const floorV = effectiveMode === "daily" ? 0 : minV - span * 0.18;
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
  }, [chartSeries, effectiveMode]);

  const xTicks = useMemo(() => {
    const formatTick = (lbl: string) => lbl.replace(/\s+20(\d{2})$/, " '$1");
    if (chartSeries.length <= 4) return chartSeries.map((c) => formatTick(c.label));
    return [0, Math.floor((chartSeries.length - 1) / 3), Math.floor(((chartSeries.length - 1) * 2) / 3), chartSeries.length - 1].map(
      (i) => formatTick(chartSeries[i]?.label ?? "")
    );
  }, [chartSeries]);

  const activePoint = hoveredIdx != null ? svgGeometry.coords[hoveredIdx] : null;

  const monthShort = shortMonthName(overview.period.year, overview.period.month);
  const nextMonthNum = overview.period.month === 12 ? 1 : overview.period.month + 1;
  const nextMonthYear = overview.period.month === 12 ? overview.period.year + 1 : overview.period.year;
  const nextMonthShort = shortMonthName(nextMonthYear, nextMonthNum);
  const twoMonthsNum = nextMonthNum === 12 ? 1 : nextMonthNum + 1;
  const twoMonthsYear = nextMonthNum === 12 ? nextMonthYear + 1 : nextMonthYear;
  const twoMonthsShort = shortMonthName(twoMonthsYear, twoMonthsNum);

  return (
    <section className="balance-hero-card" aria-label="Cashflow Runway and Spend Pace">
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
                  {effectiveMode === "runway" && runway
                    ? `Salary-to-Salary Runway (${shortDateLabel(runway.salary_cycle.inflow_date)} → ${shortDateLabel(runway.salary_cycle.next_salary_date)})`
                    : effectiveMode === "cash_flow"
                      ? "Net Cash Flow"
                      : effectiveMode === "daily"
                        ? "Daily Outflow Pace"
                        : "Spend Pace"}
                </span>
              </span>
            </span>

            <div className="hero-mode-pills" role="tablist" aria-label="Hero chart mode">
              {runway && derivedRunway && (
                <button
                  type="button"
                  className={`hero-mode-pill ${effectiveMode === "runway" ? "active" : ""}`}
                  onClick={() => setMode("runway")}
                >
                  Runway
                </button>
              )}
              <button
                type="button"
                className={`hero-mode-pill ${effectiveMode === "spent" ? "active" : ""}`}
                onClick={() => setMode("spent")}
              >
                Spend
              </button>
              <button
                type="button"
                className={`hero-mode-pill ${effectiveMode === "cash_flow" ? "active" : ""}`}
                onClick={() => setMode("cash_flow")}
              >
                Net
              </button>
              <button
                type="button"
                className={`hero-mode-pill ${effectiveMode === "daily" ? "active" : ""}`}
                onClick={() => setMode("daily")}
              >
                Daily
              </button>
            </div>
          </div>

          {effectiveMode === "runway" && runway && derivedRunway ? (
            <div style={{ marginTop: 8 }}>
              <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                <div>
                  <div
                    className="hero-balance-figure"
                    style={{
                      margin: "2px 0 4px",
                      color: derivedRunway.headlineSafe < 0 ? "var(--debit)" : "var(--ink)",
                    }}
                  >
                    {formatMoney(derivedRunway.headlineSafe, currency)} safe left
                  </div>
                  <div style={{ fontSize: "0.78rem", fontWeight: 550, color: "var(--ink-secondary)" }}>
                    {runwayMode === "carryover"
                      ? `After ${formatCompactMoney(derivedRunway.paidInCycle, currency)} paid in cycle, ${formatMoney(derivedRunway.remainingPreSalaryDue, currency)} due pre-reset & ${formatMoney(derivedRunway.carryoverHoldback, currency)} next-cycle reserve`
                      : `Operating ${formatMoney(derivedRunway.operatingCash, currency)} minus ${formatMoney(derivedRunway.remainingPreSalaryDue, currency)} bills due before reset`}
                  </div>
                </div>
                <span
                  className={`runway-daily-badge ${derivedRunway.dailySafe < 0 ? "negative" : ""}`}
                  title="Even daily discretionary pace until next salary credit"
                >
                  {formatMoney(derivedRunway.dailySafe, currency)} / day · {derivedRunway.daysRemaining}d left
                </span>
              </div>

              {/* Waterline Segmented Bar */}
              {(() => {
                const holdAmt = runwayMode === "carryover" ? derivedRunway.carryoverHoldback : 0;
                const freeSeg = Math.max(0, derivedRunway.headlineSafe);
                const deficit = derivedRunway.headlineSafe < 0 ? Math.abs(derivedRunway.headlineSafe) : 0;
                const denom = Math.max(
                  1,
                  derivedRunway.paidInCycle + derivedRunway.remainingPreSalaryDue + holdAmt + freeSeg
                );
                const pPaid = (derivedRunway.paidInCycle / denom) * 100;
                const pDue = (derivedRunway.remainingPreSalaryDue / denom) * 100;
                const pHold = (holdAmt / denom) * 100;
                const pFree = (freeSeg / denom) * 100;

                return (
                  <div className="runway-waterline-wrap">
                    <div className="runway-waterline-track" role="img" aria-label="Operating cash allocation bar">
                      {pPaid > 0 && (
                        <div
                          className="runway-wl-seg paid"
                          style={{ width: `${pPaid.toFixed(1)}%` }}
                          title={`Paid in cycle: ${formatMoney(derivedRunway.paidInCycle, currency)}`}
                        />
                      )}
                      {pDue > 0 && (
                        <div
                          className="runway-wl-seg due"
                          style={{ width: `${pDue.toFixed(1)}%` }}
                          title={`Due pre-salary: ${formatMoney(derivedRunway.remainingPreSalaryDue, currency)}`}
                        />
                      )}
                      {pHold > 0 && (
                        <div
                          className="runway-wl-seg hold"
                          style={{ width: `${pHold.toFixed(1)}%` }}
                          title={`Next-cycle carryover reserve: ${formatMoney(holdAmt, currency)}`}
                        />
                      )}
                      <div
                        className={`runway-wl-seg ${deficit > 0 ? "deficit" : "free"}`}
                        style={{ width: `${Math.max(deficit > 0 ? 6 : 0, pFree).toFixed(1)}%` }}
                        title={
                          deficit > 0
                            ? `Shortfall: ${formatMoney(derivedRunway.headlineSafe, currency)}`
                            : `Free to spend: ${formatMoney(derivedRunway.headlineSafe, currency)}`
                        }
                      />
                    </div>

                    <div className="runway-waterline-legend">
                      <div className="runway-wl-leg-item">
                        <span className="runway-wl-leg-top">
                          <span className="runway-wl-swatch paid" />
                          <span>Paid in Cycle</span>
                        </span>
                        <span className="runway-wl-leg-val">{formatMoney(derivedRunway.paidInCycle, currency)}</span>
                      </div>
                      <div className="runway-wl-leg-item">
                        <span className="runway-wl-leg-top">
                          <span className="runway-wl-swatch due" />
                          <span>Due Pre-Salary</span>
                        </span>
                        <span className="runway-wl-leg-val">{formatMoney(derivedRunway.remainingPreSalaryDue, currency)}</span>
                      </div>
                      <div className="runway-wl-leg-item">
                        <span className="runway-wl-leg-top">
                          <span className="runway-wl-swatch hold" />
                          <span>Next-Cycle Hold</span>
                        </span>
                        <span className="runway-wl-leg-val">{formatMoney(holdAmt, currency)}</span>
                      </div>
                      <div className="runway-wl-leg-item">
                        <span className="runway-wl-leg-top">
                          <span className={`runway-wl-swatch ${deficit > 0 ? "deficit" : "free"}`} />
                          <span>{deficit > 0 ? "Shortfall" : "Free to Spend"}</span>
                        </span>
                        <span className="runway-wl-leg-val" style={{ color: deficit > 0 ? "var(--debit)" : "var(--credit)" }}>
                          {formatMoney(derivedRunway.headlineSafe, currency)}
                        </span>
                      </div>
                    </div>
                  </div>
                );
              })()}

              {/* Staggered Card Cash-Impact Router */}
              {runway.card_routes.length > 0 && (
                <div className="runway-router-box">
                  <div className="runway-router-head">
                    <span className="runway-router-title">When Does Each Card Swipe Hit Your Bank Cash?</span>
                    <div className="runway-swipe-picker">
                      <span>Simulate swipe:</span>
                      <div className="hero-mode-pills">
                        {swipeDayOptions.map((d) => (
                          <button
                            key={d}
                            type="button"
                            className={`hero-mode-pill ${effectiveSwipeDay === d ? "active" : ""}`}
                            onClick={() => setSimSwipeDay(d)}
                          >
                            {d === asOfDay ? `${monthShort} ${d} (Today)` : `${monthShort} ${d}`}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>

                  <div className="runway-router-list">
                    {runway.card_routes.map((card) => {
                      const hitsPreNow = derivedRunway.cardHitMap[card.account_id] ?? card.default_hits_pre_salary;
                      const route = describeSwipeRouting(
                        card,
                        effectiveSwipeDay,
                        hitsPreNow,
                        monthShort,
                        nextMonthShort,
                        twoMonthsShort
                      );
                      const cycleDetail = card.cycle_known
                        ? `Cycle ${card.billing_cycle_label || "—"} · Closes ${shortDateLabel(card.next_release_date)}`
                        : "First statement cycle pending";

                      return (
                        <div key={card.account_id} className="runway-router-row">
                          <div style={{ minWidth: 0 }}>
                            <div className="runway-router-card-name">
                              <span>{card.account_name}</span>
                              {card.card_last4 && (
                                <span style={{ fontSize: "0.68rem", color: "var(--ink-muted)", fontWeight: 600 }}>
                                  ••{card.card_last4}
                                </span>
                              )}
                              {card.timing_uncertain && (
                                <span className="runway-badge-warn">New Cycle</span>
                              )}
                            </div>
                            <div className="runway-router-cycle">{cycleDetail}</div>
                          </div>

                          <div className="runway-router-amt-col">
                            <div className="runway-router-amt">
                              {formatMoney(card.expected_cash_amount, currency)}
                            </div>
                            <div className="runway-router-amt-sub">
                              {card.habit_pay_date
                                ? `Paid ~${shortDateLabel(card.habit_pay_date)}`
                                : card.formal_due_date
                                  ? `Due ${shortDateLabel(card.formal_due_date)}`
                                  : "Accruing"}
                            </div>
                            {card.projected_emi_amount > 0 && (
                              <div className="runway-router-emi-sub">
                                Includes {formatMoney(card.projected_emi_amount, currency)} projected EMI
                                {card.projected_emi_count ? ` · ${card.projected_emi_count} plan${card.projected_emi_count === 1 ? "" : "s"}` : ""}
                              </div>
                            )}
                            {(card.projected_fuel_tx_count ?? 0) > 0 && (
                              <div className="runway-router-emi-sub">
                                {(card.projected_fuel_rebate ?? 0) > 0
                                  ? `Est. fuel rebate −${formatMoney(card.projected_fuel_rebate ?? 0, currency)} (net ${(card.projected_fuel_net_adjustment ?? 0) >= 0 ? "+" : "−"}${formatMoney(Math.abs(card.projected_fuel_net_adjustment ?? 0), currency)})`
                                  : `Est. fuel surcharge +${formatMoney(card.projected_fuel_surcharge ?? 0, currency)}`}
                              </div>
                            )}
                          </div>

                          <div className="runway-router-actions">
                            <span className={`runway-route-pill ${route.tone}`}>
                              {route.label}
                            </span>
                            {onToggleCardPreSalary && (card.timing_uncertain || card.habit_differs_from_due) && (
                              <button
                                type="button"
                                className="runway-card-flip-btn"
                                onClick={() => onToggleCardPreSalary(card.account_id, !hitsPreNow)}
                                title={
                                  card.timing_uncertain
                                    ? "Switch assumed bill cash-hit between This Salary and Next Salary"
                                    : "Switch between your observed auto-pay habit and contractual due date"
                                }
                              >
                                {card.timing_uncertain
                                  ? hitsPreNow
                                    ? `Switch to ${nextMonthShort}`
                                    : `Test ${monthShort} bill`
                                  : hitsPreNow
                                    ? `Hold to ${shortDateLabel(card.formal_due_date)}`
                                    : `Use ${shortDateLabel(card.habit_pay_date)} habit`}
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <>
              <div
                className="hero-balance-figure"
                onClick={() => onOpenTrendModal(effectiveMode === "cash_flow" ? "cash_flow" : "spent")}
                style={{ cursor: "pointer" }}
                title="Click for detailed monthly trend"
              >
                {effectiveMode === "cash_flow" && heroValue > 0 ? "+" : ""}
                {formatMoney(heroValue, currency)}
              </div>

              <div className={`hero-balance-delta ${isNegative ? "negative" : ""}`} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                <span>{deltaText}</span>
                {effectiveMode === "spent" && svgGeometry.prevLinePath && (
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: "0.7rem", color: "var(--ink-muted)" }}>
                    <span style={{ width: 14, borderTop: "1.5px dashed var(--ink-muted)", display: "inline-block" }} />
                    vs prev pace
                  </span>
                )}
              </div>
            </>
          )}
        </div>

        {effectiveMode !== "runway" && (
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
                  <stop offset="0%" stopColor={effectiveMode === "cash_flow" ? "#22C55E" : "#1D2643"} stopOpacity="0.34" />
                  <stop offset="100%" stopColor={effectiveMode === "cash_flow" ? "#22C55E" : "#1D2643"} stopOpacity="0.02" />
                </linearGradient>
              </defs>

              {effectiveMode === "daily" ? (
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
                      stroke={effectiveMode === "cash_flow" ? "#22C55E" : "var(--ink)"}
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
                  {effectiveMode !== "daily" && hoveredIdx === idx && (
                    <circle
                      cx={pt.x}
                      cy={pt.y}
                      r="4.5"
                      fill="var(--surface)"
                      stroke={effectiveMode === "cash_flow" ? "#22C55E" : "var(--ink)"}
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
        )}
      </div>
    </section>
  );
}
