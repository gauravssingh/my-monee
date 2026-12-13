import { Component, lazy, Suspense, useEffect, useRef, useState, type ErrorInfo, type ReactNode } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import LockScreen from "./components/LockScreen";
import CommandPaletteModal from "./components/CommandPaletteModal";
import { api } from "./api";
import { useTheme } from "./hooks/useTheme";
import { useToast } from "./hooks/useToast";

const OverviewPage = lazy(() => import("./pages/OverviewPage"));
const TransactionsPage = lazy(() => import("./pages/TransactionsPage"));
const CategoryAnalyticsPage = lazy(() => import("./pages/CategoryAnalyticsPage"));
const RecurringPage = lazy(() => import("./pages/RecurringPage"));
const MerchantsPage = lazy(() => import("./pages/MerchantsPage"));
const DataIssuesPage = lazy(() => import("./pages/DataIssuesPage"));
const AccountsPage = lazy(() => import("./pages/AccountsPage"));
const CreditCardStatementsPage = lazy(() => import("./pages/CreditCardStatementsPage"));
const SettingsPage = lazy(() => import("./pages/SettingsPage"));
const OnboardingPage = lazy(() => import("./pages/OnboardingPage"));

class ErrorBoundary extends Component<{ children: ReactNode }, { hasError: boolean; error: Error | null }> {
  constructor(props: { children: ReactNode }) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error("Uncaught render error:", error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: "40px 24px", maxWidth: "600px", margin: "0 auto", textAlign: "center" }}>
          <h2 style={{ color: "var(--danger)" }}>Something went wrong loading this view.</h2>
          <p style={{ color: "var(--ink-muted)", marginTop: "8px", fontSize: "0.9rem" }}>
            {this.state.error?.message || "An unexpected rendering error occurred."}
          </p>
          <button
            className="btn primary"
            style={{ marginTop: "16px" }}
            onClick={() => window.location.reload()}
          >
            Reload Page
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

interface SyncNavButtonProps {
  syncing: boolean;
  onSync: () => void;
  className?: string;
}

function SyncNavButton({ syncing, onSync, className = "" }: SyncNavButtonProps) {
  return (
    <button
      type="button"
      className={`topbar-sync-btn ${className}`.trim()}
      title="Incremental Sync"
      aria-label="Incremental Sync"
      disabled={syncing}
      onClick={onSync}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        width="18"
        height="18"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className={syncing ? "spin" : ""}
        style={{ transformOrigin: "center" }}
      >
        <polyline points="23 4 23 10 17 10" />
        <polyline points="1 20 1 14 7 14" />
        <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
      </svg>
    </button>
  );
}

export default function App() {
  const { showToast } = useToast();
  const { theme, setTheme } = useTheme();
  const location = useLocation();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [authLoading, setAuthLoading] = useState(true);
  const [authConfigured, setAuthConfigured] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [oidcEnabled, setOidcEnabled] = useState(false);
  const [oidcOnly, setOidcOnly] = useState(false);
  const [oidcProviderName, setOidcProviderName] = useState<string | null>(null);
  const [oidcLoginUrl, setOidcLoginUrl] = useState<string | null>(null);
  const [authError, setAuthError] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    const params = new URLSearchParams(window.location.search);
    const err = params.get("auth_error");
    if (err) {
      params.delete("auth_error");
      const qs = params.toString();
      const nextUrl = window.location.pathname + (qs ? `?${qs}` : "") + window.location.hash;
      window.history.replaceState({}, "", nextUrl);
    }
    return err;
  });
  const [syncing, setSyncing] = useState(false);
  const [cmdkOpen, setCmdkOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [needsReviewCount, setNeedsReviewCount] = useState(0);
  const profileRef = useRef<HTMLDivElement>(null);

  const resolvedIsDark =
    theme === "dark" ||
    (theme === "system" && typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches);

  const toggleTheme = () => {
    setTheme(resolvedIsDark ? "light" : "dark");
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdkOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (profileRef.current && !profileRef.current.contains(e.target as Node)) {
        setProfileOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  useEffect(() => {
    setProfileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!authenticated) return;
    const loadReviewCount = () => {
      api
        .overview()
        .then((o) => setNeedsReviewCount(o.review?.needs_review_count ?? 0))
        .catch(() => {});
    };
    loadReviewCount();
    window.addEventListener("mymonee:sync-completed", loadReviewCount);
    return () => window.removeEventListener("mymonee:sync-completed", loadReviewCount);
  }, [authenticated]);

  const handleIncrementalSync = async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      const result = await api.gmailSync({ fullYear: false, maxMessages: 2000 });
      if (result.status === "error") {
        showToast(result.error_summary || "Sync encountered errors", "error");
      } else if (result.emails_discovered === 0 && result.transactions_extracted === 0) {
        showToast("Sync complete: No new transaction emails found", "success");
      } else {
        const extractedMsg = `${result.transactions_extracted} new transaction${result.transactions_extracted === 1 ? "" : "s"}`;
        showToast(
          `Sync complete: ${extractedMsg} (${result.emails_discovered} scanned, ${result.transactions_duplicated} duplicates)`,
          "success"
        );
      }
      window.dispatchEvent(new CustomEvent("mymonee:sync-completed", { detail: result }));
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Sync failed", "error");
    } finally {
      setSyncing(false);
    }
  };

  useEffect(() => {
    api.authStatus()
      .then((res) => {
        setAuthConfigured(res.configured);
        setAuthenticated(res.authenticated);
        setOidcEnabled(Boolean(res.oidc_enabled));
        setOidcOnly(Boolean(res.oidc_only));
        setOidcProviderName(res.provider_name ?? null);
        setOidcLoginUrl(res.oidc_login_url ?? null);
      })
      .catch((err) => {
        console.error("Failed to check auth status:", err);
        // Default to authenticated if auth api unavailable
        setAuthenticated(true);
      })
      .finally(() => {
        setAuthLoading(false);
      });
  }, []);

  const handleLogout = async () => {
    let logoutUrl: string | null | undefined = null;
    try {
      const res = await api.authLogout();
      logoutUrl = res.logout_url;
    } catch {
      // ignore
    }
    localStorage.removeItem("mymonee_auth_token");
    setAuthError(null);
    setAuthenticated(false);
    if (logoutUrl) {
      window.location.assign(logoutUrl);
    }
  };

  if (authLoading) {
    return (
      <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", background: "var(--bg)" }}>
        <div style={{ color: "var(--ink-muted)", fontSize: "0.9rem" }}>Loading MyMonee…</div>
      </div>
    );
  }

  if (!authenticated) {
    return (
      <LockScreen
        configured={authConfigured}
        oidcEnabled={oidcEnabled}
        oidcOnly={oidcOnly}
        providerName={oidcProviderName}
        oidcLoginUrl={oidcLoginUrl}
        initialError={authError}
        onAuthenticated={() => {
          setAuthConfigured(true);
          setAuthenticated(true);
        }}
      />
    );
  }

  const path = location.pathname;
  const isHomeActive = path === "/";
  const isTransactionsActive = path === "/transactions" || path === "/review" || path === "/data-issues";
  const isCashFlowActive =
    path === "/categories" ||
    path.startsWith("/analytics") ||
    path === "/recurring" ||
    path === "/merchants";
  const isBanksActive = path === "/accounts" || path === "/statements";

  return (
    <div className="app-layout">
      {/* Desktop Top Navigation Bar (Fold-style Pill Shell) */}
      <header className="desktop-topbar" aria-label="Main Navigation">
        <div className="desktop-topbar-inner">
          <div className="desktop-topbar-left">
            <NavLink to="/" className="desktop-brand-btn" title="MyMonee Home">
              <img src="/logo.png" alt="MyMonee Logo" />
            </NavLink>

            {/* Light / Dark Theme Pill Switch */}
            <button
              type="button"
              className="theme-switch-pill"
              onClick={toggleTheme}
              title={resolvedIsDark ? "Switch to Light Mode" : "Switch to Dark Mode"}
              aria-label="Toggle light or dark mode"
            >
              <span className={`theme-switch-knob ${resolvedIsDark ? "active" : ""}`}>
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
                </svg>
              </span>
              <span className={`theme-switch-knob ${!resolvedIsDark ? "active" : ""}`}>
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="4" />
                  <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
                </svg>
              </span>
            </button>

            {/* Cmd + K Search Trigger */}
            <button
              type="button"
              className="topbar-search-trigger"
              onClick={() => setCmdkOpen(true)}
              aria-label="Search anything (Command+K)"
            >
              <span className="topbar-search-left">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <circle cx="11" cy="11" r="8" />
                  <path d="m21 21-4.3-4.3" />
                </svg>
                <span>Search anything</span>
              </span>
              <span className="topbar-kbd-group">
                <span className="topbar-kbd">cmd</span>
                <span className="topbar-kbd">k</span>
              </span>
            </button>
          </div>

          <div className="desktop-topbar-right">
            <nav className="desktop-pill-nav" aria-label="Primary Sections">
              <NavLink to="/" end className={`desktop-pill-link ${isHomeActive ? "active" : ""}`}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8" />
                  <path d="M3 10a2 2 0 0 1 .709-1.528l7-5.999a2 2 0 0 1 2.582 0l7 5.999A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
                </svg>
                <span>Home</span>
              </NavLink>
              <NavLink to="/transactions" className={`desktop-pill-link ${isTransactionsActive ? "active" : ""}`}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z" />
                  <path d="M8 8h8M8 12h8M8 16h5" />
                </svg>
                <span>Transactions</span>
                {needsReviewCount > 0 && <span className="desktop-pill-badge">{needsReviewCount}</span>}
              </NavLink>
              <NavLink to="/categories" className={`desktop-pill-link ${isCashFlowActive ? "active" : ""}`}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M3 3v18h18" />
                  <path d="m19 9-5 5-4-4-3 3" />
                </svg>
                <span>Cash Flow</span>
              </NavLink>
              <NavLink to="/accounts" className={`desktop-pill-link ${isBanksActive ? "active" : ""}`}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <line x1="3" x2="21" y1="22" y2="22" />
                  <line x1="6" x2="6" y1="18" y2="11" />
                  <line x1="10" x2="10" y1="18" y2="11" />
                  <line x1="14" x2="14" y1="18" y2="11" />
                  <line x1="18" x2="18" y1="18" y2="11" />
                  <polygon points="12 2 20 7 4 7" />
                </svg>
                <span>Banks</span>
              </NavLink>
            </nav>

            <button
              type="button"
              className="topbar-icon-square"
              disabled={syncing}
              onClick={() => void handleIncrementalSync()}
              title={syncing ? "Syncing Gmail…" : "Sync Gmail"}
              aria-label="Sync Gmail"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className={syncing ? "spin" : ""}
                aria-hidden="true"
              >
                <polyline points="23 4 23 10 17 10" />
                <polyline points="1 20 1 14 7 14" />
                <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
              </svg>
            </button>

            <div className="topbar-popover-wrap" ref={profileRef}>
              <button
                type="button"
                className="topbar-icon-square"
                style={{ borderRadius: "50%" }}
                onClick={() => setProfileOpen((v) => !v)}
                title="Settings & Profile"
                aria-label="Open settings and profile menu"
                aria-expanded={profileOpen}
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <circle cx="12" cy="8" r="4" />
                  <path d="M20 21a8 8 0 0 0-16 0" />
                </svg>
              </button>

              {profileOpen && (
                <div className="topbar-popover-menu right" role="menu">
                  <div className="topbar-popover-section">MyMonee Local</div>
                  <NavLink to="/settings" className="topbar-popover-item">
                    <span>Settings &amp; Gmail</span>
                  </NavLink>
                  <button
                    type="button"
                    className="topbar-popover-item"
                    disabled={syncing}
                    onClick={() => {
                      setProfileOpen(false);
                      void handleIncrementalSync();
                    }}
                  >
                    <span>{syncing ? "Syncing Gmail…" : "Sync Gmail Now"}</span>
                  </button>
                  <button
                    type="button"
                    className="topbar-popover-item"
                    onClick={toggleTheme}
                  >
                    <span>Appearance: {resolvedIsDark ? "Dark" : "Light"}</span>
                  </button>
                  {authConfigured && (
                    <>
                      <div className="topbar-popover-divider" />
                      <button
                        type="button"
                        className="topbar-popover-item danger"
                        onClick={() => {
                          setProfileOpen(false);
                          void handleLogout();
                        }}
                      >
                        <span>{oidcEnabled ? "Sign Out" : "Lock Session"}</span>
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>

            {authConfigured && (
              <button
                type="button"
                className="topbar-icon-square"
                onClick={() => void handleLogout()}
                title={oidcEnabled ? "Sign Out" : "Lock Session"}
                aria-label={oidcEnabled ? "Sign Out" : "Lock Session"}
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                  <polyline points="16 17 21 12 16 7" />
                  <line x1="21" x2="9" y1="12" y2="12" />
                </svg>
              </button>
            )}
          </div>
        </div>
      </header>

      <CommandPaletteModal
        open={cmdkOpen}
        onClose={() => setCmdkOpen(false)}
        onSync={() => void handleIncrementalSync()}
        onToggleTheme={toggleTheme}
      />

      {/* Main Viewport */}
      <div className="app-main-viewport">
        {/* Mobile Topbar (< 1024px) */}
        <header className="mobile-topbar">
          <NavLink to="/" className="mobile-brand">
            <img
              src="/logo.png"
              alt="MyMonee"
              style={{
                width: 30,
                height: 30,
                borderRadius: 6,
                objectFit: "contain",
                flexShrink: 0,
              }}
            />
            <span className="mobile-brand-title">MyMonee</span>
          </NavLink>

          <div className="mobile-topbar-controls">
            <SyncNavButton
              syncing={syncing}
              onSync={() => void handleIncrementalSync()}
              className="btn icon-btn"
            />
            <NavLink
              to="/settings"
              title="Settings"
              aria-label="Settings"
              className="btn icon-btn"
              style={{ width: 36, height: 36, display: "inline-flex", alignItems: "center", justifyContent: "center" }}
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" /><circle cx="12" cy="12" r="3" /></svg>
            </NavLink>
            {authConfigured && (
              <button
                type="button"
                className="btn icon-btn"
                onClick={() => void handleLogout()}
                title={oidcEnabled ? "Sign Out" : "Lock Session"}
                aria-label={oidcEnabled ? "Sign Out" : "Lock Session"}
                style={{ width: 36, height: 36, display: "inline-flex", alignItems: "center", justifyContent: "center" }}
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                  <polyline points="16 17 21 12 16 7" />
                  <line x1="21" x2="9" y1="12" y2="12" />
                </svg>
              </button>
            )}
            <button
              type="button"
              className="mobile-nav-toggle btn icon-btn"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open mobile menu"
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><line x1="4" x2="20" y1="12" y2="12" /><line x1="4" x2="20" y1="6" y2="6" /><line x1="4" x2="20" y1="18" y2="18" /></svg>
            </button>
          </div>
        </header>

        {/* Mobile Drawer */}
        {mobileMenuOpen && (
          <>
            <div className="mobile-drawer-backdrop" onClick={() => setMobileMenuOpen(false)} />
            <div className="mobile-drawer" role="dialog" aria-modal="true" aria-label="Mobile navigation">
              <div className="mobile-drawer-header">
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <img src="/logo.png" alt="MyMonee" style={{ width: 28, height: 28, borderRadius: 6 }} />
                  <strong style={{ fontSize: "1.1rem", fontFamily: "var(--font-display)", fontWeight: 700 }}>MyMonee</strong>
                </div>
                <button
                  type="button"
                  className="btn icon-btn"
                  onClick={() => setMobileMenuOpen(false)}
                  aria-label="Close menu"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 6 6 18" /><path d="m6 6 12 12" /></svg>
                </button>
              </div>
              <nav className="mobile-drawer-nav">
                <NavLink to="/" end onClick={() => setMobileMenuOpen(false)}>
                  Home
                </NavLink>
                <div className="mobile-drawer-section-title">Transactions</div>
                <NavLink to="/transactions" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Classified
                </NavLink>
                <NavLink to="/review" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Needs Review
                </NavLink>
                <NavLink to="/data-issues" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Data Issues
                </NavLink>
                <div className="mobile-drawer-section-title">Cash Flow</div>
                <NavLink to="/categories" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Categories Deep Dive
                </NavLink>
                <NavLink to="/recurring" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Recurring &amp; Subscriptions
                </NavLink>
                <NavLink to="/merchants" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Merchants
                </NavLink>
                <div className="mobile-drawer-section-title">Banks</div>
                <NavLink to="/accounts" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Accounts
                </NavLink>
                <NavLink to="/statements" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Statements Vault
                </NavLink>
                <div className="mobile-drawer-section-title">System</div>
                <NavLink to="/settings" className="mobile-drawer-sublink" onClick={() => setMobileMenuOpen(false)}>
                  Settings &amp; Gmail
                </NavLink>
              </nav>
              <div className="mobile-drawer-footer">
                <button
                  type="button"
                  onClick={() => {
                    setMobileMenuOpen(false);
                    void handleLogout();
                  }}
                  className="mobile-drawer-lock-btn"
                  title={oidcEnabled ? "Sign Out" : "Lock Session"}
                >
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    width="18"
                    height="18"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                    <polyline points="16 17 21 12 16 7" />
                    <line x1="21" x2="9" y1="12" y2="12" />
                  </svg>
                  <span>{oidcEnabled ? "Sign Out" : "Lock Session"}</span>
                </button>
              </div>
            </div>
          </>
        )}

        <main className="app-main-content">
          <ErrorBoundary>
            <Suspense fallback={<div style={{ padding: "48px 24px", textAlign: "center", color: "var(--ink-muted)", fontSize: "0.9rem" }}>Loading view…</div>}>
              <Routes>
                <Route path="/" element={<OverviewPage />} />
                <Route path="/categories" element={<CategoryAnalyticsPage />} />
                <Route path="/analytics/category/:categoryId?" element={<CategoryAnalyticsPage />} />
                <Route path="/analytics" element={<Navigate to="/categories" replace />} />
                <Route path="/transactions" element={<TransactionsPage />} />
                <Route path="/recurring" element={<RecurringPage />} />
                <Route path="/merchants" element={<MerchantsPage />} />
                <Route path="/review" element={<TransactionsPage needsReview />} />
                <Route path="/data-issues" element={<DataIssuesPage />} />
                <Route path="/issues" element={<Navigate to="/data-issues" replace />} />
                <Route path="/onboarding" element={<OnboardingPage />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="/accounts" element={<AccountsPage />} />
                <Route path="/statements" element={<CreditCardStatementsPage />} />
                <Route path="/system" element={<Navigate to="/settings" replace />} />
              </Routes>
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>
    </div>
  );
}
