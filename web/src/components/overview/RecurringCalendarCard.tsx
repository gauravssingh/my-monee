import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { Bill, Subscription } from "../../api";
import { formatMoney } from "../../format";
import { getCategoryIcon } from "../../utils/categoryIcons";
import MonthStrip from "../MonthStrip";

interface RecurringCalendarCardProps {
  subscriptions: Subscription[];
  bills: Bill[];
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
  dayOfMonth: number | null;
  itemMonth: number | null;
  itemYear: number | null;
  daysUntil: number | null;
  isPaid: boolean;
  icon: string;
}

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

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

export default function RecurringCalendarCard({
  subscriptions,
  bills,
  currency,
  year,
  month,
  onChangeMonth,
  loading = false,
}: RecurringCalendarCardProps) {
  const [paidOpen, setPaidOpen] = useState(false);
  const [upcomingOpen, setUpcomingOpen] = useState(true);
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
      const effectiveDate = bill.paid_in_period && bill.paid_date ? bill.paid_date : bill.due_date;
      const parsed = parseDateParts(effectiveDate);
      const isPaid = Boolean(bill.paid_in_period) || bill.status === "paid" || (parsed ? parsed.daysUntil < 0 : false);
      out.push({
        id: `bill-${bill.id}`,
        name: bill.name,
        amount: bill.paid_in_period && bill.paid_amount != null ? bill.paid_amount : bill.expected_amount || 0,
        frequency: bill.frequency || "monthly",
        dateStr: effectiveDate,
        dayOfMonth: parsed ? parsed.d : bill.expected_day ?? null,
        itemMonth: parsed ? parsed.m : null,
        itemYear: parsed ? parsed.y : null,
        daysUntil: parsed ? parsed.daysUntil : null,
        isPaid,
        icon: getCategoryIcon(bill.name),
      });
    }
    return out.sort((a, b) => (a.daysUntil ?? 999) - (b.daysUntil ?? 999));
  }, [subscriptions, bills]);

  const dayItemsMap = useMemo(() => {
    const map = new Map<number, CalendarItem[]>();
    for (const item of items) {
      if (!item.dayOfMonth) continue;
      // Match either exact year/month or monthly recurrence on that day
      const matchesMonth =
        item.itemYear === year && item.itemMonth === month
          ? true
          : item.frequency === "monthly";
      if (!matchesMonth) continue;
      const arr = map.get(item.dayOfMonth) || [];
      arr.push(item);
      map.set(item.dayOfMonth, arr);
    }
    return map;
  }, [items, year, month]);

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
  const allUpcomingItems = useMemo(() => items.filter((i) => !i.isPaid), [items]);
  const upcomingItems = useMemo(() => {
    if (selectedDay != null) {
      const filtered = allUpcomingItems.filter((i) => i.dayOfMonth === selectedDay);
      if (filtered.length > 0) return filtered;
    }
    return allUpcomingItems;
  }, [allUpcomingItems, selectedDay]);

  const paidTotal = paidItems.reduce((s, i) => s + i.amount, 0);
  const upcomingTotal = upcomingItems.reduce((s, i) => s + i.amount, 0);

  const selectedDayNote = useMemo(() => {
    const monthLabel = MONTH_SHORT[month - 1] || "";
    if (selectedDay != null) {
      const matches = dayItemsMap.get(selectedDay) || [];
      if (matches.length > 0) {
        const first = matches[0];
        const statusTag = first.isPaid ? "Paid" : "Due";
        return {
          accent: first.isPaid ? "paid" : "due",
          prefix: `${selectedDay} ${monthLabel} (${statusTag}):`,
          text: matches.map((m) => `${m.name} (${formatMoney(m.amount, currency)})`).join(" · "),
        };
      }
      return {
        accent: "neutral",
        prefix: `${selectedDay} ${monthLabel}:`,
        text: "No recurring payments",
      };
    }
    const nextBill = allUpcomingItems[0];
    if (nextBill && nextBill.dayOfMonth != null) {
      return {
        accent: "due",
        prefix: `${nextBill.dayOfMonth} ${nextBill.itemMonth ? MONTH_SHORT[nextBill.itemMonth - 1] : monthLabel}:`,
        text: `${nextBill.name} (${formatMoney(nextBill.amount, currency)})`,
      };
    }
    if (paidItems.length > 0) {
      return {
        accent: "paid",
        prefix: `${monthLabel}:`,
        text: `${paidItems.length} paid (${formatMoney(paidTotal, currency)})`,
      };
    }
    return null;
  }, [selectedDay, month, dayItemsMap, allUpcomingItems, paidItems.length, paidTotal, currency]);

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
            const hasItem = dayMatches.length > 0;
            const isSelected = cell.inMonth && selectedDay === cell.day;

            return (
              <button
                key={`${idx}-${cell.day}`}
                type="button"
                disabled={!cell.inMonth}
                onClick={() => {
                  setSelectedDay((prev) => (prev === cell.day ? null : cell.day));
                }}
                title={hasItem ? dayMatches.map((m) => `${m.name} (${formatMoney(m.amount, currency)})`).join(", ") : undefined}
                className={[
                  "recurring-cal-day",
                  !cell.inMonth ? "outside" : "",
                  isToday ? "today" : "",
                  hasItem ? "has-item" : "",
                  isSelected ? "selected" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
              >
                <span>{cell.day}</span>
                {hasItem && <span className="recurring-cal-dot" />}
              </button>
            );
          })}
        </div>

        {selectedDayNote && (
          <div className="recurring-cal-note">
            <span className={`recurring-cal-note-prefix ${selectedDayNote.accent}`}>
              {selectedDayNote.prefix}
            </span>{" "}
            <span>{selectedDayNote.text}</span>
          </div>
        )}
      </div>

      <div className="recurring-list-body">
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
                        <span className="recurring-due-pill">Paid {paidBadge}</span>
                        <span style={{ fontSize: "0.72rem", color: "var(--ink-muted)" }}>{item.frequency}</span>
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
              upcomingItems.slice(0, 4).map((item) => {
                const isUrgent = item.daysUntil != null && item.daysUntil >= 0 && item.daysUntil <= 7;
                const dueText =
                  item.daysUntil == null
                    ? "Scheduled"
                    : item.daysUntil === 0
                      ? "Due today"
                      : item.daysUntil === 1
                        ? "Due tomorrow"
                        : `Due in ${item.daysUntil} days`;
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
                      <span className={`recurring-due-pill ${isUrgent ? "urgent" : ""}`}>{dueText}</span>
                      <span className="recurring-item-amount">
                        {formatMoney(item.amount, currency)} · {item.frequency}
                      </span>
                    </div>
                  </Link>
                );
              })
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
