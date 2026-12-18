import { PatientPreview } from "../components/PatientPreview";
import { RiskPrecisionRing } from "../components/VisualWidgets";
import { PhoneCall as SectionIcon, PhoneOutgoing, ShieldCheck } from "lucide-react";
import React, { useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileDown, CheckCircle2, RefreshCw, AlertTriangle, Search, Info, MessageSquarePlus, X } from "lucide-react";
import { apiRequest, ApiError, downloadBlob } from "../api/client";
import type { WorklistResponse } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { PatientIntelligenceDrawer } from "../components/PatientIntelligenceDrawer";
import { AnatomyFocusViewer } from "../components/AnatomyFocusViewer";
import { PatientsPage } from "./PatientsPage";

function riskBadge(prob: number): { label: string; cls: string } {
  if (prob >= 0.20) return { label: "High", cls: "badge-danger" };
  if (prob >= 0.10) return { label: "Elevated", cls: "badge-warn" };
  return { label: "Lower", cls: "badge-ok" };
}

export const CallListPage: React.FC<{ selectedWeek: string; initialTab?: "selected" | "waitlist" | "registry" }> = ({
  selectedWeek,
  initialTab = "selected",
}) => {
  const { user, hasPermission } = useAuth();
  const { pushToast } = useToast();
  const qc = useQueryClient();

  const [mode, setMode] = useState<"operational" | "official">("operational");
  const [capacity, setCapacity] = useState(50);
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<"selected" | "waitlist" | "registry">(initialTab);
  const [quickFilter, setQuickFilter] = useState<"all" | "p1" | "safety" | "nurse" | "pharmacist">("all");
  const [selectedEncounter, setSelectedEncounter] = useState<string | null>(null);
  const [callReviewRow, setCallReviewRow] = useState<any | null>(null);
  const [callStatus, setCallStatus] = useState<string>("follow_up_arranged");
  const [spokenSummary, setSpokenSummary] = useState<string>("");
  const [symptomState, setSymptomState] = useState<string>("stable");
  const [outcome30d, setOutcome30d] = useState<"pending" | "0" | "1">("pending");
  const [showAdvancedControls, setShowAdvancedControls] = useState(false);

  const listQ = useQuery({
    queryKey: ["worklists", selectedWeek],
    queryFn: () => apiRequest<{ items: any[] }>(`/api/v1/worklists?week=${encodeURIComponent(selectedWeek)}`),
    enabled: Boolean(selectedWeek),
  });

  const ivQ = useQuery({
    queryKey: ["interventions", selectedWeek],
    queryFn: () => apiRequest<{ items: any[] }>(`/api/v1/interventions?week=${encodeURIComponent(selectedWeek)}&page_size=200`),
    enabled: Boolean(selectedWeek),
  });

  const reviewDetailQ = useQuery({
    queryKey: ["patient-detail", callReviewRow?.primary_encounter_id],
    queryFn: () => apiRequest<any>(`/api/v1/patients/${encodeURIComponent(callReviewRow!.primary_encounter_id)}`),
    enabled: Boolean(callReviewRow?.primary_encounter_id),
  });

  const reviewExpQ = useQuery({
    queryKey: ["patient-exp", callReviewRow?.primary_encounter_id],
    queryFn: () => apiRequest<any>(`/api/v1/patients/${encodeURIComponent(callReviewRow!.primary_encounter_id)}/explanation`),
    enabled: Boolean(callReviewRow?.primary_encounter_id),
  });

  const interventionByEnc = useMemo(() => {
    const map: Record<string, any> = {};
    for (const iv of ivQ.data?.items || []) {
      if (!map[iv.encounter_id] || iv.is_primary) {
        map[iv.encounter_id] = iv;
      }
    }
    return map;
  }, [ivQ.data]);

  const matchingWlMeta = useMemo(
    () => (listQ.data?.items || []).find((w) => w.mode === mode),
    [listQ.data, mode]
  );

  const detailQ = useQuery({
    queryKey: ["worklist-detail", matchingWlMeta?.worklist_id],
    queryFn: () => apiRequest<WorklistResponse>(`/api/v1/worklists/${encodeURIComponent(matchingWlMeta.worklist_id)}`),
    enabled: Boolean(matchingWlMeta?.worklist_id),
  });

  const genMut = useMutation({
    mutationFn: () =>
      apiRequest<WorklistResponse>("/api/v1/worklists/generate", {
        method: "POST",
        body: JSON.stringify({ discharge_week_start: selectedWeek, capacity, waitlist_size: 15, mode }),
      }),
    onSuccess: (res) => {
      pushToast(`Updated ${res.mode === "operational" ? "unique-patient" : "official"} priority list (${res.selected.length} patients).`, "ok");
      qc.invalidateQueries({ queryKey: ["worklists", selectedWeek] });
      qc.invalidateQueries({ queryKey: ["dashboard", selectedWeek] });
    },
    onError: (err) => pushToast(err instanceof ApiError ? err.detail : "Failed to generate priority list", "error"),
  });

  const approveMut = useMutation({
    mutationFn: (wlId: string) =>
      apiRequest<WorklistResponse>(`/api/v1/worklists/${encodeURIComponent(wlId)}/approve`, {
        method: "POST",
        body: JSON.stringify({ note: "Approved for Monday morning outreach" }),
      }),
    onSuccess: () => {
      pushToast("Weekly outreach list approved and locked.", "ok");
      qc.invalidateQueries({ queryKey: ["worklists", selectedWeek] });
    },
    onError: (err) => pushToast(err instanceof ApiError ? err.detail : "Approval failed", "error"),
  });

  const saveCallReviewMut = useMutation({
    mutationFn: async () => {
      if (!callReviewRow) return;
      const eid = callReviewRow.primary_encounter_id;
      const iv = reviewDetailQ.data?.persisted_interventions?.[0] || interventionByEnc[eid];
      const noteTxt = spokenSummary.trim();
      if (!noteTxt) {
        throw new Error("Please enter what was spoken on the call or follow-up summary.");
      }
      if (iv?.recommendation_id) {
        const ivAction = callStatus === "readmitted" ? "escalate" : callStatus;
        await apiRequest(`/api/v1/interventions/${encodeURIComponent(iv.recommendation_id)}/action`, {
          method: "POST",
          body: JSON.stringify({
            action: ivAction,
            reason: noteTxt,
            note: noteTxt,
          }),
        });
      }
      const effectiveReadmit =
        outcome30d === "1" || callStatus === "readmitted" ? 1 : outcome30d === "0" ? 0 : null;
      return apiRequest<any>(`/api/v1/outcomes/${encodeURIComponent(eid)}`, {
        method: "POST",
        body: JSON.stringify({
          arrival_status:
            effectiveReadmit === 1
              ? "readmitted_unplanned"
              : effectiveReadmit === 0 || callStatus === "contact_completed"
              ? "completed_home"
              : "expected_followup",
          reporting_status: "manual_checkin",
          symptom_trajectory: symptomState,
          surgical_complication_flag:
            callReviewRow.clinical_risk_category_code === "SURGICAL_OPERATION" && symptomState === "worsening",
          observed_readmitted_30d: effectiveReadmit,
          clinical_notes: noteTxt,
        }),
      });
    },
    onSuccess: (res: any) => {
      if (res?.shadow_retraining?.status === "queued") {
        pushToast("Outcome saved. Confirmed labels enter background training after the 30-day window.", "ok");
      } else if (res?.shadow_retraining?.status === "needs_confirmation") {
        pushToast("Outcome saved. Confirm no readmission once the 30-day window has closed.", "ok");
      } else if (res?.shadow_retraining?.status === "awaiting_day_30") {
        pushToast("Outcome saved. Training will pick it up when the 30-day window closes.", "ok");
      } else {
        pushToast("Outcome saved.", "ok");
      }
      setSpokenSummary("");
      setOutcome30d("pending");
      setCallReviewRow(null);
      qc.invalidateQueries({ queryKey: ["interventions", selectedWeek] });
      qc.invalidateQueries({ queryKey: ["worklists", selectedWeek] });
      qc.invalidateQueries({ queryKey: ["cohort-pulse"] });
      qc.invalidateQueries({ queryKey: ["patient-detail"] });
      qc.invalidateQueries({ queryKey: ["shadow-status"] });
    },
    onError: (err: any) => pushToast(err?.detail || err?.message || "Failed to save call review", "error"),
  });

  const wl = detailQ.data;
  const stats = useMemo(() => {
    const sel = wl?.selected || [];
    const avgRisk = sel.length ? sel.reduce((a: number, r: any) => a + (r.calibrated_risk_score || 0), 0) / sel.length : 0;
    const escalations = sel.filter((r: any) => r.requires_clinician_escalation).length;
    return { count: sel.length, avgRisk, escalations };
  }, [wl]);

  const rows = useMemo(() => {
    let src = tab === "selected" ? wl?.selected || [] : wl?.waitlist || [];
    if (mode === "operational") {
      if (quickFilter === "p1") src = src.filter((r: any) => r.call_tier === "P1");
      if (quickFilter === "safety") src = src.filter((r: any) => r.requires_clinician_escalation);
      if (quickFilter === "nurse") src = src.filter((r: any) => r.assigned_role === "nurse");
      if (quickFilter === "pharmacist") src = src.filter((r: any) => r.assigned_role === "pharmacist");
    }
    if (!search.trim()) return src;
    const q = search.trim().toLowerCase();
    return src.filter((r: any) => JSON.stringify(r).toLowerCase().includes(q));
  }, [wl, tab, search, quickFilter, mode]);

  return (
    <div className="workspace-stack">
      {user?.role === "nurse" && (
        <section className="nurse-focus">
          <div className="nurse-focus-icon" aria-hidden="true"><SectionIcon size={25}/></div>
          <div>
            <h2>Ward outreach</h2>
            <p>Review the weekly priority queue, identify safety flags, and record patient follow-ups.</p>
          </div>
          {wl && mode === "operational" && (
            <button type="button" className="btn" onClick={() => { setTab("selected"); setQuickFilter("nurse"); }}>
              <PhoneOutgoing size={16}/> Nurse calls
            </button>
          )}
        </section>
      )}
      {/* Clean 4-Card Summary Strip */}
      {wl && mode === "operational" && tab !== "registry" && (
        <div className="grid-kpi priority-tiers" style={{ marginBottom: 0 }}>
          <button
            type="button"
            className="kpi-card"
            onClick={() => { setTab("selected"); setQuickFilter(quickFilter === "p1" ? "all" : "p1"); }}
            style={{ textAlign: "left", cursor: "pointer", borderColor: quickFilter === "p1" ? "var(--danger)" : undefined }}
          >
            <span className="tier-symbol" aria-hidden="true"><SectionIcon size={17} /></span>
            <div className="kpi-label">P1 Urgent Calls</div>
            <div className="kpi-value" style={{ color: "var(--danger)" }}>{wl.tier_summary?.P1 ?? 0}</div>
            <div className="kpi-sub">Call first · highest risk or escalation</div>
          </button>
          <button
            type="button"
            className="kpi-card"
            onClick={() => { setTab("selected"); setQuickFilter("all"); }}
            style={{ textAlign: "left", cursor: "pointer" }}
          >
            <span className="tier-symbol" aria-hidden="true"><PhoneOutgoing size={17} /></span>
            <div className="kpi-label">P2 Follow-Up Calls</div>
            <div className="kpi-value">{wl.tier_summary?.P2 ?? 0}</div>
            <div className="kpi-sub">Scheduled inside 50-call weekly limit</div>
          </button>
          <button
            type="button"
            className="kpi-card"
            onClick={() => setTab("waitlist")}
            style={{ textAlign: "left", cursor: "pointer", borderColor: tab === "waitlist" ? "var(--moss)" : undefined }}
          >
            <span className="tier-symbol" aria-hidden="true"><ShieldCheck size={17} /></span>
            <div className="kpi-label">P3 Outside Call Capacity</div>
            <div className="kpi-value" style={{ color: "var(--moss)" }}>{wl.tier_summary?.P3 ?? 0}</div>
            <div className="kpi-sub">{wl.tier_summary?.clinician_review_needed_p3 ?? 0} need clinician review · rest standard care</div>
          </button>
          <div className="kpi-card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
            <div>
              <div className="kpi-label">Avg Risk &amp; Safety</div>
              <div className="kpi-value">{(stats.avgRisk * 100).toFixed(1)}%</div>
              <div className="kpi-sub" style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
                <span>{stats.escalations} safety flags</span>
                <span className={`badge ${wl.status === "approved" ? "badge-ok" : "badge-warn"}`}>
                  {wl.status === "approved" ? "Approved" : "Draft"}
                </span>
              </div>
            </div>
            <RiskPrecisionRing value={stats.avgRisk} size={58} />
          </div>
        </div>
      )}

      {/* Single Clean Control Toolbar */}
      <div className="panel" style={{ padding: "16px 20px", display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <div className="segmented" role="tablist" aria-label="Patient list views">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "selected"}
              className={`segmented-btn ${tab === "selected" ? "active" : ""}`}
              onClick={() => setTab("selected")}
            >
              P1 &amp; P2 Calls Needed ({wl?.selected.length ?? 0})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "waitlist"}
              className={`segmented-btn ${tab === "waitlist" ? "active" : ""}`}
              onClick={() => setTab("waitlist")}
            >
              P3 Outside Capacity ({wl?.tier_summary?.P3 ?? 0} total · {wl?.waitlist.length ?? 0} queued)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "registry"}
              className={`segmented-btn ${tab === "registry" ? "active" : ""}`}
              onClick={() => setTab("registry")}
            >
              All Discharged Patients
            </button>
          </div>

          {tab !== "registry" && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              {wl && (
                <>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => downloadBlob(`/api/v1/exports/${wl.worklist_id}/csv`, `${wl.worklist_id}.csv`)}
                  >
                    <FileDown size={14} /> Export CSV
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => downloadBlob(`/api/v1/exports/${wl.worklist_id}/pdf`, `${wl.worklist_id}.pdf`)}
                  >
                    <FileDown size={14} /> 1-Page Call List PDF
                  </button>
                </>
              )}

              {wl && wl.status !== "approved" && hasPermission("worklist:approve") && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={approveMut.isPending}
                  onClick={() => approveMut.mutate(wl.worklist_id)}
                >
                  <CheckCircle2 size={14} /> Approve Weekly List
                </button>
              )}

              {hasPermission("worklist:write") && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={genMut.isPending}
                  onClick={() => genMut.mutate()}
                >
                  <RefreshCw size={14} /> {wl ? "Refresh Top-50 List" : "Generate Top-50 Call List"}
                </button>
              )}
            </div>
          )}
        </div>

        {tab !== "registry" && (
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", flex: "1 1 320px" }}>
              <div style={{ position: "relative", flex: "1 1 230px", maxWidth: 320 }}>
                <Search size={14} style={{ position: "absolute", left: 11, top: "50%", transform: "translateY(-50%)", color: "var(--text-muted)" }} />
                <input
                  className="input"
                  style={{ width: "100%", paddingLeft: 32 }}
                  placeholder="Search patient, stay, action..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  aria-label="Filter priority patients"
                />
              </div>
              {mode === "operational" && (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {[
                    { id: "all", label: "All" },
                    { id: "p1", label: "P1 Urgent" },
                    { id: "safety", label: "Safety" },
                    { id: "nurse", label: "Nurse" },
                    { id: "pharmacist", label: "Pharmacist" },
                  ].map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      className={`btn btn-sm ${quickFilter === f.id ? "btn-primary" : ""}`}
                      onClick={() => setQuickFilter(f.id as any)}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              {wl && (
                <span style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                  Status: <strong style={{ color: wl.status === "approved" ? "var(--ok-700)" : "var(--teal-700)" }}>{wl.status === "approved" ? "Approved & Locked" : "Draft"}</strong>
                  {mode === "operational" && wl.n_high_conf_duplicates_collapsed ? (
                    <> · <strong>{wl.n_high_conf_duplicates_collapsed}</strong> duplicate stays grouped</>
                  ) : null}
                </span>
              )}
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => setShowAdvancedControls((s) => !s)}
              >
                {showAdvancedControls ? "Hide List Options" : "List Options"}
              </button>
            </div>
          </div>
        )}

        {tab !== "registry" && showAdvancedControls && (
          <div style={{ paddingTop: 10, borderTop: "1px solid var(--border)", display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>
              Ranking Mode:{" "}
              <select className="select" value={mode} onChange={(e) => setMode(e.target.value as any)}>
                <option value="operational">Unique Patients (Recommended for Outreach)</option>
                <option value="official">All Encounters (Official Scoring View)</option>
              </select>
            </label>
            <label style={{ fontSize: 12.5, fontWeight: 600 }}>
              Weekly Capacity:{" "}
              <input
                type="number"
                className="input mono"
                style={{ width: 76 }}
                min={1}
                max={500}
                value={capacity}
                onChange={(e) => setCapacity(Number(e.target.value))}
              />
            </label>
            <span style={{ fontSize: 12, color: "var(--text-muted)", display: "inline-flex", alignItems: "center", gap: 5 }}>
              <Info size={13} /> Operational mode prevents calling the same patient twice when duplicate registrations exist.
            </span>
          </div>
        )}
      </div>

      {/* Content */}
      {tab === "registry" ? (
        <PatientsPage selectedWeek={selectedWeek} embedded />
      ) : listQ.isLoading || detailQ.isLoading ? (
        <div className="panel">Loading priority patients for {selectedWeek}...</div>
      ) : !wl ? (
        <div className="panel empty-workspace">
          <SectionIcon size={25} aria-hidden="true" />
          <h3 style={{ margin: "0 0 6px" }}>No outreach list built for {selectedWeek} yet</h3>
          <p style={{ margin: "0 0 14px", color: "var(--text-secondary)", fontSize: 13 }}>
            Build this week’s 50-patient priority list to see who needs outreach first and why.
          </p>
          {hasPermission("worklist:write") && (
            <button type="button" className="btn btn-primary" onClick={() => genMut.mutate()}>
              Generate Top-50 Call List for {selectedWeek}
            </button>
          )}
        </div>
      ) : mode === "official" ? (
        <div className="table-wrap">
          <table className="clinical">
            <thead>
              <tr>
                <th>Rank</th>
                <th>Encounter</th>
                <th>30-Day Risk</th>
                <th>Action</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r: any) => (
                <tr key={r.encounter_id} onClick={() => setSelectedEncounter(r.encounter_id)} style={{ cursor: "pointer" }}>
                  <td className="mono">#{r.weekly_rank}</td>
                  <td className="mono">{r.encounter_id}</td>
                  <td className="mono" style={{ fontWeight: 700, color: r.risk_score >= 0.2 ? "var(--danger)" : r.risk_score >= 0.1 ? "var(--warn)" : "var(--mint)" }}>
                    {(r.risk_score * 100).toFixed(1)}%
                  </td>
                  <td>
                    <button type="button" className="btn btn-sm" onClick={(e) => { e.stopPropagation(); setSelectedEncounter(r.encounter_id); }}>
                      Inspect Patient
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="table-wrap">
          <table className="clinical">
            <thead>
              <tr>
                <th style={{ width: 170 }}>Priority &amp; Category</th>
                <th style={{ width: 175 }}>Patient</th>
                <th style={{ width: 120 }}>Risk %</th>
                <th>AI Reason &amp; Assigned Care</th>
                <th style={{ width: 230 }}>Call Status &amp; Remark</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                    No patients match your search filter.
                  </td>
                </tr>
              ) : (
                rows.map((r: any) => {
                  const rb = riskBadge(r.calibrated_risk_score);
                  const deferred = String(r.assigned_staff_slot || "").includes("DEFERRED");
                  const tierCls = r.call_tier === "P1" ? "badge-danger" : r.call_tier === "P2" ? "badge-warn" : "badge-ok";
                  const catCls =
                    r.clinical_risk_category_code === "SURGICAL_OPERATION"
                      ? "badge-danger"
                      : r.clinical_risk_category_code === "MILD_FEBRILE_LOW_ACUITY"
                      ? "badge-ok"
                      : "badge-neutral";
                  const iv = interventionByEnc[r.primary_encounter_id];
                  const latestNote = iv?.notes ? String(iv.notes).split("\n").slice(-1)[0] : "";
                  const statusLabel = iv?.status ? iv.status.replace(/_/g, " ") : r.review_status;
                  const statusDone =
                    statusLabel.toLowerCase().includes("completed") ||
                    statusLabel.toLowerCase().includes("follow up") ||
                    statusLabel.toLowerCase().includes("approved");
                  return (
                    <tr
                      key={r.primary_encounter_id}
                      onClick={() => {
                        setSpokenSummary("");
                        setCallReviewRow(r);
                      }}
                      className={callReviewRow?.primary_encounter_id === r.primary_encounter_id ? "selected-row" : ""}
                      style={{ cursor: "pointer" }}
                    >
                      <td>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 5 }}>
                          <span className="mono" style={{ fontWeight: 700, fontSize: 13 }}>#{r.rank}</span>
                          <span className={`badge ${tierCls} mono`} style={{ fontSize: 10.5 }}>
                            {r.call_tier || (r.call_required === false ? "P3" : "P2")}
                            {r.call_required === false ? (r.requires_clinician_escalation ? " · Clinician Review" : " · Standard Care") : ""}
                          </span>
                        </div>
                        {r.clinical_risk_category && (
                          <span className={`badge ${catCls}`} style={{ fontSize: 10 }}>
                            {r.clinical_risk_category}
                          </span>
                        )}
                      </td>
                      <td>
                        <div className="mono" style={{ fontWeight: 600, fontSize: 12.5, color: "var(--mint)", display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                          {r.primary_encounter_id}
                          <PatientPreview encounterId={r.primary_encounter_id} patientId={r.entity_patient_id} risk={r.calibrated_risk_score} />
                        </div>
                        <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 3 }}>
                          {r.entity_patient_id}
                          {r.source_encounter_ids?.length > 1 && ` · ${r.source_encounter_ids.length} stays`}
                        </div>
                      </td>
                      <td>
                        <div className="risk-meter" style={{ color: r.calibrated_risk_score >= .2 ? "var(--danger)" : r.calibrated_risk_score >= .1 ? "var(--warn)" : "var(--mint)" }}>
                          <div className="risk-meter-top">
                            <span className="risk-meter-pct">{(r.calibrated_risk_score * 100).toFixed(1)}%</span>
                            <span className="risk-meter-tier">{rb.label}</span>
                          </div>
                          <div className="risk-meter-track">
                            <div className="risk-meter-bar" style={{ width: `${Math.min(100, Math.max(4, r.calibrated_risk_score * 100))}%` }} />
                          </div>
                        </div>
                      </td>
                      <td style={{ maxWidth: 340 }}>
                        <div style={{ fontSize: 12.5, color: "var(--soot)", lineHeight: 1.45, marginBottom: 5 }}>
                          {r.concise_risk_factors}
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", fontSize: 11.5, color: "var(--ink-secondary)" }}>
                          <span className={`badge ${deferred ? "badge-warn" : "badge-neutral"}`} style={{ fontSize: 10.5 }}>
                            {deferred ? "Deferred" : r.assigned_staff_slot}
                          </span>
                          <span>{r.primary_intervention}</span>
                        </div>
                      </td>
                      <td>
                        <div style={{ display: "flex", flexDirection: "column", gap: 6, alignItems: "flex-start" }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                            <span style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 12, fontWeight: 500, color: statusDone ? "var(--ok)" : "var(--ink-secondary)" }}>
                              <span style={{ width: 7, height: 7, borderRadius: 99, background: statusDone ? "var(--ok)" : "var(--warn)" }} />
                              {statusLabel}
                            </span>
                            {r.requires_clinician_escalation && (
                              <span className="badge badge-danger" style={{ fontSize: 10 }}>Safety</span>
                            )}
                          </div>
                          {latestNote && (
                            <div style={{ fontSize: 11.5, color: "var(--soot)", background: "var(--apple-surface-subtle)", padding: "4px 8px", borderRadius: 6, width: "100%" }}>
                              “{latestNote}”
                            </div>
                          )}
                          {hasPermission("workflow:write") && (
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSpokenSummary("");
                                setCallReviewRow(r);
                              }}
                            >
                              <MessageSquarePlus size={12} /> Open &amp; Remark
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      )}

      {callReviewRow &&
        createPortal(
          <div
            className="modal-center-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label="Call Review and AI Analysis"
            onClick={() => setCallReviewRow(null)}
          >
            <div className="modal-center" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", borderBottom: "1px solid var(--border)", paddingBottom: 12 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
                <RiskPrecisionRing value={callReviewRow.calibrated_risk_score} size={52} />
                <div>
                  <div className="mono" style={{ fontSize: 12, color: callReviewRow.calibrated_risk_score >= 0.2 ? "var(--danger)" : "var(--mint)", fontWeight: 700 }}>
                    {callReviewRow.primary_encounter_id} · {callReviewRow.call_tier || "P2"} · {(callReviewRow.calibrated_risk_score * 100).toFixed(1)}% Risk
                  </div>
                  <h2 style={{ margin: "2px 0 0", fontSize: 20 }}>AI Selection Rationale &amp; Call Log</h2>
                </div>
              </div>
              <button type="button" className="btn btn-sm" onClick={() => setCallReviewRow(null)}>
                <X size={14} /> Close
              </button>
            </div>

            <div className="panel" style={{ padding: "10px 14px", fontSize: 12.5 }}>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                <span>
                  <strong>Patient:</strong> {reviewDetailQ.data?.source_observations?.age ?? "—"}y · {reviewDetailQ.data?.source_observations?.sex ?? "—"} ·{" "}
                  <span className="mono">{reviewDetailQ.data?.cleaned_values?.primary_dx_norm || "—"}</span>
                </span>
                {callReviewRow.clinical_risk_category && (
                  <span
                    className={`badge ${
                      callReviewRow.clinical_risk_category_code === "SURGICAL_OPERATION"
                        ? "badge-danger"
                        : callReviewRow.clinical_risk_category_code === "MILD_FEBRILE_LOW_ACUITY"
                        ? "badge-ok"
                        : "badge-warn"
                    }`}
                  >
                    {callReviewRow.clinical_risk_category}
                  </span>
                )}
              </div>
              <div style={{ marginTop: 4, fontSize: 12, color: "var(--ink-secondary)" }}>
                Department: {reviewDetailQ.data?.source_observations?.department || "—"} · Meds:{" "}
                {reviewDetailQ.data?.cleaned_values?.n_discharge_medications ?? "—"} · Follow-up:{" "}
                {reviewDetailQ.data?.cleaned_values?.followup_scheduled_clean || "—"}
              </div>
            </div>

            <div className="grid-2" style={{ gap: 16, alignItems: "start" }}>
              <AnatomyFocusViewer
                dxCode={reviewDetailQ.data?.cleaned_values?.primary_dx_norm || reviewDetailQ.data?.source_observations?.primary_dx_code_raw}
                department={reviewDetailQ.data?.source_observations?.department}
                procedures={reviewDetailQ.data?.source_observations?.procedures}
                categoryCode={callReviewRow.clinical_risk_category_code}
                categoryLabel={callReviewRow.clinical_risk_category}
                riskScore={Number(callReviewRow.calibrated_risk_score || 0)}
                compact
              />

              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                <div className="glass-accent" style={{ padding: "12px 14px", fontSize: 12.5, display: "flex", flexDirection: "column", gap: 6 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <strong>Why Selected (AI Clinical Analysis)</strong>
                    <span className="badge badge-neutral mono" style={{ fontSize: 10 }}>
                      {reviewExpQ.data?.explanations?.ai_synthesis?.analysis_source === "groq_llm_grounded"
                        ? `Groq · ${reviewExpQ.data.explanations.ai_synthesis.model}`
                        : "TreeSHAP Grounded"}
                    </span>
                  </div>
                  {(reviewExpQ.isLoading || !reviewExpQ.data) ? (
                    <div style={{ color: "var(--ink-muted)" }}>{callReviewRow.concise_risk_factors || "Loading explanation..."}</div>
                  ) : (
                    <>
                      <div style={{ fontWeight: 500, color: "var(--soot)" }}>
                        {reviewExpQ.data?.explanations?.ai_synthesis?.why_high_risk || callReviewRow.concise_risk_factors}
                      </div>
                      {(reviewExpQ.data?.explanations?.ai_clinical_notes?.risk_factor_points || []).length > 0 && (
                        <ul style={{ margin: "2px 0 0 16px", padding: 0, fontSize: 12, color: "var(--ink-secondary)" }}>
                          {reviewExpQ.data.explanations.ai_clinical_notes.risk_factor_points.slice(0, 3).map((pt: string, i: number) => (
                            <li key={i}>{pt}</li>
                          ))}
                        </ul>
                      )}
                    </>
                  )}
                </div>

                <div className="panel" style={{ padding: "14px 16px", display: "flex", flexDirection: "column", gap: 10 }}>
                  <h3 className="panel-title"><SectionIcon className="section-icon" size={18} aria-hidden="true" />Write Call Remark (For Follow-Up)</h3>
                  <div className="field-grid" style={{ fontSize: 12.5 }}>
                    <label style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                      <span>Follow-Up Call Status</span>
                      <select
                        className="select"
                        value={callStatus}
                        onChange={(e) => {
                          const v = e.target.value;
                          setCallStatus(v);
                          if (v === "readmitted") setOutcome30d("1");
                        }}
                      >
                        <option value="follow_up_arranged">Follow-Up Arranged</option>
                        <option value="contact_completed">Contact Completed</option>
                        <option value="contact_attempted">No Answer / Retry Needed</option>
                        <option value="escalate">Worsening Symptoms — Escalate</option>
                        <option value="readmitted">Readmitted Unplanned (+1)</option>
                      </select>
                    </label>
                    <label style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                      <span>Reported Symptom Status</span>
                      <select className="select" value={symptomState} onChange={(e) => setSymptomState(e.target.value)}>
                        <option value="improving">Improving</option>
                        <option value="stable">Stable</option>
                        <option value="worsening">Worsening</option>
                      </select>
                    </label>
                  </div>
                  <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12.5 }}>
                    <span>30-Day Discharge Period Result (Continual Model Feedback)</span>
                    <select
                      className="select"
                      value={outcome30d}
                      onChange={(e) => setOutcome30d(e.target.value as "pending" | "0" | "1")}
                    >
                      <option value="pending">Pending — Still within 30-day window</option>
                      <option value="0">30-Day Period Over — Recovered Safely (Not Readmitted = 0)</option>
                      <option value="1">Unplanned 30-Day Readmission Occurred (Readmitted = 1)</option>
                    </select>
                    <span style={{ fontSize: 11, color: "var(--ink-muted)" }}>
                      Confirmed labels enter background shadow training once the 30-day window has closed. Confirm negative outcomes after day 30.
                    </span>
                  </label>
                  <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 12.5 }}>
                    <span>What the Patient / Family Spoke About (Follow-Up Review Note)</span>
                    <textarea
                      className="input"
                      rows={3}
                      style={{ padding: 10, resize: "vertical" }}
                      placeholder="Example: Spoke with patient son — mild wound tenderness but taking antibiotics; clinic wound check scheduled Friday 10 AM."
                      value={spokenSummary}
                      onChange={(e) => setSpokenSummary(e.target.value)}
                    />
                  </label>
                  {interventionByEnc[callReviewRow.primary_encounter_id]?.notes && (
                    <div className="glass-subtle" style={{ padding: "8px 10px", fontSize: 12 }}>
                      <strong>Previous Call Notes:</strong> {interventionByEnc[callReviewRow.primary_encounter_id].notes}
                    </div>
                  )}
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={saveCallReviewMut.isPending}
                    onClick={() => saveCallReviewMut.mutate()}
                  >
                    {saveCallReviewMut.isPending ? "Saving..." : "Save Remark & Follow-Up"}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>,
        document.body
        )}

      <PatientIntelligenceDrawer encounterId={selectedEncounter} onClose={() => setSelectedEncounter(null)} />
    </div>
  );
};
