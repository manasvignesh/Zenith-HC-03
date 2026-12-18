import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  ClipboardPlus,
  KeyRound,
  Pill,
  Settings2,
  ShieldCheck,
  Stethoscope,
  UserCheck,
  UsersRound,
} from "lucide-react";
import { ApiError } from "../api/client";
import { roleHomePath, useAuth } from "../context/AuthContext";
import { BrandLogo } from "../components/VisualWidgets";

const STAFF_ROLES = [
  {
    username: "registrar1",
    icon: ClipboardPlus,
    title: "Patient Registration Officer",
    person: "Meera",
    subtitle: "PDF & CSV intake, multi-patient split & enrollment codes",
    badge: "Intake",
  },
  {
    username: "coordinator",
    icon: UsersRound,
    title: "Care Coordinator",
    person: "Maya",
    subtitle: "Overview, P1/P2/P3 call lists, workload & analytics",
    badge: "Operations",
  },
  {
    username: "nurse1",
    icon: Stethoscope,
    title: "Ward Nurse / Outreach",
    person: "Nurse Priya",
    subtitle: "Call queue, worsening symptoms & 30-day outcomes",
    badge: "Outreach",
  },
  {
    username: "pharmacist1",
    icon: Pill,
    title: "Hospital Pharmacist",
    person: "Dr. Arjun",
    subtitle: "Medication reconciliation, care journey & profiles",
    badge: "Pharmacy",
  },
  {
    username: "reviewer",
    icon: UserCheck,
    title: "Clinical Reviewer",
    person: "Dr. Rao",
    subtitle: "Worklist & proposal approvals, fairness & audit log",
    badge: "Approvals",
  },
  {
    username: "admin",
    icon: Settings2,
    title: "Hospital Administrator",
    person: "System Admin",
    subtitle: "Capacity config, +1 shadow retraining & governance",
    badge: "Admin",
  },
];

export const SignInPage: React.FC = () => {
  const { login, enterOfflineRole } = useAuth();
  const navigate = useNavigate();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [backendDown, setBackendDown] = useState(false);
  const passwordInputRef = React.useRef<HTMLInputElement | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBackendDown(false);
    setLoading(true);
    try {
      const authed = await login(username.trim(), password);
      navigate(roleHomePath(authed.role));
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : "Sign-in failed. Check credentials or backend status.";
      setError(msg);
      if (err instanceof ApiError && (err.status === 0 || err.status >= 500)) {
        setBackendDown(true);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSelectRole = (roleUsername: string) => {
    setError(null);
    setBackendDown(false);
    setUsername(roleUsername);
    setPassword("");
    window.setTimeout(() => passwordInputRef.current?.focus(), 0);
  };

  return (
    <div
      className="staff-login"
      style={{
        minHeight: "100vh",
        padding: "28px 24px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        color: "#0f1d17",
      }}
    >
      <div style={{ maxWidth: 980, width: "100%", margin: "0 auto" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 22 }}>
          <button
            type="button"
            className="btn btn-sm"
            style={{ background: "#ffffff", borderColor: "#d6dcd7", color: "#0f1d17" }}
            onClick={() => navigate("/landing")}
          >
            <ArrowLeft size={14} /> Back to Overview
          </button>
          <div style={{ display: "flex", alignItems: "center", gap: 9 }}>
            <BrandLogo size={24} />
            <span style={{ fontWeight: 700, fontSize: 16, fontFamily: "var(--font-display)", letterSpacing: "-0.02em" }}>
              Lumera
            </span>
          </div>
        </div>

        <div className="grid-2" style={{ gap: 22, alignItems: "start" }}>
          {/* Left: Clean Credentials Card (no empty dead void) */}
          <div className="glass-panel credentials" style={{ padding: 28, display: "flex", flexDirection: "column", gap: 20 }}>
            <div>
              <div className="mono" style={{ fontSize: 10.5, fontWeight: 600, color: "#0f5247", letterSpacing: "0.1em", marginBottom: 8 }}>
                CHANDRAPURI DISTRICT HOSPITAL
              </div>
              <h1 className="font-display" style={{ margin: "0 0 8px", fontSize: 30, fontWeight: 700, lineHeight: 1.08, letterSpacing: "-0.03em" }}>
                Sign in to your clinical workspace.
              </h1>
              <p style={{ margin: 0, fontSize: 13.5, color: "#4b5952", lineHeight: 1.55 }}>
                Select your role on the right to autofill your username, then enter your assigned password.
              </p>
            </div>

            <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <span style={{ fontSize: 12.5, fontWeight: 600, color: "#1f2e27" }}>Staff Username</span>
                <input
                  className="input"
                  id="login-user"
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="e.g. coordinator"
                  required
                  autoComplete="username"
                />
              </label>

              <label style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <span style={{ fontSize: 12.5, fontWeight: 600, color: "#1f2e27" }}>Password</span>
                <input
                  ref={passwordInputRef}
                  className="input"
                  id="login-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={username ? `Enter assigned password for ${username}` : "Enter staff password"}
                  required
                  autoComplete="current-password"
                />
              </label>

              <button type="submit" className="btn btn-primary" disabled={loading} style={{ marginTop: 4, justifyContent: "center" }}>
                <KeyRound size={15} />
                <span>{loading ? "Authenticating..." : "Sign In"}</span>
              </button>
            </form>

            {error && (
              <div className="banner banner-danger" role="alert">
                <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                <div style={{ flex: 1 }}>
                  <div>{error}</div>
                  {backendDown && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      style={{ marginTop: 8 }}
                      onClick={() => {
                        enterOfflineRole("coordinator");
                        navigate("/dashboard");
                      }}
                    >
                      Open Read-Only Offline Preview <ArrowRight size={13} />
                    </button>
                  )}
                </div>
              </div>
            )}

            <div
              style={{
                padding: "10px 12px",
                borderRadius: 10,
                background: "#f2f6f4",
                border: "1px solid #d9e5e0",
                fontSize: 11.5,
                color: "#3f4e47",
                display: "flex",
                gap: 8,
                alignItems: "center",
              }}
            >
              <ShieldCheck size={15} style={{ color: "#0f5247", flexShrink: 0 }} />
              <span>Role-based access controls which patient records and approvals you see.</span>
            </div>
          </div>

          {/* Right: Sleek Hairline-Divided Role Directory (zero card-in-card clutter) */}
          <div className="glass-panel role-directory" style={{ overflow: "hidden" }}>
            <div style={{ padding: "20px 22px 14px", borderBottom: "1px solid #e6eae6" }}>
              <div className="mono" style={{ fontSize: 10, fontWeight: 600, color: "#64736b", letterSpacing: "0.1em", marginBottom: 4 }}>
                STAFF DIRECTORY
              </div>
              <h2 style={{ margin: 0, fontSize: 17, fontWeight: 650, fontFamily: "var(--font-display)" }}>
                Select a Role Workspace
              </h2>
            </div>

            <div style={{ display: "flex", flexDirection: "column" }}>
              {STAFF_ROLES.map((r, idx) => {
                const active = username === r.username;
                return (
                  <button
                    key={r.username}
                    type="button"
                    disabled={loading}
                    onClick={() => handleSelectRole(r.username)}
                    aria-pressed={active}
                    style={{
                      width: "100%",
                      padding: "13px 20px",
                      textAlign: "left",
                      cursor: "pointer",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 12,
                      background: active ? "#edf5f2" : "#ffffff",
                      border: "none",
                      borderLeft: active ? "3px solid #0f5247" : "3px solid transparent",
                      borderBottom: idx < STAFF_ROLES.length - 1 ? "1px solid #eef1ee" : "none",
                      transition: "background 0.14s ease",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 12, minWidth: 0 }}>
                      <span
                        style={{
                          width: 34,
                          height: 34,
                          borderRadius: 9,
                          background: active ? "#0f5247" : "#f2f4f2",
                          color: active ? "#ffffff" : "#0f5247",
                          display: "grid",
                          placeItems: "center",
                          flexShrink: 0,
                        }}
                      >
                        <r.icon size={16} aria-hidden="true" />
                      </span>
                      <div style={{ minWidth: 0 }}>
                        <div style={{ fontSize: 13.5, fontWeight: 600, color: "#0f1d17" }}>
                          {r.title} <span style={{ fontWeight: 400, color: "#64736b" }}>· {r.person}</span>
                        </div>
                        <div style={{ fontSize: 11.5, color: "#5d6c64", marginTop: 2 }}>{r.subtitle}</div>
                      </div>
                    </div>
                    <span
                      className="mono"
                      style={{
                        fontSize: 10.5,
                        fontWeight: 600,
                        color: active ? "#0f5247" : "#64736b",
                        background: active ? "#ffffff" : "#f4f6f4",
                        border: `1px solid ${active ? "#bdd6cd" : "#e1e5e1"}`,
                        padding: "4px 8px",
                        borderRadius: 6,
                        flexShrink: 0,
                        whiteSpace: "nowrap",
                      }}
                    >
                      {r.badge}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
