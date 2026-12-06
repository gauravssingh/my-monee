import { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import { api, type Subscription, type Bill } from "../api";
import { formatDate, formatMoney } from "../format";
import PageHeader from "../components/common/PageHeader";
import SegmentedControl from "../components/common/SegmentedControl";
import SurfaceCard from "../components/common/SurfaceCard";
import MetricCard from "../components/common/MetricCard";
import EmptyState from "../components/common/EmptyState";

export default function RecurringPage() {
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([]);
  const [bills, setBills] = useState<Bill[]>([]);
  const [detected, setDetected] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mobileTab, setMobileTab] = useState<"all" | "subscriptions" | "bills" | "detected">("all");

  useEffect(() => {
    setLoading(true);
    api.getRecurring()
      .then((data) => {
        setSubscriptions(data.subscriptions);
        setBills(data.bills);
        setDetected(data.detected || []);
      })
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="empty">Loading recurring items...</div>;
  if (error) return <div className="error">{error}</div>;

  const totalMonthlySub = subscriptions.reduce((acc, sub) => {
    const monthly = sub.annual_cost > 0 ? sub.annual_cost / 12 : (sub.billing_frequency === "yearly" ? sub.amount / 12 : sub.amount);
    return acc + monthly;
  }, 0);
  const totalBillsExpected = bills.reduce((acc, bill) => acc + bill.expected_amount, 0);

  const showSubs = mobileTab === "all" || mobileTab === "subscriptions";
  const showBills = mobileTab === "all" || mobileTab === "bills";
  const showDetected = mobileTab === "all" || mobileTab === "detected";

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
          value={formatMoney(totalMonthlySub)}
          hint="Fixed, low-variance recurring commitments"
          valueColor="var(--accent-orange)"
        />
        <MetricCard
          label="Expected Variable Bills"
          value={formatMoney(totalBillsExpected)}
          hint="Based on past utility & card statements"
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
            { value: "subscriptions", label: "Subscriptions", count: subscriptions.length },
            { value: "bills", label: "Bills", count: bills.length },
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
            {subscriptions.length === 0 ? (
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
                      {subscriptions.map(s => (
                        <tr key={s.id}>
                          <td style={{ fontWeight: 600 }}>{s.name}</td>
                          <td style={{ textTransform: "capitalize", fontSize: "0.82rem", color: "var(--ink-muted)" }}>{s.billing_frequency}</td>
                          <td className="num tx-amount debit">−{formatMoney(s.amount)}</td>
                          <td className="tx-date" style={{ fontSize: "0.82rem" }}>{s.next_billing_date ? formatDate(s.next_billing_date) : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </SurfaceCard>
            )}
          </SurfaceCard>
        )}

        {showBills && (
          <SurfaceCard variant="standard" padding="md" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div>
              <h2 className="card-title">Variable Bills</h2>
              <p className="card-subtitle" style={{ marginTop: 4 }}>
                Recurring payments with varying monthly amounts.
              </p>
            </div>
            {bills.length === 0 ? (
              <EmptyState title="No variable bills detected" description="Periodic utilities and card statements will appear here." />
            ) : (
              <SurfaceCard padding="none" style={{ overflow: "hidden" }}>
                <div className="table-scroll-container table-scroll-compact">
                  <table style={{ minWidth: "100%" }}>
                    <thead>
                      <tr>
                        <th>Biller</th>
                        <th>Freq</th>
                        <th className="num">Avg Amount</th>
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
                                {b.cycle_spend != null && b.cycle_spend > 0
                                  ? ` · Cycle spend ${formatMoney(b.cycle_spend)}`
                                  : ""}
                                {b.paid_in_period && b.paid_date
                                  ? ` · Paid ${formatDate(b.paid_date)}`
                                  : b.statement_payment_status === "UNPAID"
                                    ? " · Unpaid due"
                                    : ""}
                              </div>
                            )}
                          </td>
                          <td style={{ textTransform: "capitalize", fontSize: "0.82rem", color: "var(--ink-muted)" }}>{b.frequency}</td>
                          <td className="num tx-amount debit">−{formatMoney(b.expected_amount)}</td>
                          <td className="tx-date" style={{ color: b.paid_in_period ? "var(--credit)" : b.due_date ? "var(--warn)" : "var(--ink-muted)", fontSize: "0.82rem" }}>
                            {b.due_date ? formatDate(b.due_date) : "—"}
                          </td>
                        </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </SurfaceCard>
            )}
          </SurfaceCard>
        )}

        {showDetected && detected.length > 0 && (
          <SurfaceCard variant="standard" padding="md" style={{ gridColumn: "1 / -1", marginTop: 8 }}>
            <div>
              <h2 className="card-title">Detected Recurring Candidates</h2>
              <p className="card-subtitle" style={{ marginTop: 4 }}>
                Transactions identified as candidate recurring commitments.
              </p>
            </div>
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
                    {detected.map((d, i) => (
                      <tr key={d.id || i}>
                        <td style={{ fontWeight: 600 }}>{d.name}</td>
                        <td style={{ textTransform: "capitalize", fontSize: "0.82rem", color: "var(--ink-muted)" }}>{d.frequency}</td>
                        <td className="num tx-amount debit">−{formatMoney(d.expected_amount)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </SurfaceCard>
          </SurfaceCard>
        )}
      </div>
    </div>
  );
}
