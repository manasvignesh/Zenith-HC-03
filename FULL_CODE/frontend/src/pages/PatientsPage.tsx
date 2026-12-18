import { PatientPreview } from "../components/PatientPreview";
import { shortDiagnosisLabel } from "../components/diagnosisLabels";
import React, { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Upload, RotateCcw } from "lucide-react";
import { apiRequest, ApiError } from "../api/client";
import type { PatientListItem } from "../api/types";
import { useToast } from "../context/ToastContext";
import { PatientIntelligenceDrawer } from "../components/PatientIntelligenceDrawer";

export const PatientsPage: React.FC<{ selectedWeek: string; embedded?: boolean }> = ({ selectedWeek, embedded = false }) => {
  const { pushToast } = useToast();
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [weekFilter, setWeekFilter] = useState<string>(selectedWeek);

  React.useEffect(() => {
    setWeekFilter(selectedWeek);
    setPage(1);
  }, [selectedWeek]);
  const [dept, setDept] = useState("");
  const [riskBand, setRiskBand] = useState("");
  const [selectedEnc, setSelectedEnc] = useState<string | null>(null);
  const [uploadRes, setUploadRes] = useState<any | null>(null);

  const qParams = new URLSearchParams({
    page: String(page),
    page_size: "25",
    sort_desc: "true",
  });
  if (search.trim()) qParams.set("search", search.trim());
  if (weekFilter) qParams.set("week", weekFilter);
  if (dept) qParams.set("department", dept);
  if (riskBand) qParams.set("risk_band", riskBand);

  const ptsQ = useQuery({
    queryKey: ["patients", page, search, weekFilter, dept, riskBand],
    queryFn: () => apiRequest<{ page: number; page_size: number; total: number; items: PatientListItem[] }>(`/api/v1/patients?${qParams.toString()}`),
  });

  const uploadMut = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return apiRequest<any>("/api/v1/predictions/upload", { method: "POST", body: fd });
    },
    onSuccess: (res) => {
      setUploadRes(res);
      pushToast(`Scored ${res.n_records} synthetic records in ${res.inference_ms} ms.`, "ok");
    },
    onError: (err) => pushToast(err instanceof ApiError ? err.detail : "CSV upload failed", "error"),
  });

  const resetFilters = () => {
    setSearch("");
    setWeekFilter("");
    setDept("");
    setRiskBand("");
    setPage(1);
  };

  return (
    <div>
      <div className="panel filter-strip" style={{ marginBottom: 18 }}>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <input
            className="input"
            placeholder="Search ID, patient, or Dx..."
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }}
            style={{ width: 248 }}
          />
          <select className="select" value={weekFilter} onChange={(e) => { setWeekFilter(e.target.value); setPage(1); }} aria-label="Filter by week">
            <option value="">All 26 Test Weeks</option>
            {selectedWeek && <option value={selectedWeek}>Selected Week ({selectedWeek})</option>}
          </select>
          <select className="select" value={dept} onChange={(e) => { setDept(e.target.value); setPage(1); }} aria-label="Filter by department">
            <option value="">All Departments</option>
            <option value="General Medicine">General Medicine</option>
            <option value="Obstetrics & Gynaecology">Obstetrics &amp; Gynaecology</option>
            <option value="General Surgery">General Surgery</option>
            <option value="Pulmonary Medicine">Pulmonary Medicine</option>
            <option value="Cardiology">Cardiology</option>
            <option value="Nephrology">Nephrology</option>
            <option value="Orthopaedics">Orthopaedics</option>
            <option value="Oncology (Day Care)">Oncology (Day Care)</option>
          </select>
          <select className="select" value={riskBand} onChange={(e) => { setRiskBand(e.target.value); setPage(1); }} aria-label="Filter by operational display band">
            <option value="">All Risk Bands (Display)</option>
            <option value="high">High (&gt;= 20%)</option>
            <option value="moderate">Moderate (10-20%)</option>
            <option value="low">Low (&lt; 10%)</option>
          </select>
          <button type="button" className="btn btn-sm" onClick={resetFilters}>
            <RotateCcw size={12} /> Reset
          </button>
        </div>

        <label className="btn btn-sm" style={{ cursor: "pointer" }}>
          <Upload size={13} /> Batch CSV Score (max 2MB / 2,000 synthetic rows)
          <input
            type="file"
            accept=".csv"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) uploadMut.mutate(f);
              e.target.value = "";
            }}
          />
        </label>
      </div>

      {uploadRes && (
        <div className="panel" style={{ marginBottom: 12, background: "var(--teal-50)" }}>
          <div className="panel-header">
            <strong>Batch CSV Inference Result ({uploadRes.n_records} rows · {uploadRes.inference_ms} ms · not persisted to registry)</strong>
            <button type="button" className="btn btn-sm" onClick={() => setUploadRes(null)}>Dismiss</button>
          </div>
          <div style={{ fontSize: 12 }}>
            Top scored row: <span className="mono">{uploadRes.predictions?.[0]?.encounter_id}</span> →{" "}
            <strong>{((uploadRes.predictions?.[0]?.risk_score || 0) * 100).toFixed(1)}%</strong>
          </div>
        </div>
      )}

      {ptsQ.isLoading && <div className="panel">Loading patient registry...</div>}
      {ptsQ.isError && <div className="banner banner-danger">{(ptsQ.error as Error).message}</div>}

      {ptsQ.data && (
        <>
          <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 8 }}>
            Showing {ptsQ.data.items.length} of <strong>{ptsQ.data.total}</strong> synthetic encounters (Page {ptsQ.data.page}) · Operational risk bands are display tiers, not clinical thresholds.
          </div>
          <div className="table-wrap" style={{ overflowX: "auto" }}>
            <table className="clinical">
              <thead>
                <tr>
                  <th>Encounter ID</th>
                  <th>Age / Sex &amp; Dept</th>
                  <th>Primary Diagnosis</th>
                  <th>Risk</th>
                  <th>Category</th>
                  <th>Primary Intervention</th>
                  <th>Flags</th>
                </tr>
              </thead>
              <tbody>
                {ptsQ.data.items.map((p) => (
                  <tr key={p.encounter_id} onClick={() => setSelectedEnc(p.encounter_id)} style={{ cursor: "pointer" }}>
                    <td>
                      <div className="mono" style={{ fontWeight: 600, color: "var(--mint)", display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                        {p.encounter_id}
                        <PatientPreview encounterId={p.encounter_id} patientId={p.patient_id} age={p.age} sex={p.sex} diagnosis={p.primary_dx_norm} department={p.department} risk={p.calibrated_risk_score} />
                      </div>
                      <div className="mono" style={{ fontSize: 11, color: "var(--ink-muted)", marginTop: 2 }}>{p.patient_id} · {p.discharge_week_start}</div>
                    </td>
                    <td>
                      <div style={{ fontWeight: 500 }}>{p.department}</div>
                      <div style={{ fontSize: 11.5, color: "var(--ink-muted)", marginTop: 2 }}>{p.age}y · {p.sex}</div>
                    </td>
                    <td>
                      <div style={{ fontWeight: 500 }}>{shortDiagnosisLabel(p.primary_dx_norm) || p.primary_dx_norm}</div>
                      <div className="mono" style={{ fontSize: 11, color: "var(--ink-muted)", marginTop: 2 }}>{p.primary_dx_norm}</div>
                    </td>
                    <td>
                      <div className="risk-meter" style={{ color: p.calibrated_risk_score >= 0.2 ? "var(--danger)" : p.calibrated_risk_score >= 0.1 ? "var(--warn)" : "var(--mint)" }}>
                        <div className="risk-meter-top">
                          <span className="risk-meter-pct">{(p.calibrated_risk_score * 100).toFixed(1)}%</span>
                          <span className="risk-meter-tier">{p.calibrated_risk_score >= 0.2 ? "High" : p.calibrated_risk_score >= 0.1 ? "Elev" : "Low"}</span>
                        </div>
                        <div className="risk-meter-track">
                          <div className="risk-meter-bar" style={{ width: `${Math.min(100, Math.max(4, p.calibrated_risk_score * 100))}%` }} />
                        </div>
                      </div>
                    </td>
                    <td>
                      {p.clinical_risk_category?.category_label ? (
                        <span
                          className={`badge ${
                            p.clinical_risk_category.category_code === "SURGICAL_OPERATION"
                              ? "badge-danger"
                              : p.clinical_risk_category.category_code === "MILD_FEBRILE_LOW_ACUITY"
                              ? "badge-ok"
                              : "badge-neutral"
                          }`}
                          style={{ fontSize: 10.5 }}
                        >
                          {p.clinical_risk_category.category_label}
                        </span>
                      ) : (
                        <span style={{ color: "var(--ink-muted)", fontSize: 12 }}>—</span>
                      )}
                    </td>
                    <td style={{ fontWeight: 500, fontSize: 12.5 }}>{p.primary_intervention}</td>
                    <td>
                      {p.requires_escalation === 1 ? (
                        <span className="badge badge-danger">Escalation</span>
                      ) : p.duplicate_confidence !== "NONE" ? (
                        <span className="badge badge-teal">{p.duplicate_confidence} DUP</span>
                      ) : (
                        <span className="badge badge-neutral" style={{ opacity: 0.72 }}>Standard</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div style={{ display: "flex", gap: 8, marginTop: 10, justifyContent: "flex-end" }}>
            <button type="button" className="btn btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</button>
            <button type="button" className="btn btn-sm" disabled={page * 25 >= ptsQ.data.total} onClick={() => setPage((p) => p + 1)}>Next</button>
          </div>
        </>
      )}

      <PatientIntelligenceDrawer encounterId={selectedEnc} onClose={() => setSelectedEnc(null)} />
    </div>
  );
};
