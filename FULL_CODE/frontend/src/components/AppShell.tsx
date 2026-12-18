import { WorkspaceHelp } from "./WorkspaceHelp";
import { TideScene, ripple } from "./Tide";
import { LiquidInterface } from "./reactbits/LiquidInterface";
import React, { useState } from "react";
import { NavLink, Link, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  CalendarDays,
  ChevronDown,
  Moon,
  Sun,
  Route,
  X,
  ArrowUpRight,
  BarChart3,
  Bot,
  ClipboardList,
  Cpu,
  HeartHandshake,
  Home,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Scale,
  Settings,
  ShieldCheck,
  Smartphone,
  UserCheck,
  UserPlus,
  Users,
} from "lucide-react";
import { apiRequest } from "../api/client";
import type { HealthResponse, WeekSummary } from "../api/types";
import { isPathAllowedForRole, useAuth } from "../context/AuthContext";
import { BrandLogo } from "./VisualWidgets";

export function ThemeToggle() {
  const [light, setLight] = useState(() => document.documentElement.dataset.theme === "light");
  function switchTheme() {
    const next = light ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    setLight(!light);
    try {
      localStorage.setItem("lumera-theme", next);
    } catch {
      // The current document still reflects the selected theme.
    }
  }
  return (
    <button className="theme-toggle" type="button" aria-label="Light mode" aria-pressed={light} onClick={switchTheme}>
      {light ? <Moon size={17} /> : <Sun size={17} />}<span>{light ? "Dark mode" : "Light mode"}</span>
    </button>
  );
}

interface AppShellProps {
  title: string;
  description: string;
  selectedWeek: string;
  onWeekChange: (wk: string) => void;
  actions?: React.ReactNode;
  children: React.ReactNode;
}

export const AppShell: React.FC<AppShellProps> = ({
  title,
  description,
  selectedWeek,
  onWeekChange,
  actions,
  children,
}) => {
  const { user, logout, hasPermission } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  const nav = React.useRef<HTMLElement>(null);
  React.useEffect(() => {
    const link = nav.current?.querySelector<HTMLElement>(".active");
    if (link && nav.current) {
      nav.current.scrollTop = link.offsetTop - (nav.current.clientHeight - link.offsetHeight) / 2;
    }
  }, [location.pathname, collapsed, navOpen]);
  const flowStages = [
    {
      step: "1",
      label: "Intake & Sync",
      to: "/registration",
      activePaths: ["/registration"],
      allowed: hasPermission("onboarding:write") && isPathAllowedForRole(user?.role, "/registration"),
    },
    {
      step: "2",
      label: "AI Risk & Surgical Tier",
      to: "/patients",
      activePaths: ["/patients", "/dashboard"],
      allowed: isPathAllowedForRole(user?.role, "/patients") || isPathAllowedForRole(user?.role, "/dashboard"),
    },
    {
      step: "3",
      label: "Top-50 Call List (P1/P2/P3)",
      to: "/call-list",
      activePaths: ["/call-list"],
      allowed: isPathAllowedForRole(user?.role, "/call-list"),
    },
    {
      step: "4",
      label: "Call Remarks & Recovery",
      to: "/recovery",
      activePaths: ["/recovery", "/care-journey", "/agent-activity", "/config"],
      allowed: isPathAllowedForRole(user?.role, "/recovery") || isPathAllowedForRole(user?.role, "/care-journey"),
    },
  ];

  const healthQ = useQuery({
    queryKey: ["health"],
    queryFn: () => apiRequest<HealthResponse>("/api/v1/health"),
    refetchInterval: 30000,
    enabled: !user?.offlineMode,
  });

  const weeksQ = useQuery({
    queryKey: ["weeks"],
    queryFn: () => apiRequest<{ weeks: WeekSummary[] }>("/api/v1/weeks"),
    enabled: !user?.offlineMode,
  });

  const primaryNav = [
    { to: "/dashboard", label: "Overview", icon: Home, perm: "read" },
    { to: "/registration", label: "Registration & PDF", icon: UserPlus, perm: "onboarding:write" },
    { to: "/patients", label: "Patients & AI Notes", icon: Users, perm: "read" },
    { to: "/call-list", label: "Priority Call List", icon: ClipboardList, perm: "read" },
    { to: "/recovery", label: "Recovery & Worsening", icon: Activity, perm: "read" },
    { to: "/agent-activity", label: "Clinical Proposals", icon: Bot, perm: "read" },
    { to: "/risk-analytics", label: "Risk Analytics", icon: BarChart3, perm: "read" },
    { to: "/fairness", label: "Fairness & Validation", icon: Scale, perm: "read" },
    { to: "/model-info", label: "Model Information", icon: Cpu, perm: "read" },
    { to: "/connected-care", label: "Connected Care", icon: Smartphone, perm: "read" },
  ].filter((item) => hasPermission(item.perm) && isPathAllowedForRole(user?.role, item.to));

  const secondaryNav = [
    { to: "/care-journey", label: "Care Journey & Outcomes", icon: HeartHandshake, perm: "read" },
    { to: "/team-workload", label: "Team Workload", icon: UserCheck, perm: "read" },
    { to: "/config", label: "Settings & Retraining", icon: Settings, perm: "read" },
    { to: "/audit", label: "Audit History", icon: ShieldCheck, perm: "audit:read" },
  ].filter((item) => hasPermission(item.perm) && isPathAllowedForRole(user?.role, item.to));

  const destinations = [...primaryNav, ...secondaryNav];
  const groups = [
    { name: "Patient care", links: primaryNav.filter(item => ["/dashboard", "/registration", "/patients", "/call-list", "/recovery"].includes(item.to)) },
    { name: "Coordination", links: destinations.filter(item => ["/agent-activity", "/care-journey", "/team-workload", "/connected-care"].includes(item.to)) },
    { name: "Insights & oversight", links: destinations.filter(item => ["/risk-analytics", "/fairness", "/model-info", "/config", "/audit"].includes(item.to)) },
  ];

  return (
    <div className="app-shell" data-screen={location.pathname.slice(1)}>
      <LiquidInterface />
      {navOpen && (
        <div
          onClick={() => setNavOpen(false)}
          aria-hidden="true"
          style={{ position: "fixed", inset: 0, background: "rgba(13, 27, 42, 0.45)", zIndex: 45 }}
        />
      )}
      <aside
        className={`sidebar ${collapsed ? "collapsed" : ""} ${navOpen ? "open" : ""}`}
        aria-label="Primary navigation"
      >
        <div className="sidebar-brand">
          <div style={{ display: "flex", alignItems: "center", gap: 11, minWidth: 0 }}>
            <BrandLogo size={30} />
            {!collapsed && (
              <div style={{ overflow: "hidden" }}>
                <div className="sidebar-brand-title">Lumera</div>
                <div className="sidebar-brand-sub">Care Intelligence</div>
              </div>
            )}
          </div>
          <button className="mobile-close btn" type="button" aria-label="Close navigation" onClick={() => setNavOpen(false)}><X size={18} /></button>
          <button
            type="button"
            className="sidebar-collapse-btn"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
          </button>
        </div>

        <nav className="sidebar-nav" ref={nav}>
          {groups.map(group => group.links.length > 0 && (
            <div key={group.name} className="nav-section">
              {!collapsed && <div className="nav-category">{group.name}</div>}
              {group.links.map((item) => {
                const Icon = item.icon;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
                    onClick={() => setNavOpen(false)}
                    title={collapsed ? item.label : undefined}
                    aria-label={item.label}
                  >
                    {({ isActive }) => (
                      <>
                        {isActive && <span className="nav-highlight" />}
                        <Icon size={18} strokeWidth={1.7} aria-hidden="true" />
                        {!collapsed && <span>{item.label}</span>}
                      </>
                    )}
                  </NavLink>
                );
              })}
            </div>
          ))}
        </nav>
        <ThemeToggle />

        <div className="sidebar-footer">
          <Link
            to="/landing"
            title="View Lumera landing overview"
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: collapsed ? "center" : "flex-start",
              gap: 6,
              color: "var(--moss)",
              textDecoration: "none",
              fontWeight: 500,
              marginBottom: 0,
            }}
          >
            <Activity size={14} />
            {!collapsed && <span>Landing Overview</span>}
            {!collapsed && <ArrowUpRight size={13} />}
          </Link>
          {!collapsed && (
            <>
              <div>Synthetic data prototype</div>
              <div className="mono" style={{ marginTop: 2 }}>
                {user?.offlineMode ? "Offline preview" : healthQ.data?.model_version || "loading..."}
              </div>
            </>
          )}
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="btn btn-sm mobile-menu-btn"
              onClick={() => setNavOpen((o) => !o)}
              aria-label="Toggle navigation menu"
            >
              <Menu size={15} />
            </button>
            <CalendarDays className="week-icon" size={17} />
            <label htmlFor="global-week-select" style={{ fontSize: 13, fontWeight: 500, color: "var(--ink-secondary)" }}>
              Discharge week
            </label>
            <select
              id="global-week-select"
              className="select mono"
              value={selectedWeek}
              onChange={(e) => onWeekChange(e.target.value)}
            >
              {(weeksQ.data?.weeks || []).slice().reverse().map((w) => (
                <option key={w.week} value={w.week}>
                  {w.week} ({w.n_unique_entities} pts)
                </option>
              ))}
            </select>
          </div>

          <div className="topbar-right">
            <span className={`badge ${user?.offlineMode || healthQ.isError ? "badge-warn" : "badge-teal"}`} style={{ fontWeight: 500 }}>
              <span
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: 99,
                  background: user?.offlineMode || healthQ.isError ? "var(--warn)" : "var(--sage)",
                }}
              />
              {user?.offlineMode
                ? "Offline Preview (No Backend)"
                : healthQ.isError
                ? "Backend offline"
                : `${healthQ.data?.indexed_encounters != null ? healthQ.data.indexed_encounters.toLocaleString() : "..."} discharges indexed`}
            </span>
            <div className="staff-profile" title={`Signed in as ${user?.display_name || "Staff"} (${user?.role || "unknown"})`}>
              <span aria-hidden="true">{(user?.display_name || user?.username || "S").slice(0,1)}</span>
              <div><strong>{user?.display_name || user?.username}</strong>
                <small>{user?.role?.replaceAll("_", " ")}</small>
              </div>
            </div>
            <button
              type="button"
              className="btn btn-sm"
              aria-label="Sign out"
              title="Sign out"
              onClick={() => {
                logout();
                navigate("/signin");
              }}
            >
              <LogOut size={15} /><span>Sign out</span>
            </button>
          </div>
        </header>

        <div className="tide-header" onPointerDown={ripple}>
        <TideScene />
        <div className="page-header">
          <div style={{ display: "flex", flexDirection: "column", gap: 6, flex: "1 1 420px" }}>
            <div>
              <h1 className="page-title">{title}</h1>
              <p className="page-desc">{description}</p>
            </div>
          </div>
          <details className="flow-menu" key={location.pathname}
            onKeyDown={event => {
              if (event.key === "Escape") {
                event.currentTarget.open = false;
                event.currentTarget.querySelector("summary")?.focus();
              }
            }}
            onBlur={event => {
              if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
            }}>
            <summary className="btn"><Route size={16} />Care workflow<ChevronDown size={14} /></summary>
            <div>
              {flowStages.map(st => {
                const active = st.activePaths.includes(location.pathname);
                const label = <><b>{st.step}</b>{st.label}</>;
                return st.allowed && !active
                  ? <Link key={st.step} to={st.to}>{label}<ArrowUpRight size={14} /></Link>
                  : <span key={st.step} aria-current={active ? "step" : undefined}>{label}</span>;
              })}
            </div>
          </details>
          {actions && <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{actions}</div>}
        </div>

        </div>
        <main className="page-body page-enter">{children}</main>
        <WorkspaceHelp offline={!!user?.offlineMode} destinations={destinations} onNavigate={navigate} />
      </div>
    </div>
  );
};
