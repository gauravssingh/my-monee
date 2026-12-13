import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { Bill, StatementReleaseSchedule, Subscription } from "../../api";
import { formatMoney } from "../../format";
import { getAccountBrandInfo } from "../../utils/accountDisplay";
import { getCategoryIcon } from "../../utils/categoryIcons";
import AccountBrandLogo from "../common/AccountBrandLogo";
import MonthStrip from "../MonthStrip";

interface RecurringCalendarCardProps {
  subscriptions: Subscription[];
  bills: Bill[];
  statementReleases?: StatementReleaseSchedule[];
  salaryReset?: { date: string; amount: number; daysRemaining: number } | null;
  remainingPreSalaryDue?: number | null;
  currency: string;
  year: number;
  month: number; // 1-12
  onChangeMonth: (year: number, month: number) => void;
  loading?: boolean;
}

interface CalendarItem {
  id: string;
  name: string;
  amount: number;
  frequency: string;
  dateStr: string | null;
  nextDueStr?: string | null;
  dayOfMonth: number | null;
  itemMonth: number | null;
  itemYear: number | null;
  daysUntil: number | null;
  isPaid: boolean;
  icon: string;
  isCreditCard?: boolean;
  billingStatus?: string | null;
}

function doesItemMatchCalendarMonth(item: CalendarItem, year: number, month: number): boolean {
  if (item.isCreditCard) return true;
  if (item.itemYear === year && item.itemMonth === month) return true;
  if (item.isPaid) return false;
  const step = cycleStepMonths(item.frequency);
  if (step == null) return false;
  if (item.itemYear != null && item.itemMonth != null) {
    const diff = year * 12 + (month - 1) - (item.itemYear * 12 + (item.itemMonth - 1));
    return diff >= 0 && diff % step === 0;
  }
  return step === 1;
}

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function formatFrequencyLabel(freq: string): string {
  const key = (freq || "monthly").toLowerCase();
  if (key === "half_yearly" || key === "semi_annual" || key === "biannual") return "Half-Yearly";
  if (key === "quarterly") return "Quarterly";
  if (key === "yearly" || key === "annual") return "Yearly";
  if (key === "weekly") return "Weekly";
  if (key === "monthly") return "Monthly";
  return freq.replace(/_/g, " ");
}

function cycleStepMonths(freq: string): number | null {
  const key = (freq || "").toLowerCase();
  if (key === "monthly") return 1;
  if (key === "quarterly") return 3;
  if (key === "half_yearly" || key === "semi_annual" || key === "biannual") return 6;
  if (key === "yearly" || key === "annual") return 12;
  return null;
}

function parseDateParts(dateStr: string | null): { y: number; m: number; d: number; daysUntil: number } | null {
  if (!dateStr) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr);
  if (!match) return null;
  const y = Number(match[1]);
  const m = Number(match[2]);
  const d = Number(match[3]);
  const today = new Date();
  const todayUtc = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  const targetUtc = Date.UTC(y, m - 1, d);
  const daysUntil = Math.round((targetUtc - todayUtc) / 86400000);
  return { y, m, d, daysUntil };
}

function formatOrdinal(day: number): string {
  const mod100 = day % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${day}th`;
  switch (day % 10) {
    case 1:
      return `${day}st`;
    case 2:
      return `${day}nd`;
    case 3:
      return `${day}rd`;
    default:
      return `${day}th`;
  }
}

function getStatementDisplayDay(stmt: StatementReleaseSchedule): number {
  return stmt.released_in_period && stmt.actual_day != null ? stmt.actual_day : stmt.expected_day;
}

export default function RecurringCalendarCard({
  subscriptions,
  bills,
  statementReleases = [],
  salaryReset = null,
  remainingPreSalaryDue = null,
  currency,
  year,
  month,
  onChangeMonth,
  loading = false,
}: RecurringCalendarCardProps) {
  const [paidOpen, setPaidOpen] = useState(false);
  const [upcomingOpen, setUpcomingOpen] = useState(true);
  const [statementsOpen, setStatementsOpen] = useState(true);
  const [selectedDay, setSelectedDay] = useState<number | null>(null);

  useEffect(() => {
    setSelectedDay(null);
  }, [year, month]);

  const now = new Date();
  const todayYear = now.getFullYear();
  const todayMonth = now.getMonth() + 1;
  const todayDate = now.getDate();

  const items = useMemo<CalendarItem[]>(() => {
    const out: CalendarItem[] = [];
    for (const sub of subscriptions) {
      if (sub.status === "cancelled" || sub.status === "paused" || sub.status === "ignored") continue;
      const effectiveDate = sub.paid_in_period && sub.paid_date ? sub.paid_date : sub.next_billing_date;
      const parsed = parseDateParts(effectiveDate);
      const isPaid = Boolean(sub.paid_in_period) || (parsed ? parsed.daysUntil < 0 : false);
      out.push({
        id: `sub-${sub.id}`,
        name: sub.name,
        amount: sub.paid_in_period && sub.paid_amount != null ? sub.paid_amount : sub.amount || 0,
        frequency: sub.billing_frequency || "monthly",
        dateStr: effectiveDate,
        dayOfMonth: parsed ? parsed.d : sub.expected_day ?? null,
        itemMonth: parsed ? parsed.m : null,
        itemYear: parsed ? parsed.y : null,
        daysUntil: parsed ? parsed.daysUntil : null,
        isPaid,
        icon: getCategoryIcon(sub.name),
      });
    }
    for (const bill of bills) {
      if (bill.status === "cancelled" || bill.status === "paused" || bill.status === "ignored") continue;
      const isCC = bill.bill_type === "CREDIT_CARD";
      const effectiveDate = bill.paid_in_period && bill.paid_date ? bill.paid_date : bill.due_date;
      const parsed = parseDateParts(effectiveDate);
      const isPaid = isCC
        ? Boolean(bill.paid_in_period)
        : Boolean(bill.paid_in_period) || bill.status === "paid" || (parsed ? parsed.daysUntil < 0 : false);
      out.push({
        id: `bill-${bill.id}`,
        name: bill.name,
        amount: bill.paid_in_period && bill.paid_amount != null ? bill.paid_amount : bill.expected_amount || 0,
        frequency: bill.frequency || "monthly",
        dateStr: effectiveDate,
        nextDueStr: bill.due_date,
        dayOfMonth: parsed ? parsed.d : bill.expected_day ?? null,
        itemMonth: parsed ? parsed.m : null,
        itemYear: parsed ? parsed.y : null,
        daysUntil: parsed ? parsed.daysUntil : null,
        isPaid,
        icon: isCC ? "💳" : getCategoryIcon(bill.name),
        isCreditCard: isCC,
        billingStatus: bill.billing_status ?? null,
      });

      // If this month's CC payment was already made, still surface running spend for the next upcoming cycle release
      if (isCC && isPaid && bill.cycle_spend != null && bill.cycle_spend > 0 && bill.account_id) {
        const sr = statementReleases.find((s) => s.account_id === bill.account_id && !s.released_in_period);
        if (sr) {
          const srParsed = parseDateParts(sr.expected_date);
          out.push({
            id: `cc-cycle-${bill.account_id}`,
            name: `${bill.name.replace(/\s+Bill$/i, "")} (Cycle)`,
            amount: bill.cycle_spend,
            frequency: "cycle spend",
            dateStr: sr.expected_date,
            dayOfMonth: srParsed ? srParsed.d : sr.expected_day,
            itemMonth: srParsed ? srParsed.m : month,
            itemYear: srParsed ? srParsed.y : year,
            daysUntil: srParsed ? srParsed.daysUntil : null,
            isPaid: false,
            icon: "💳",
            isCreditCard: true,
            billingStatus: "accruing",
          });
        }
      }
    }
    return out.sort((a, b) => (a.daysUntil ?? 999) - (b.daysUntil ?? 999));
  }, [subscriptions, bills, statementReleases, month, year]);

  const dayItemsMap = useMemo(() => {
    const map = new Map<number, CalendarItem[]>();
    for (const item of items) {
      if (!item.dayOfMonth || !doesItemMatchCalendarMonth(item, year, month)) continue;
      const arr = map.get(item.dayOfMonth) || [];
      arr.push(item);
      map.set(item.dayOfMonth, arr);
    }
    return map;
  }, [items, year, month]);

  const dayStatementsMap = useMemo(() => {
    const map = new Map<number, StatementReleaseSchedule[]>();
    for (const sr of statementReleases) {
      const day = getStatementDisplayDay(sr);
      if (!day) continue;
      const arr = map.get(day) || [];
      arr.push(sr);
      map.set(day, arr);
    }
    return map;
  }, [statementReleases]);

  const salaryResetDay = useMemo(() => {
    if (!salaryReset?.date) return null;
    const parsed = parseDateParts(salaryReset.date);
    if (!parsed || parsed.y !== year || parsed.m !== month) return null;
    return parsed.d;
  }, [salaryReset, year, month]);

  const calendarCells = useMemo(() => {
    const firstDayWeekday = new Date(year, month - 1, 1).getDay();
    const daysInMonth = new Date(year, month, 0).getDate();
    const prevMonthDays = new Date(year, month - 1, 0).getDate();

    const cells: Array<{ day: number; inMonth: boolean }> = [];
    for (let i = firstDayWeekday - 1; i >= 0; i--) {
      cells.push({ day: prevMonthDays - i, inMonth: false });
    }
    for (let d = 1; d <= daysInMonth; d++) {
      cells.push({ day: d, inMonth: true });
    }
    const trailing = (7 - (cells.length % 7)) % 7;
    for (let d = 1; d <= trailing; d++) {
      cells.push({ day: d, inMonth: false });
    }
    return cells;
  }, [year, month]);

  const paidItems = useMemo(() => items.filter((i) => i.isPaid), [items]);
  const allUpcomingItems = useMemo(
    () => items.filter((i) => !i.isPaid && doesItemMatchCalendarMonth(i, year, month)),
    [items, year, month]
  );
  const upcomingItems = useMemo(() => {
    if (selectedDay != null) {
      const filtered = allUpcomingItems.filter((i) => i.dayOfMonth === selectedDay);
      if (filtered.length > 0) return filtered;
    }
    return allUpcomingItems;
  }, [allUpcomingItems, selectedDay]);

  const paidTotal = paidItems.reduce((s, i) => s + i.amount, 0);
  const upcomingTotal = upcomingItems.reduce((s, i) => s + i.amount, 0);

  const selectedDayNotes = useMemo(() => {
    const monthLabel = MONTH_SHORT[month - 1] || "";
    const notes: Array<{ accent: "paid" | "due" | "statement" | "salary" | "neutral"; prefix: string; text: string }> = [];

    if (selectedDay != null) {
      const matches = dayItemsMap.get(selectedDay) || [];
      const stmtMatches = dayStatementsMap.get(selectedDay) || [];
      const isSalaryDay = salaryResetDay != null && selectedDay === salaryResetDay && salaryReset != null;

      if (isSalaryDay && salaryReset) {
        notes.push({
          accent: "salary",
          prefix: `${selectedDay} ${monthLabel} (Salary):`,
          text: `Expected reset ~${formatMoney(salaryReset.amount, currency)}`,
        });
      }

      if (matches.length > 0) {
        const first = matches[0];
        const statusTag = first.isPaid ? "Paid" : "Due";
        notes.push({
          accent: first.isPaid ? "paid" : "due",
          prefix: `${selectedDay} ${monthLabel} (${statusTag}):`,
          text: matches.map((m) => `${m.name} (${formatMoney(m.amount, currency)})`).join(" · "),
        });
      }

      if (stmtMatches.length > 0) {
        const allReleased = stmtMatches.every((s) => s.released_in_period);
        const label = allReleased ? "Released" : "Stmt";
        notes.push({
          accent: "statement",
          prefix: `${selectedDay} ${monthLabel} (${label}):`,
          text: stmtMatches
            .map((s) => {
              const shortName = s.account_name.replace(/\s+Credit\s+Card$/i, "").trim();
              const cardTag = s.card_last4 ? `••${s.card_last4}` : "";
              const base = `${shortName}${cardTag ? ` ${cardTag}` : ""}`;
              if (s.released_in_period && s.total_due != null) {
                return `${base} (${formatMoney(s.total_due, currency)} due)`;
              }
              if (!s.released_in_period && s.typical_email_day && s.typical_email_day !== s.typical_day) {
                return `${base} (email ~${formatOrdinal(s.typical_email_day)})`;
              }
              return base;
            })
            .join(" · "),
        });
      }

      if (notes.length > 0) return notes;

      return [
        {
          accent: "neutral" as const,
          prefix: `${selectedDay} ${monthLabel}:`,
          text: "No recurring payments or statements",
        },
      ];
    }

    const nextBill = allUpcomingItems[0];
    if (nextBill && nextBill.dayOfMonth != null) {
      notes.push({
        accent: "due",
        prefix: `${nextBill.dayOfMonth} ${nextBill.itemMonth ? MONTH_SHORT[nextBill.itemMonth - 1] : monthLabel}:`,
        text: `${nextBill.name} (${formatMoney(nextBill.amount, currency)})`,
      });
      return notes;
    }

    if (paidItems.length > 0) {
      notes.push({
        accent: "paid",
        prefix: `${monthLabel}:`,
        text: `${paidItems.length} paid (${formatMoney(paidTotal, currency)})`,
      });
      return notes;
    }

    if (statementReleases.length > 0) {
      const nextStmt = statementReleases.find((s) => !s.released_in_period) || statementReleases[0];
      const day = getStatementDisplayDay(nextStmt);
      notes.push({
        accent: "statement",
        prefix: `${day} ${monthLabel} (${nextStmt.released_in_period ? "Released" : "Statement"}):`,
        text: nextStmt.account_name,
      });
      return notes;
    }

    return notes;
  }, [selectedDay, month, dayItemsMap, dayStatementsMap, salaryResetDay, salaryReset, allUpcomingItems, paidItems.length, paidTotal, statementReleases, currency]);

  return (
    <aside className="recurring-bento-card" aria-label="Recurring Payments">
      <div className="recurring-cal-dark">
        <div className="recurring-cal-header">
          <div className="recurring-cal-title">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="10" />
              <polyline points="12 6 12 12 16 14" />
            </svg>
            <span>Recurring Payments</span>
          </div>
          <Link to="/recurring" className="recurring-cal-add-btn" title="Manage recurring payments" aria-label="Manage recurring payments">
            +
          </Link>
        </div>

        <div className="recurring-cal-month-strip">
          <MonthStrip
            year={year}
            month={month}
            onChange={(y, m) => {
              setSelectedDay(null);
              onChangeMonth(y, m);
            }}
            disabled={loading}
            variant="dark"
          />
        </div>

        <div className="recurring-cal-weekdays">
          {WEEKDAYS.map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>

        <div className="recurring-cal-days">
          {calendarCells.map((cell, idx) => {
            const isToday = cell.inMonth && year === todayYear && month === todayMonth && cell.day === todayDate;
            const dayMatches = cell.inMonth ? dayItemsMap.get(cell.day) || [] : [];
            const dayStatements = cell.inMonth ? dayStatementsMap.get(cell.day) || [] : [];
            const hasItem = dayMatches.length > 0;
            const hasStatement = dayStatements.length > 0;
            const hasSalaryReset = cell.inMonth && salaryResetDay === cell.day;
            const isSelected = cell.inMonth && selectedDay === cell.day;

            const tooltipParts: string[] = [];
            if (hasSalaryReset && salaryReset) {
              tooltipParts.push(`Expected salary reset (~${formatMoney(salaryReset.amount, currency)})`);
            }
            for (const m of dayMatches) {
              tooltipParts.push(`${m.name} (${formatMoney(m.amount, currency)})`);
            }
            for (const s of dayStatements) {
              tooltipParts.push(
                `${s.account_name} statement ${s.released_in_period ? "released" : `usually ${formatOrdinal(s.typical_day)}`}`
              );
            }

            return (
              <button
                key={`${idx}-${cell.day}`}
                type="button"
                disabled={!cell.inMonth}
                onClick={() => {
                  setSelectedDay((prev) => (prev === cell.day ? null : cell.day));
                }}
                title={tooltipParts.length > 0 ? tooltipParts.join(" • ") : undefined}
                className={[
                  "recurring-cal-day",
                  !cell.inMonth ? "outside" : "",
                  isToday ? "today" : "",
                  hasItem ? "has-item" : "",
                  hasStatement ? "has-statement" : "",
                  hasSalaryReset ? "has-salary" : "",
                  isSelected ? "selected" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
              >
                <span>{cell.day}</span>
                {(hasItem || hasStatement || hasSalaryReset) && (
                  <span className="recurring-cal-dots" aria-hidden="true">
                    {hasItem && <span className="recurring-cal-dot" />}
                    {hasStatement && <span className="recurring-cal-dot statement" />}
                    {hasSalaryReset && <span className="recurring-cal-dot salary" />}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        {(statementReleases.length > 0 || salaryResetDay != null) && (
          <div className="recurring-cal-legend" aria-label="Calendar legend">
            <span className="recurring-cal-legend-item">
              <span className="recurring-cal-dot" />
              <span>Recurring</span>
            </span>
            {statementReleases.length > 0 && (
              <span className="recurring-cal-legend-item">
                <span className="recurring-cal-dot statement" />
                <span>Statement</span>
              </span>
            )}
            {salaryResetDay != null && (
              <span className="recurring-cal-legend-item">
                <span className="recurring-cal-dot salary" />
                <span>Salary reset</span>
              </span>
            )}
          </div>
        )}

        {salaryReset && (
          <div className="recurring-cal-reset-bar">
            <span>
              Next salary:{" "}
              <strong>
                {parseDateParts(salaryReset.date)?.d ?? ""} {MONTH_SHORT[(parseDateParts(salaryReset.date)?.m ?? month) - 1]}
              </strong>{" "}
              (~{formatMoney(salaryReset.amount, currency)})
            </span>
            {remainingPreSalaryDue != null && (
              <span>
                Due left: <strong>{formatMoney(remainingPreSalaryDue, currency)}</strong>
              </span>
            )}
          </div>
        )}

        {selectedDayNotes.length > 0 && (
          <div className="recurring-cal-note">
            {selectedDayNotes.map((note, idx) => (
              <div key={`${note.accent}-${idx}`} className="recurring-cal-note-line">
                <span className={`recurring-cal-note-prefix ${note.accent}`}>{note.prefix}</span>{" "}
                <span>{note.text}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="recurring-list-body">
        {loading && subscriptions.length === 0 && bills.length === 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 8, padding: "4px 0" }} aria-hidden="true">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="recurring-item-card" style={{ cursor: "default", gap: 8 }}>
                <div className="recurring-item-top">
                  <div className="recurring-item-name-wrap" style={{ flex: 1 }}>
                    <span className="skeleton-box" style={{ width: 30, height: 30, borderRadius: 8 }} />
                    <span className="skeleton-box" style={{ width: "62%", height: 13 }} />
                  </div>
                  <span className="skeleton-box" style={{ width: 32, height: 30, borderRadius: 8 }} />
                </div>
                <div className="recurring-item-bottom">
                  <span className="skeleton-box" style={{ width: 68, height: 18 }} />
                  <span className="skeleton-box" style={{ width: 58, height: 13 }} />
                </div>
              </div>
            ))}
          </div>
        ) : (
        <>
        <button
          type="button"
          className="recurring-group-toggle"
          onClick={() => setPaidOpen((v) => !v)}
        >
          <span className="recurring-group-toggle-left">
            <span>{paidOpen ? "▾" : "▸"}</span>
            <span>Paid ({paidItems.length})</span>
          </span>
          <span style={{ fontVariantNumeric: "tabular-nums" }}>{formatMoney(paidTotal, currency)}</span>
        </button>

        {paidOpen && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8, paddingBottom: 4 }}>
            {paidItems.length === 0 ? (
              <div style={{ fontSize: "0.76rem", color: "var(--ink-muted)", padding: "4px 6px" }}>
                No payments recorded this month.
              </div>
            ) : (
              paidItems.slice(0, 6).map((item) => {
                const paidBadge =
                  item.dayOfMonth != null
                    ? `${item.dayOfMonth} ${item.itemMonth ? MONTH_SHORT[item.itemMonth - 1]?.toUpperCase() : MONTH_SHORT[month - 1]?.toUpperCase()}`
                    : null;
                const nextDueParts =
                  !item.isCreditCard && (cycleStepMonths(item.frequency) ?? 1) > 1 && item.nextDueStr
                    ? parseDateParts(item.nextDueStr)
                    : null;
                const nextDueText = nextDueParts
                  ? `Next ${nextDueParts.d} ${MONTH_SHORT[nextDueParts.m - 1]?.toUpperCase()} ${nextDueParts.y}`
                  : null;
                return (
                  <Link
                    key={item.id}
                    to="/recurring"
                    className={`recurring-item-card ${selectedDay != null && item.dayOfMonth === selectedDay ? "highlighted" : ""}`}
                  >
                    <div className="recurring-item-top">
                      <div className="recurring-item-name-wrap">
                        <span className="recurring-item-avatar">{item.icon}</span>
                        <span className="recurring-item-name">{item.name}</span>
                      </div>
                      <span className="recurring-item-amount">{formatMoney(item.amount, currency)}</span>
                    </div>
                    {paidBadge && (
                      <div className="recurring-item-bottom" style={{ marginTop: 4 }}>
                        <span className="recurring-due-pill">
                          Paid {paidBadge}
                          {nextDueText ? ` · ${nextDueText}` : ""}
                        </span>
                        <span style={{ fontSize: "0.72rem", color: "var(--ink-muted)" }}>{formatFrequencyLabel(item.frequency)}</span>
                      </div>
                    )}
                  </Link>
                );
              })
            )}
          </div>
        )}

        <button
          type="button"
          className="recurring-group-toggle"
          style={{ borderBottom: upcomingOpen ? "none" : "1px solid var(--border)" }}
          onClick={() => setUpcomingOpen((v) => !v)}
        >
          <span className="recurring-group-toggle-left">
            <span>{upcomingOpen ? "▾" : "▸"}</span>
            <span>Upcoming{selectedDay != null ? ` (Day ${selectedDay})` : ` (${upcomingItems.length})`}</span>
          </span>
          <span style={{ fontVariantNumeric: "tabular-nums" }}>{formatMoney(upcomingTotal, currency)}</span>
        </button>

        {upcomingOpen && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {upcomingItems.length === 0 ? (
              <div style={{ padding: "10px 6px", fontSize: "0.78rem", color: "var(--ink-muted)", lineHeight: 1.45 }}>
                No upcoming recurring bills or subscriptions tracked yet.{" "}
                <Link to="/recurring" style={{ color: "var(--ink)", fontWeight: 700, textDecoration: "underline" }}>
                  Configure recurring →
                </Link>
              </div>
            ) : (
              upcomingItems.slice(0, 8).map((item) => {
                const isAccruing = item.billingStatus === "accruing";
                const isUrgent = !isAccruing && item.daysUntil != null && item.daysUntil >= 0 && item.daysUntil <= 7;
                const dueText = isAccruing
                  ? item.daysUntil == null
                    ? "Cycle spend"
                    : item.daysUntil === 0
                      ? "Closes today"
                      : item.daysUntil === 1
                        ? "Closes tomorrow"
                        : item.daysUntil > 0
                          ? `Cycle in ${item.daysUntil}d`
                          : "Cycle spend"
                  : item.daysUntil == null
                    ? "Scheduled"
                    : item.daysUntil === 0
                      ? "Due today"
                      : item.daysUntil === 1
                        ? "Due tomorrow"
                        : item.daysUntil > 0
                          ? `Due in ${item.daysUntil} days`
                          : "Due";
                const monthBadge = item.itemMonth ? MONTH_SHORT[item.itemMonth - 1]?.toUpperCase() : MONTH_SHORT[month - 1]?.toUpperCase();

                return (
                  <Link
                    key={item.id}
                    to="/recurring"
                    className={`recurring-item-card ${selectedDay != null && item.dayOfMonth === selectedDay ? "highlighted" : ""}`}
                  >
                    <div className="recurring-item-top">
                      <div className="recurring-item-name-wrap">
                        <span className="recurring-item-avatar">{item.icon}</span>
                        <span className="recurring-item-name">{item.name}</span>
                      </div>
                      {item.dayOfMonth != null && (
                        <div className="recurring-date-badge">
                          <strong>{item.dayOfMonth}</strong>
                          <span>{monthBadge}</span>
                        </div>
                      )}
                    </div>
                    <div className="recurring-item-bottom">
                      <span className={`recurring-due-pill ${isUrgent ? "urgent" : isAccruing ? "statement" : ""}`}>{dueText}</span>
                      <span className="recurring-item-amount">
                        {formatMoney(item.amount, currency)} · {isAccruing ? "cycle" : formatFrequencyLabel(item.frequency)}
                      </span>
                    </div>
                  </Link>
                );
              })
            )}
          </div>
        )}

        {statementReleases.length > 0 && (
          <>
            <button
              type="button"
              className="recurring-group-toggle"
              style={{ borderBottom: statementsOpen ? "none" : "1px solid var(--border)" }}
              onClick={() => setStatementsOpen((v) => !v)}
            >
              <span className="recurring-group-toggle-left">
                <span>{statementsOpen ? "▾" : "▸"}</span>
                <span>Card Statements ({statementReleases.length})</span>
              </span>
              <span style={{ fontSize: "0.72rem", color: "var(--ink-muted)", fontWeight: 600, whiteSpace: "nowrap" }}>
                Monthly
              </span>
            </button>

            {statementsOpen && (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {statementReleases.map((stmt) => {
                  const displayDay = getStatementDisplayDay(stmt);
                  const monthBadge = MONTH_SHORT[month - 1]?.toUpperCase() || "";
                  const brandInfo = getAccountBrandInfo(stmt.account_name, "CREDIT_CARD", stmt.card_last4);
                  const isDayHighlighted = selectedDay != null && displayDay === selectedDay;
                  const statusLabel = stmt.released_in_period
                    ? "Released"
                    : stmt.typical_email_day && stmt.typical_email_day !== stmt.typical_day
                      ? `~${formatOrdinal(stmt.typical_day)} (email ~${formatOrdinal(stmt.typical_email_day)})`
                      : `Usually ${formatOrdinal(stmt.typical_day)}`;

                  return (
                    <Link
                      key={stmt.account_id}
                      to="/statements"
                      className={`recurring-item-card ${isDayHighlighted ? "highlighted" : ""}`}
                    >
                      <div className="recurring-item-top">
                        <div className="recurring-item-name-wrap">
                          <AccountBrandLogo brand={brandInfo.brand} size={28} />
                          <span className="recurring-item-name">{stmt.account_name}</span>
                        </div>
                        <div className="recurring-date-badge statement">
                          <strong>{displayDay}</strong>
                          <span>{monthBadge}</span>
                        </div>
                      </div>
                      <div className="recurring-item-bottom">
                        <span className={`recurring-due-pill ${stmt.released_in_period ? "released" : "statement"}`}>
                          {statusLabel}
                        </span>
                        <span className="recurring-item-amount">
                          {stmt.released_in_period && stmt.total_due != null
                            ? `${formatMoney(stmt.total_due, currency)} due`
                            : stmt.card_last4
                              ? `••${stmt.card_last4}`
                              : stmt.statement_count > 0
                                ? `${stmt.statement_count} stmts`
                                : "Configured"}
                        </span>
                      </div>
                    </Link>
                  );
                })}
              </div>
            )}
          </>
        )}
          </>
        )}
      </div>
    </aside>
  );
}
