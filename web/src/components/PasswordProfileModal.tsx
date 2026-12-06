import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, type Account } from "../api";
import { useToast } from "../hooks/useToast";
import { useBackdropClose, useModalChrome } from "../hooks/useModalChrome";
import { getAccountBrandInfo } from "../utils/accountDisplay";
import AccountBrandLogo from "./common/AccountBrandLogo";

const STRATEGY_OPTIONS = [
  { value: "NAME4_DDMM", label: "First 4 of Name + DOB (DDMM)", example: "e.g. TEST0101 · Axis / HDFC / ICICI" },
  { value: "NAME4_CARD4", label: "First 4 of Name + Card Last 4", example: "e.g. TEST7315 · Axis alt" },
  { value: "NAME4_DDMMYYYY", label: "First 4 of Name + DOB (DDMMYYYY)", example: "e.g. TEST01011990" },
  { value: "CARD4_DOB", label: "Card Last 4 + DOB (DDMM)", example: "e.g. 49510101" },
  { value: "DOB_DDMMYYYY", label: "DOB (DDMMYYYY)", example: "e.g. 01011990 · Scapia / Federal" },
  { value: "DOB_DDMM", label: "DOB (DDMM)", example: "e.g. 0101" },
  { value: "PAN_DOB", label: "PAN First 4 + DOB (DDMM)", example: "e.g. ABCD0101" },
  { value: "CUSTOM", label: "Custom Fixed Password", example: "Use exact custom PDF password" },
];

function extractCleanName4(nameStr: string): string {
  return nameStr.replace(/[^a-zA-Z]/g, "").slice(0, 4).toUpperCase();
}

function extractDobParts(dobStr: string): { dd: string; mm: string; yyyy: string } {
  const s = dobStr.trim();
  let m = s.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/);
  if (m) return { dd: m[3].padStart(2, "0"), mm: m[2].padStart(2, "0"), yyyy: m[1] };

  m = s.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/);
  if (m) return { dd: m[1].padStart(2, "0"), mm: m[2].padStart(2, "0"), yyyy: m[3] };

  m = s.match(/^(\d{2})(\d{2})(\d{4})$/);
  if (m) return { dd: m[1], mm: m[2], yyyy: m[3] };

  m = s.match(/^(\d{2})(\d{2})$/);
  if (m) return { dd: m[1], mm: m[2], yyyy: "" };

  return { dd: "", mm: "", yyyy: "" };
}

function sortAccountsForProfiles(list: Account[]): Account[] {
  return [...list].sort((a, b) => {
    const aClosed = a.status === "closed" ? 1 : 0;
    const bClosed = b.status === "closed" ? 1 : 0;
    if (aClosed !== bClosed) return aClosed - bClosed;

    const aStub = /^\*+\d+|^upi\s+/i.test(a.name.trim()) ? 1 : 0;
    const bStub = /^\*+\d+|^upi\s+/i.test(b.name.trim()) ? 1 : 0;
    if (aStub !== bStub) return aStub - bStub;

    const aTypeRank = a.account_type.toUpperCase() === "CREDIT_CARD" ? 0 : a.account_type.toUpperCase() === "BANK" ? 1 : 2;
    const bTypeRank = b.account_type.toUpperCase() === "CREDIT_CARD" ? 0 : b.account_type.toUpperCase() === "BANK" ? 1 : 2;
    if (aTypeRank !== bTypeRank) return aTypeRank - bTypeRank;

    return a.name.localeCompare(b.name);
  });
}

export function PasswordProfileModal({
  open,
  account,
  accounts = [],
  onClose,
  onSaved,
}: {
  open: boolean;
  account: Account | null;
  accounts?: Account[];
  onClose: () => void;
  onSaved?: () => void;
}) {
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  const { showToast } = useToast();

  const sortedAccounts = useMemo(() => sortAccountsForProfiles(accounts), [accounts]);
  const showSidebar = sortedAccounts.length > 1;

  const [selectedAccountId, setSelectedAccountId] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [configured, setConfigured] = useState(false);
  const [strategy, setStrategy] = useState("NAME4_DDMM");
  const [issuer, setIssuer] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [dob, setDob] = useState("");
  const [cardLast4, setCardLast4] = useState("");
  const [pan, setPan] = useState("");
  const [customPassword, setCustomPassword] = useState("");
  const [showCustomPw, setShowCustomPw] = useState(false);
  const [hasSavedPassword, setHasSavedPassword] = useState(false);

  useModalChrome(open, onClose, closeRef);
  const onBackdropClick = useBackdropClose(open, onClose);

  const activeAccount =
    (sortedAccounts.length > 0 && selectedAccountId
      ? sortedAccounts.find((a) => a.id === selectedAccountId)
      : null) ||
    account ||
    sortedAccounts[0] ||
    null;

  const loadProfileForAccount = useCallback((acc: Account) => {
    setLoading(true);
    const lowerName = acc.name.toLowerCase();
    const isScapia = lowerName.includes("scapia") || lowerName.includes("federal");
    setIssuer(isScapia ? "SCAPIA" : (acc.name.split(" ")[0] || "AXIS").toUpperCase());
    setCardLast4(acc.card_last4 || "");
    setShowCustomPw(false);

    api
      .accountPasswordProfile(acc.id)
      .then((res) => {
        setConfigured(Boolean(res.configured));
        if (res.issuer) setIssuer(res.issuer.toUpperCase());
        if (res.strategy) {
          setStrategy(res.strategy);
        } else {
          setStrategy(isScapia ? "CUSTOM" : "NAME4_DDMM");
        }
        const config = res.configuration || {};
        setName(config.name || "");
        setEmail(config.email || "");
        setDob(config.dob || "");
        setCardLast4(config.card_last4 || acc.card_last4 || "");
        setPan(config.pan || "");
        setCustomPassword("");
        setHasSavedPassword(Boolean(config.has_custom_password));
      })
      .catch((err) => {
        console.warn("Could not load password profile:", err);
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!open) return;
    const target =
      (account && !/^\*+\d+|^upi\s+/i.test(account.name.trim()) ? account : null) ||
      sortedAccounts[0] ||
      account;
    if (target) {
      setSelectedAccountId(target.id);
      loadProfileForAccount(target);
    }
  }, [open, account, sortedAccounts, loadProfileForAccount]);

  const handleAccountSelect = (acc: Account) => {
    if (acc.id === selectedAccountId) return;
    setSelectedAccountId(acc.id);
    loadProfileForAccount(acc);
  };

  if (!open || !activeAccount) return null;

  const brandInfo = getAccountBrandInfo(
    activeAccount.name,
    activeAccount.account_type,
    activeAccount.card_last4,
    activeAccount.account_number_masked
  );

  const name4 = extractCleanName4(name);
  const { dd, mm, yyyy } = extractDobParts(dob);
  const card4 = cardLast4.trim() || activeAccount.card_last4 || "";
  const pan4 = pan.trim().slice(0, 4).toUpperCase();

  const candidateMap: Record<string, { label: string; value: string } | null> = {
    CUSTOM: customPassword.trim()
      ? { label: "Custom", value: customPassword.trim() }
      : hasSavedPassword
        ? { label: "Custom", value: "Saved secret" }
        : null,
    NAME4_DDMM: name4 && dd && mm ? { label: "Name4 + DDMM", value: `${name4}${dd}${mm}` } : null,
    NAME4_CARD4: name4 && card4 ? { label: "Name4 + Card4", value: `${name4}${card4}` } : null,
    NAME4_DDMMYYYY:
      name4 && dd && mm && yyyy ? { label: "Name4 + DDMMYYYY", value: `${name4}${dd}${mm}${yyyy}` } : null,
    CARD4_DOB: card4 && dd && mm ? { label: "Card4 + DDMM", value: `${card4}${dd}${mm}` } : null,
    DOB_DDMMYYYY: dd && mm && yyyy ? { label: "DDMMYYYY", value: `${dd}${mm}${yyyy}` } : null,
    DOB_DDMM: dd && mm ? { label: "DDMM", value: `${dd}${mm}` } : null,
    PAN_DOB: pan4 && dd && mm ? { label: "PAN4 + DDMM", value: `${pan4}${dd}${mm}` } : null,
  };

  const orderedIds = [strategy, ...Object.keys(candidateMap).filter((k) => k !== strategy)];
  const previewCandidates = orderedIds
    .map((id) => ({ id, entry: candidateMap[id] }))
    .filter((item): item is { id: string; entry: { label: string; value: string } } => item.entry !== null);

  const selectedStrategyMeta = STRATEGY_OPTIONS.find((s) => s.value === strategy);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const res = await api.updateAccountPasswordProfile(activeAccount.id, {
        issuer: issuer.trim() || activeAccount.name.split(" ")[0] || "AXIS",
        strategy,
        configuration: {
          name: name.trim(),
          email: email.trim(),
          dob: dob.trim(),
          card_last4: cardLast4.trim() || activeAccount.card_last4 || "",
          pan: pan.trim(),
          custom_password: customPassword.trim(),
        },
      });
      const unlockedCount = (res as { unlocked_statements_count?: number })?.unlocked_statements_count || 0;
      setConfigured(true);
      if (customPassword.trim()) setHasSavedPassword(true);
      if (unlockedCount > 0) {
        showToast(`Saved profile and unlocked ${unlockedCount} pending statement(s)!`, "success");
      } else {
        showToast(`Saved password profile for ${activeAccount.name}`, "success");
      }
      if (onSaved) onSaved();
      if (!showSidebar) onClose();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Failed to save password profile", "error");
    } finally {
      setSaving(false);
    }
  };

  return createPortal(
    <div className="modal-backdrop" role="presentation" onClick={onBackdropClick}>
      <form
        className={`modal-panel pw-modal-panel ${showSidebar ? "" : "single-mode"}`}
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
        onSubmit={handleSubmit}
      >
        <div className="sheet-handle" onClick={onClose} aria-label="Dismiss sheet" />

        <header className="pw-modal-header">
          <div>
            <div className="pw-section-heading">Statement Password Profiles</div>
            <h2 id={titleId} style={{ margin: "3px 0 0", fontSize: "var(--text-lg)", fontWeight: 700, letterSpacing: "-0.01em" }}>
              Automatic PDF Unlock Settings
            </h2>
          </div>
          <button ref={closeRef} type="button" className="btn icon-btn" onClick={onClose} aria-label="Close modal">
            <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M18 6 6 18" />
              <path d="m6 6 12 12" />
            </svg>
          </button>
        </header>

        <div className={`pw-modal-shell ${showSidebar ? "" : "single-mode"}`}>
          {showSidebar && (
            <aside className="pw-modal-sidebar" aria-label="Accounts">
              <div className="pw-sidebar-label">Accounts ({sortedAccounts.length})</div>
              {sortedAccounts.map((acc) => {
                const info = getAccountBrandInfo(acc.name, acc.account_type, acc.card_last4, acc.account_number_masked);
                const isSelected = acc.id === activeAccount.id;
                const mask = acc.card_last4 || (acc.account_number_masked ? acc.account_number_masked.slice(-4) : null);
                return (
                  <button
                    key={acc.id}
                    type="button"
                    className={`pw-sidebar-item ${isSelected ? "active" : ""}`}
                    style={acc.status === "closed" ? { opacity: 0.55 } : undefined}
                    onClick={() => handleAccountSelect(acc)}
                  >
                    <AccountBrandLogo brand={info.brand} size={22} />
                    <span className="pw-sidebar-item-text">
                      <span className="pw-sidebar-item-name">{acc.name}</span>
                      <span className="pw-sidebar-item-sub">
                        {mask ? `•••• ${mask}` : acc.account_type.toLowerCase()}
                        {acc.status === "closed" ? " · closed" : ""}
                      </span>
                    </span>
                  </button>
                );
              })}
            </aside>
          )}

          <div className="pw-modal-main">
            {/* Active Account Banner */}
            <div className="pw-account-banner">
              <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                <AccountBrandLogo brand={brandInfo.brand} size={28} />
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: "0.95rem", color: "var(--ink)" }}>
                    {activeAccount.name}
                  </div>
                  <div style={{ fontSize: "0.75rem", color: "var(--ink-muted)" }}>
                    {activeAccount.card_last4
                      ? `Card ending •••• ${activeAccount.card_last4}`
                      : activeAccount.account_number_masked
                        ? `Account ${activeAccount.account_number_masked}`
                        : activeAccount.account_type}
                  </div>
                </div>
              </div>
              <span
                className="badge"
                style={{
                  fontSize: "var(--text-2xs)",
                  fontWeight: 600,
                  background: configured ? "var(--credit-soft)" : "var(--surface)",
                  color: configured ? "var(--credit)" : "var(--ink-muted)",
                  border: "1px solid var(--border)",
                  flexShrink: 0,
                }}
              >
                {configured ? "✓ Profile Configured" : "Not Configured"}
              </span>
            </div>

            {loading ? (
              <div className="empty" style={{ padding: "36px 0" }}>
                Loading profile for {activeAccount.name}…
              </div>
            ) : (
              <>
                {/* Strategy & Issuer */}
                <div className="pw-card-section">
                  <div className="pw-section-heading">Issuer &amp; Password Pattern</div>
                  <div className="pw-grid-issuer">
                    <div className="field">
                      <label className="label" htmlFor="pw-issuer">Issuer Code</label>
                      <input
                        id="pw-issuer"
                        type="text"
                        className="input"
                        value={issuer}
                        onChange={(e) => setIssuer(e.target.value.toUpperCase())}
                        placeholder="AXIS, HDFC, SCAPIA"
                        required
                      />
                    </div>

                    <div className="field">
                      <label className="label" htmlFor="pw-strategy">Primary Strategy</label>
                      <select
                        id="pw-strategy"
                        className="input"
                        value={strategy}
                        onChange={(e) => setStrategy(e.target.value)}
                      >
                        {STRATEGY_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  {selectedStrategyMeta && (
                    <div className="pw-helper-text">{selectedStrategyMeta.example}</div>
                  )}
                </div>

                {/* Cardholder Credentials */}
                <div className="pw-card-section">
                  <div className="pw-section-heading">Cardholder Credentials</div>

                  <div className="field">
                    <label className="label" htmlFor="pw-name">Full Name (as printed on statement)</label>
                    <input
                      id="pw-name"
                      type="text"
                      className="input"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="e.g. JANE DOE"
                    />
                    <span className="pw-helper-text">
                      First 4 letters extracted automatically: <strong>{name4 || "—"}</strong>
                    </span>
                  </div>

                  <div className="pw-grid-2">
                    <div className="field">
                      <label className="label" htmlFor="pw-dob">Date of Birth (DOB)</label>
                      <input
                        id="pw-dob"
                        type="text"
                        className="input"
                        value={dob}
                        onChange={(e) => setDob(e.target.value)}
                        placeholder="DD.MM.YYYY or YYYY-MM-DD"
                      />
                    </div>

                    <div className="field">
                      <label className="label" htmlFor="pw-card4">Card / Account Last 4</label>
                      <input
                        id="pw-card4"
                        type="text"
                        className="input"
                        maxLength={4}
                        value={cardLast4}
                        onChange={(e) => setCardLast4(e.target.value)}
                        placeholder={activeAccount.card_last4 || "e.g. 7315"}
                      />
                    </div>
                  </div>

                  <div className="pw-grid-2">
                    <div className="field">
                      <label className="label" htmlFor="pw-pan">PAN (optional)</label>
                      <input
                        id="pw-pan"
                        type="text"
                        className="input"
                        maxLength={10}
                        value={pan}
                        onChange={(e) => setPan(e.target.value.toUpperCase())}
                        placeholder="e.g. ABCDE1234F"
                      />
                    </div>

                    <div className="field">
                      <label className="label" htmlFor="pw-email">Registered Email (optional)</label>
                      <input
                        id="pw-email"
                        type="email"
                        className="input"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="name@example.com"
                      />
                    </div>
                  </div>

                  <div className="field">
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                      <label className="label" htmlFor="pw-custom">Custom Static Password (optional)</label>
                      {hasSavedPassword && !customPassword && (
                        <span style={{ fontSize: "0.72rem", fontWeight: 600, color: "var(--credit, #059669)" }}>
                          ✓ Password stored on file
                        </span>
                      )}
                    </div>
                    <div className="pw-password-wrap">
                      <input
                        id="pw-custom"
                        type={showCustomPw ? "text" : "password"}
                        className="input"
                        value={customPassword}
                        onChange={(e) => setCustomPassword(e.target.value)}
                        placeholder={
                          hasSavedPassword
                            ? "Leave blank to keep saved password, or enter a new one"
                            : "Enter exact static PDF password if required"
                        }
                        autoComplete="new-password"
                      />
                      <button
                        type="button"
                        className="pw-password-toggle"
                        onClick={() => setShowCustomPw((v) => !v)}
                      >
                        {showCustomPw ? "Hide" : "Show"}
                      </button>
                    </div>
                  </div>
                </div>

                {/* Live Candidate Preview */}
                {previewCandidates.length > 0 && (
                  <div className="pw-preview-box">
                    <div className="pw-section-heading">Password Unlock Order Preview</div>
                    <div className="pw-preview-pills">
                      {previewCandidates.map(({ id, entry }, idx) => (
                        <span key={id} className={`pw-candidate-chip ${idx === 0 ? "primary" : ""}`}>
                          <span>{idx === 0 ? `Primary (${entry.label}):` : `${entry.label}:`}</span>
                          <code>{entry.value}</code>
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        <footer className="pw-modal-footer">
          <button
            type="button"
            className="btn quiet"
            style={{ border: "1px solid var(--border)", padding: "0 16px", height: 38 }}
            onClick={onClose}
            disabled={saving}
          >
            {showSidebar ? "Close" : "Cancel"}
          </button>
          <button type="submit" className="btn primary" style={{ padding: "0 18px", height: 38 }} disabled={saving || loading}>
            {saving ? "Saving & Unlocking..." : "Save Profile & Unlock Statements"}
          </button>
        </footer>
      </form>
    </div>,
    document.body
  );
}
