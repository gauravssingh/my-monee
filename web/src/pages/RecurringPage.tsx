import { useEffect, useRef, useState } from "react";
import { NavLink } from "react-router-dom";
import { api, type Subscription, type Bill } from "../api";
import { formatDate, formatMoney } from "../format";
import PageHeader from "../components/common/PageHeader";
import SegmentedControl from "../components/common/SegmentedControl";
import SurfaceCard from "../components/common/SurfaceCard";
import MetricCard from "../components/common/MetricCard";
import EmptyState from "../components/common/EmptyState";

function formatFrequencyLabel(freq: string): string {
  const key = (freq || "monthly").toLowerCase();
  if (key === "half_yearly" || key === "semi_annual" || key === "biannual") return "Half-Yearly";
  if (key === "quarterly") return "Quarterly";
  if (key === "yearly" || key === "annual") return "Yearly";
  if (key === "weekly") return "Weekly";
  if (key === "monthly") return "Monthly";
  return freq.replace(/_/g, " ");
}

function TableSkeletonRows({ rows, widths }: { rows: number; widths: Array<number | string> }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, rowIdx) => (
        <tr key={`skel-${rowIdx}`} aria-hidden="true">
          {widths.map((w, colIdx) => (
            <td key={colIdx} className={colIdx === 2 ? "num" : undefined}>
              <span
                className="skeleton-box"
                style={{
                  display: "inline-block",
                  width: w,
                  height: colIdx === 0 ? 14 : 12,
                  borderRadius: 6,
                }}
              />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

function LazyDetectedTable({ detected }: { detected: any[] }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (visible) return;
    const el = hostRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "160px 0px" }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [visible]);

  return (
    <div ref={hostRef}>
      <SurfaceCard padding="none" style={{ overflow: "hidden", marginTop: 12 }}>
        <div className="table-scroll-container table-scroll-compact">
          <table style={{ minWidth: "100%" }}>
            <thead>
              <tr>
                <th>Merchant / Name</th>
                <th>Freq</th>
                <th className="num">Expected Amount</th>
              </tr>
            </thead>
            <tbody>
              {!visible ? (
                <TableSkeletonRows rows={Math.min(detected.length, 4)} widths={["60%", 64, 82]} />
              ) : (
                detected.map((d, i) => (
                  <tr key={d.id || i}>
                    <td style={{ fontWeight: 600 }}>{d.name}</td>
                    <td style={{ textTransform: "capitalize", fontSize: "0.82rem", color: "var(--ink-muted)" }}>{formatFrequencyLabel(d.frequency)}</td>
                    <td className="num tx-amount debit">−{formatMoney(d.expected_amount)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </SurfaceCard>
    </div>
  );
}

function sortBills(items: Bill[]): Bill[] {
  return [...items].sort((a, b) => {
    const da = a.due_date || "9999-12-31";
    const db = b.due_date || "9999-12-31";
    if (da !== db) return da.localeCompare(db);
    return a.name.toLowerCase().localeCompare(b.name.toLowerCase());
  });
}

export default function RecurringPage() {
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([]);
  const [bills, setBills] = useState<Bill[]>([]);
  const [detected, setDetected] = useState<any[]>([]);
  const [coreLoading, setCoreLoading] = useState(true);
  const [ccLoading, setCcLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mobileTab, setMobileTab] = useState<"all" | "subscriptions" | "bills" | "detected">("all");
  const billsSectionRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    setCoreLoading(true);
    setCcLoading(true);
    setError(null);

    const loadCreditCardBills = () => {
      api
        .getRecurringCreditCardBills()
        .then((ccData) => {
          if (cancelled) return;
          const ccBills = ccData.credit_card_bills || [];
          setBills((prev) => {
            const base = prev.filter((item) => item.bill_type !== "CREDIT_CARD");
            return sortBills([...base, ...ccBills]);
          });
        })
        .catch(() => {
          // Keep core recurring bills visible even if CC enrichment fails cleanly.
        })
        .finally(() => {
          if (!cancelled) setCcLoading(false);
        });
    };

    // Tier 1: fast local subscriptions & standard variable bills render immediately.
    api
      .getRecurring(undefined, undefined, {
        includeCreditCards: false,
        includeStatementReleases: false,
      })
      .then((data) => {
        if (cancelled) return;
        setSubscriptions(data.subscriptions);
        setBills(data.bills);
        setDetected(data.detected || []);
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setCoreLoading(false);
      });

    // Tier 2: lazy-trigger live CC running tallies when Variable Bills enters viewport or after quick idle fallback.
    let ccTriggered = false;
    const triggerCC = () => {
      if (ccTriggered || cancelled) return;
      ccTriggered = true;
      loadCreditCardBills();
    };

    let observer: IntersectionObserver | null = null;
    const target = billsSectionRef.current;
    if (target && typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            triggerCC();
            observer?.disconnect();
          }
        },
        { rootMargin: "200px 0px" }
      );
      observer.observe(target);
    }
    const fallbackTimer = window.setTimeout(triggerCC, 180);

    return () => {
      cancelled = true;
      observer?.disconnect();
      window.clearTimeout(fallbackTimer);
    };
  }, []);

  if (error) return <div className="error">{error}</div>;

  const totalMonthlySub = subscriptions.reduce((acc, sub) => {
    const freq = (sub.billing_frequency || "").toLowerCase();
    const monthly =
      sub.annual_cost > 0
        ? sub.annual_cost / 12
        : freq === "yearly" || freq === "annual"
          ? sub.amount / 12
          : freq === "half_yearly" || freq === "semi_annual" || freq === "biannual"
            ? sub.amount / 6
            : freq === "quarterly"
              ? sub.amount / 3
              : sub.amount;
    return acc + monthly;
  }, 0);
  const totalBillsExpected = bills.reduce((acc, bill) => acc + bill.expected_amount, 0);

  const showSubs = mobileTab === "all" || mobileTab === "subscriptions";
  const showBills = mobileTab === "all" || mobileTab === "bills";
  const showDetected = mobileTab === "all" || mobileTab === "detected";
  const billsPending = coreLoading || ccLoading;

  return (
    <div className="recurring-page-container" style={{ width: "100%", animation: "rise 0.3s ease both" }}>
      <div className="subpage-pill-strip" role="navigation" aria-label="Cash flow views">
        <NavLink to="/categories" className="subpage-pill-link">
          Categories Deep Dive
        </NavLink>
        <NavLink to="/recurring" className="subpage-pill-link">
          Recurring &amp; Subscriptions
        </NavLink>
        <NavLink to="/merchants" className="subpage-pill-link">
          Merchants
        </NavLink>
      </div>

      <PageHeader
        title="Recurring & Subscriptions"
        subtitle="Automatically detected fixed subscriptions and variable bills based on transaction history."
      />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
          gap: 16,
          marginBottom: 24,
        }}
      >
        <MetricCard
          label="Avg Monthly Subscriptions"
          value={
            coreLoading ? (
              <span className="skeleton-box" style={{ display: "inline-block", width: 124, height: 28, borderRadius: 8 }} aria-label="Loading subscriptions total" />
            ) : (
              formatMoney(totalMonthlySub)
            )
          }
          hint="Fixed, low-variance recurring commitments"
          valueColor="var(--accent-orange)"
        />
        <MetricCard
          label="Expected Variable Bills"
          value={
            billsPending ? (
              <span className="skeleton-box" style={{ display: "inline-block", width: 136, height: 28, borderRadius: 8 }} aria-label="Loading variable bills total" />
            ) : (
              formatMoney(totalBillsExpected)
            )
          }
          hint={billsPending ? "Calculating live credit card running tallies…" : "Based on past utility & card statements"}
          valueColor="var(--accent-teal)"
          variant="hero"
        />
      </div>

      {/* Mobile Tab Filter */}
      <div className="mobile-recurring-tabs" style={{ display: "none", marginBottom: 16 }}>
        <SegmentedControl<"all" | "subscriptions" | "bills" | "detected">
          value={mobileTab}
          onChange={setMobileTab}
          size="sm"
          style={{ width: "100%" }}
          options={[
            { value: "all", label: "All" },
            { value: "subscriptions", label: "Subscriptions", count: coreLoading ? undefined : subscriptions.length },
            { value: "bills", label: "Bills", count: billsPending ? undefined : bills.length },
            ...(detected.length > 0 ? [{ value: "detected" as const, label: "Detected", count: detected.length }] : []),
          ]}
        />
      </div>

      <div className="grid-2" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(400px, 1fr))", gap: 20 }}>
        {showSubs && (
          <SurfaceCard variant="standard" padding="md" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <h2 className="card-title">Fixed Subscriptions</h2>
              <p className="card-subtitle" style={{ marginTop: 4 }}>
                Services with exact recurring amounts.
              </p>
            </div>
            {!coreLoading && subscriptions.length === 0 ? (
              <EmptyState title="No subscriptions detected" description="Recurring subscriptions will appear here as transactions are analyzed." />
            ) : (
              <SurfaceCard padding="none" style={{ overflow: "hidden" }}>
                <div className="table-scroll-container table-scroll-compact">
                  <table style={{ minWidth: "100%" }}>
                    <thead>
                      <tr>
                        <th>Service</th>
                        <th>Freq</th>
                        <th className="num">Amount</th>
                        <th>Next Date</th>
                      </tr>
                    </thead>
                    <tbody>
                      {coreLoading ? (
                        <TableSkeletonRows rows={4} widths={["68%", 56, 68, 76]} />
                      ) : (
                        subscriptions.map(s => (
                          <tr key={s.id}>
                            <td style={{ fontWeight: 600 }}>{s.name}</td>
                            <td style={{ textTransform: "capitalize", fontSize: "0.82rem", color: "var(--ink-muted)" }}>{formatFrequencyLabel(s.billing_frequency)}</td>
                            <td className="num tx-amount debit">−{formatMoney(s.amount)}</td>
                            <td className="tx-date" style={{ fontSize: "0.82rem" }}>{s.next_billing_date ? formatDate(s.next_billing_date) : "—"}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </SurfaceCard>
            )}
          </SurfaceCard>
        )}

        {showBills && (
          <div ref={billsSectionRef}>
            <SurfaceCard variant="standard" padding="md" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div>
                <h2 className="card-title">Variable Bills</h2>
                <p className="card-subtitle" style={{ marginTop: 4 }}>
                  Estimated variable bills &amp; live credit card running tallies.
                </p>
              </div>
              {!billsPending && bills.length === 0 ? (
                <EmptyState title="No variable bills detected" description="Periodic utilities and card statements will appear here." />
              ) : (
                <SurfaceCard padding="none" style={{ overflow: "hidden" }}>
                  <div className="table-scroll-container table-scroll-compact">
                    <table style={{ minWidth: "100%" }}>
                      <thead>
                        <tr>
                          <th>Biller</th>
                          <th>Freq</th>
                          <th className="num">Due / Running Tally</th>
                          <th>Due Date</th>
                        </tr>
                      </thead>
                      <tbody>
                        {bills.map(b => {
                          const isCardBill = b.bill_type === "CREDIT_CARD";
                          return (
                          <tr key={b.id}>
                            <td style={{ fontWeight: 600 }}>
                              <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                                <span>{b.name}</span>
                                {isCardBill && (
                                  <span
                                    className="badge"
                                    style={{
                                      fontSize: "0.68rem",
                                      padding: "1px 6px",
                                      fontWeight: 600,
                                      textTransform: "none",
                                    }}
                                  >
                                    {b.card_last4 ? `Card ••${b.card_last4}` : "Card Bill"}
                                  </span>
                                )}
                              </div>
                              {isCardBill && (
                                <div style={{ fontSize: "0.74rem", fontWeight: 400, color: "var(--ink-muted)", marginTop: 2 }}>
                                  {b.billing_cycle_label ? `Cycle ${b.billing_cycle_label}` : "Monthly cycle"}
                                  {(b.running_balance ?? b.cycle_spend) != null && (b.running_balance ?? b.cycle_spend)! > 0
                                    ? ` · Running tally ${formatMoney((b.running_balance ?? b.cycle_spend)!)}`
                                    : ""}
                                  {b.projected_emi_amount != null && b.projected_emi_amount > 0
                                    ? ` · Includes ${formatMoney(b.projected_emi_amount)} projected EMI${b.projected_emi_count ? ` from ${b.projected_emi_count} plan${b.projected_emi_count === 1 ? "" : "s"}` : ""}`
                                    : ""}
                                  {b.projected_fuel_tx_count != null && b.projected_fuel_tx_count > 0
                                    ? (b.projected_fuel_rebate ?? 0) > 0
                                      ? ` · Est. fuel rebate −${formatMoney(b.projected_fuel_rebate ?? 0)} (net ${(b.projected_fuel_net_adjustment ?? 0) >= 0 ? "+" : "−"}${formatMoney(Math.abs(b.projected_fuel_net_adjustment ?? 0))})`
                                      : ` · Est. fuel surcharge +${formatMoney(b.projected_fuel_surcharge ?? 0)}`
                                    : ""}
                                  {b.billing_status === "due"
                                    ? " · Statement due"
                                    : (b.paid_date || b.last_paid_date)
                                      ? ` · Last paid ${formatDate((b.paid_date || b.last_paid_date)!)}`
                                      : ""}
                                </div>
                              )}
                            </td>
                            <td style={{ textTransform: "capitalize", fontSize: "0.82rem", color: "var(--ink-muted)" }}>{formatFrequencyLabel(b.frequency)}</td>
                            <td className={`num tx-amount ${isCardBill && b.expected_amount === 0 ? "" : "debit"}`}>
                              {isCardBill && b.expected_amount === 0 ? "₹0" : `−${formatMoney(b.expected_amount)}`}
                            </td>
                            <td className="tx-date" style={{ color: b.billing_status === "due" ? "var(--danger)" : b.due_date ? "var(--warn)" : "var(--ink-muted)", fontSize: "0.82rem" }}>
                              {b.due_date ? formatDate(b.due_date) : "—"}
                            </td>
                          </tr>
                          );
                        })}
                        {billsPending && (
                          <TableSkeletonRows rows={coreLoading ? 4 : 3} widths={["72%", 56, 78, 76]} />
                        )}
                      </tbody>
                    </table>
                  </div>
                </SurfaceCard>
              )}
            </SurfaceCard>
          </div>
        )}

        {showDetected && detected.length > 0 && (
          <SurfaceCard variant="standard" padding="md" style={{ gridColumn: "1 / -1", marginTop: 8 }}>
            <div>
              <h2 className="card-title">Detected Recurring Candidates</h2>
              <p className="card-subtitle" style={{ marginTop: 4 }}>
                Transactions identified as candidate recurring commitments.
              </p>
            </div>
            <LazyDetectedTable detected={detected} />
          </SurfaceCard>
        )}
      </div>
    </div>
  );
}
