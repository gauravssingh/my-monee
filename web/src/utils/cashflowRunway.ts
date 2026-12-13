import type { CashflowCardRoute, CashflowRunway } from "../api";

export type RunwayMode = "carryover" | "cashonly";

export interface DerivedRunwayState {
  operatingCash: number;
  savingsReserve: number;
  combinedBankCash: number;
  paidInCycle: number;
  remainingFixedDue: number;
  preSalaryCcDue: number;
  remainingPreSalaryDue: number;
  postSalaryCcCarryover: number;
  nextMonthFixedBaseline: number;
  expectedNextSalary: number;
  daysRemaining: number;
  horizonDays: number;
  cashOnlySafe: number;
  carryoverHoldback: number;
  carryoverSafe: number;
  headlineSafe: number;
  dailySafe: number;
  twoMonthPool: number;
  twoMonthObligations: number;
  freeTwoMonths: number;
  twoMonthMonthlyPace: number;
  auditBonusApplied: number;
  cardHitMap: Record<string, boolean>;
}

/**
 * Derive interactive what-if Cashflow Runway projections from backend runway payload
 * when the user simulates a Savings->Operating transfer, toggles a card between
 * pre-salary vs post-salary cash hit, toggles Jan-Safe vs Dec-Only mode, or previews audit adjustments.
 */
export function computeDerivedRunway(
  runway: CashflowRunway | null,
  opts: {
    mode: RunwayMode;
    simulatedTransfer: number;
    cardPreSalaryOverrides: Record<string, boolean>;
    applyAuditPreview: boolean;
  }
): DerivedRunwayState | null {
  if (!runway) return null;

  const auditBonusApplied = opts.applyAuditPreview
    ? runway.audit_notes.reduce((sum, n) => sum + (n.balance_impact || 0), 0)
    : 0;

  const maxTransfer = Math.max(0, runway.balances.savings_reserve);
  const clampedTransfer = Math.max(0, Math.min(maxTransfer, opts.simulatedTransfer || 0));

  const operatingCash = runway.balances.operating_cash + auditBonusApplied + clampedTransfer;
  const savingsReserve = Math.max(0, runway.balances.savings_reserve - clampedTransfer);
  const combinedBankCash = operatingCash + savingsReserve;

  const cardHitMap: Record<string, boolean> = {};
  let preSalaryCcDue = 0;
  let postSalaryCcCarryover = 0;

  for (const card of runway.card_routes) {
    const override = opts.cardPreSalaryOverrides[card.account_id];
    const hitsPre = override !== undefined ? override : card.default_hits_pre_salary;
    cardHitMap[card.account_id] = hitsPre;
    if (hitsPre) {
      preSalaryCcDue += card.expected_cash_amount;
    } else {
      postSalaryCcCarryover += card.expected_cash_amount;
    }
  }

  const paidInCycle = runway.commitments.paid_in_cycle;
  const remainingFixedDue = runway.commitments.remaining_fixed_due;
  const remainingPreSalaryDue = remainingFixedDue + preSalaryCcDue;
  const nextMonthFixedBaseline = runway.commitments.next_month_fixed_baseline;
  const expectedNextSalary = runway.salary_cycle.expected_next_salary;
  const daysRemaining = runway.salary_cycle.days_remaining;
  const horizonDays = Math.max(1, runway.runway.horizon_days);

  const cashOnlySafe = operatingCash - remainingPreSalaryDue;
  const twoMonthPool = operatingCash + expectedNextSalary;
  const twoMonthObligations = remainingPreSalaryDue + nextMonthFixedBaseline + postSalaryCcCarryover;
  const freeTwoMonths = twoMonthPool - twoMonthObligations;
  const nextCycleMargin = expectedNextSalary - nextMonthFixedBaseline - postSalaryCcCarryover;

  let carryoverSafe: number;
  let carryoverHoldback: number;
  if (daysRemaining <= 0) {
    carryoverHoldback = Math.max(0, -nextCycleMargin);
    carryoverSafe = cashOnlySafe - carryoverHoldback;
  } else if (freeTwoMonths <= 0) {
    carryoverSafe = freeTwoMonths;
    carryoverHoldback = Math.max(0, cashOnlySafe - freeTwoMonths);
  } else {
    const proportionalThisCycle = Math.round(freeTwoMonths * (daysRemaining / horizonDays));
    carryoverSafe = Math.min(cashOnlySafe, proportionalThisCycle);
    carryoverHoldback = Math.max(0, cashOnlySafe - carryoverSafe);
  }

  const headlineSafe = opts.mode === "carryover" ? carryoverSafe : cashOnlySafe;
  const dailySafe = daysRemaining > 0 ? headlineSafe / daysRemaining : headlineSafe;
  const twoMonthMonthlyPace = freeTwoMonths / (horizonDays / 30.4);

  return {
    operatingCash,
    savingsReserve,
    combinedBankCash,
    paidInCycle,
    remainingFixedDue,
    preSalaryCcDue,
    remainingPreSalaryDue,
    postSalaryCcCarryover,
    nextMonthFixedBaseline,
    expectedNextSalary,
    daysRemaining,
    horizonDays,
    cashOnlySafe,
    carryoverHoldback,
    carryoverSafe,
    headlineSafe,
    dailySafe,
    twoMonthPool,
    twoMonthObligations,
    freeTwoMonths,
    twoMonthMonthlyPace,
    auditBonusApplied,
    cardHitMap,
  };
}

/**
 * Describe when a credit card swipe made on `swipeDay` in the target month will hit bank cash.
 */
export function describeSwipeRouting(
  card: CashflowCardRoute,
  swipeDay: number,
  hitsPreSalaryNow: boolean,
  monthShort: string,
  nextMonthShort: string,
  twoMonthsShort: string
): { label: string; tone: "this-mo" | "next-mo" | "two-mo" | "danger" } {
  if (!card.cycle_known || card.billing_cycle_end_day == null) {
    return hitsPreSalaryNow
      ? { label: `Assumed ${monthShort} debit → This Salary`, tone: "danger" }
      : { label: `Assumed ${nextMonthShort} debit → Next Salary`, tone: "next-mo" };
  }

  const endDay = card.billing_cycle_end_day;
  const inCurrentClosingWindow = swipeDay <= endDay;

  if (inCurrentClosingWindow) {
    if (hitsPreSalaryNow) {
      const payDay = card.habit_pay_date ? Number(card.habit_pay_date.slice(8, 10)) : card.payment_due_day || endDay;
      return {
        label: `Swipe ${monthShort} ${swipeDay} → ${monthShort} ${payDay} (This Salary)`,
        tone: "this-mo",
      };
    }
    const dueDay = card.formal_due_date ? Number(card.formal_due_date.slice(8, 10)) : card.payment_due_day || 8;
    return {
      label: `Swipe ${monthShort} ${swipeDay} → ${nextMonthShort} ${dueDay} (Next Salary)`,
      tone: "next-mo",
    };
  }

  // Swipe falls after this month's close day -> lands in next month's statement
  const dueAfterClose = card.payment_due_day != null && card.payment_due_day < (card.statement_release_day || endDay);
  if (hitsPreSalaryNow || !dueAfterClose) {
    const payDay = card.habit_pay_date ? Number(card.habit_pay_date.slice(8, 10)) : (card.statement_release_day || endDay) + (card.observed_pay_lag_days ?? 1);
    return {
      label: `Swipe ${monthShort} ${swipeDay} → ${nextMonthShort} ${payDay} (Next Salary)`,
      tone: "next-mo",
    };
  }

  return {
    label: `Swipe ${monthShort} ${swipeDay} → ${twoMonthsShort} ${card.payment_due_day} (2 Salaries Out)`,
    tone: "two-mo",
  };
}
