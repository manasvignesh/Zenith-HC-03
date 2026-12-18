import React, { useEffect, useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  Calendar,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  Eye,
  FileText,
  Layers,
  QrCode,
  Scissors,
  ShieldAlert,
  Sparkles,
  Upload,
} from "lucide-react";
import { apiRequest, getStoredToken } from "../api/client";
import { isPathAllowedForRole, useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";

interface PdfIntakeWorkspaceProps {
  selectedWeek?: string;
  onEncounterScored?: (scoredPayload: any) => void;
  onJumpToEnrollment?: (encounterId: string) => void;
  onWeekChange?: (week: string) => void;
  onJumpToCallList?: (week?: string) => void;
}

const MANDATORY_FIELDS = new Set([
  "age",
  "sex",
  "admit_date",
  "discharge_date",
  "department",
  "primary_dx_code",
  "discharge_disposition",
]);

const DEFAULT_FALLBACK_DISPLAY = {
  payer_type: "Self-pay",
  admission_type: "Emergency",
  prior_admissions_6m: "0",
  prior_ed_visits_12m: "0",
  n_discharge_medications: "0",
};

function sanitizeConfirmPayload(
  draft: any,
  editedValues: Record<string, string>,
  resolvedConflicts: Record<string, any>
): Record<string, any> {
  const merged: Record<string, string> = {};
  for (const [k, v] of Object.entries(draft?.extracted_fields || {})) {
    if (v !== null && v !== undefined) merged[k] = String(v);
  }
  for (const [k, v] of Object.entries(editedValues)) {
    merged[k] = v;
  }
  for (const [k, v] of Object.entries(resolvedConflicts)) {
    merged[k] = String(v);
  }

  const numOrNull = (val?: string) => {
    const t = (val ?? "").trim();
    if (!t) return null;
    const n = Number(t);
    return Number.isFinite(n) ? n : null;
  };
  const intOrDefault = (val: string | undefined, defVal: number) => {
    const t = (val ?? "").trim();
    if (!t) return defVal;
    const n = Number(t);
    return Number.isFinite(n) ? Math.max(0, Math.round(n)) : defVal;
  };

  return {
    encounter_id: (merged.encounter_id || "").trim() || null,
    patient_id: (merged.patient_id || "").trim() || null,
    admit_date: (merged.admit_date || "").trim(),
    discharge_date: (merged.discharge_date || "").trim(),
    age: Number(merged.age),
    sex: (merged.sex || "").trim(),
    payer_type: (merged.payer_type || "").trim() || DEFAULT_FALLBACK_DISPLAY.payer_type,
    admission_type: (merged.admission_type || "").trim() || DEFAULT_FALLBACK_DISPLAY.admission_type,
    department: (merged.department || "").trim(),
    primary_dx_code: (merged.primary_dx_code || "").trim(),
    primary_dx_desc: (merged.primary_dx_desc || "").trim() || null,
    secondary_dx_codes: (merged.secondary_dx_codes || "").trim() || null,
    n_secondary_dx: numOrNull(merged.n_secondary_dx) !== null ? Math.round(Number(merged.n_secondary_dx)) : null,
    procedures: (merged.procedures || "").trim() || null,
    length_of_stay_days:
      numOrNull(merged.length_of_stay_days) !== null ? Math.max(1, Math.round(Number(merged.length_of_stay_days))) : null,
    prior_admissions_6m: intOrDefault(merged.prior_admissions_6m, 0),
    prior_admissions_12m:
      numOrNull(merged.prior_admissions_12m) !== null ? Math.max(0, Math.round(Number(merged.prior_admissions_12m))) : null,
    prior_ed_visits_12m: intOrDefault(merged.prior_ed_visits_12m, 0),
    days_since_last_discharge: numOrNull(merged.days_since_last_discharge),
    discharge_disposition: (merged.discharge_disposition || "").trim(),
    n_discharge_medications: intOrDefault(merged.n_discharge_medications, 0),
    followup_scheduled: (merged.followup_scheduled || "").trim() || null,
    hb_g_dl: numOrNull(merged.hb_g_dl),
    creatinine_mg_dl: numOrNull(merged.creatinine_mg_dl),
    sodium_mmol_l: numOrNull(merged.sodium_mmol_l),
    potassium_mmol_l: numOrNull(merged.potassium_mmol_l),
    albumin_g_dl: numOrNull(merged.albumin_g_dl),
    hba1c_pct: numOrNull(merged.hba1c_pct),
    wbc_10e9_l: numOrNull(merged.wbc_10e9_l),
  };
}

export const PdfIntakeWorkspace: React.FC<PdfIntakeWorkspaceProps> = ({
  selectedWeek,
  onEncounterScored,
  onJumpToEnrollment,
  onWeekChange,
  onJumpToCallList,
}) => {
  const { user } = useAuth();
  const { pushToast } = useToast();
  const qc = useQueryClient();

  const [stagedFiles, setStagedFiles] = useState<File[]>([]);
  const [batchResult, setBatchResult] = useState<any | null>(null);
  const [selectedDraftId, setSelectedDraftId] = useState<string | null>(null);
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [pdfPreviewUrl, setPdfPreviewUrl] = useState<string | null>(null);
  const [previewNote, setPreviewNote] = useState<string>("");
  const [targetDischargeDate, setTargetDischargeDate] = useState<string>(selectedWeek || "2025-12-22");
  const [dateManuallySet, setDateManuallySet] = useState<boolean>(false);
  const [assignToSelectedDate, setAssignToSelectedDate] = useState<boolean>(true);
  const [lastSyncedInfo, setLastSyncedInfo] = useState<{ count: number; week: string; encounters: string[] } | null>(null);

  useEffect(() => {
    if (selectedWeek && !dateManuallySet) {
      setTargetDischargeDate(selectedWeek);
    }
  }, [selectedWeek, dateManuallySet]);

  // Per-draft edits, conflict resolutions, identity flags, and confirmed ML results
  const [editsByDraft, setEditsByDraft] = useState<Record<string, Record<string, string>>>({});
  const [conflictsByDraft, setConflictsByDraft] = useState<Record<string, Record<string, any>>>({});
  const [identityConfirmedByDraft, setIdentityConfirmedByDraft] = useState<Record<string, boolean>>({});
  const [ambigResolvedByDraft, setAmbigResolvedByDraft] = useState<Record<string, boolean>>({});
  const [enrollMonitoring, setEnrollMonitoring] = useState<boolean>(false);
  const [scoredByDraft, setScoredByDraft] = useState<Record<string, any>>({});
  const [collapsedSections, setCollapsedSections] = useState<Record<string, boolean>>({});

  const drafts: any[] = batchResult?.drafts || [];
  const activeDraft = useMemo(
    () => drafts.find((d) => d.draft_id === selectedDraftId) || drafts[0] || null,
    [drafts, selectedDraftId]
  );

  // Sync active document selection & authenticated inline PDF Blob URL
  useEffect(() => {
    if (!activeDraft) {
      setSelectedDocId(null);
      return;
    }
    const firstDocId = activeDraft.documents?.[0]?.document_id || null;
    setSelectedDocId((prev) =>
      activeDraft.documents?.some((d: any) => d.document_id === prev) ? prev : firstDocId
    );
  }, [activeDraft?.draft_id]);

  useEffect(() => {
    let revokeUrl: string | null = null;
    let cancelled = false;
    async function loadPdfBlob() {
      const docBelongsToDraft = activeDraft?.documents?.some((d: any) => d.document_id === selectedDocId);
      if (!activeDraft || !selectedDocId || !docBelongsToDraft) {
        if (!activeDraft) {
          setPdfPreviewUrl(null);
          setPreviewNote("");
        }
        return;
      }
      if (scoredByDraft[activeDraft.draft_id] || activeDraft.status === "confirmed") {
        setPdfPreviewUrl(null);
        setPreviewNote("Temporary uploaded PDF binary purged after clinical confirmation (source snippets & audit trail preserved).");
        return;
      }
      try {
        const token = getStoredToken();
        const resp = await fetch(
          `/api/v1/onboarding/pdf/drafts/${encodeURIComponent(activeDraft.draft_id)}/documents/${encodeURIComponent(selectedDocId)}/content`,
          { headers: token ? { Authorization: `Bearer ${token}` } : undefined }
        );
        if (!resp.ok) {
          if (!cancelled) {
            setPdfPreviewUrl(null);
            setPreviewNote("PDF preview unavailable.");
          }
          return;
        }
        const blob = await resp.blob();
        const objUrl = URL.createObjectURL(blob);
        revokeUrl = objUrl;
        if (!cancelled) {
          setPdfPreviewUrl(objUrl);
          setPreviewNote("");
        }
      } catch {
        if (!cancelled) {
          setPdfPreviewUrl(null);
          setPreviewNote("Unable to stream PDF preview.");
        }
      }
    }
    loadPdfBlob();
    return () => {
      cancelled = true;
      if (revokeUrl) URL.revokeObjectURL(revokeUrl);
    };
  }, [activeDraft?.draft_id, selectedDocId, scoredByDraft]);

  const extractMut = useMutation({
    mutationFn: async (files: File[]) => {
      const form = new FormData();
      files.forEach((f) => form.append("files", f));
      const token = getStoredToken();
      const resp = await fetch("/api/v1/onboarding/pdf/extract-batch", {
        method: "POST",
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        body: form,
      });
      const json = await resp.json();
      if (!resp.ok) {
        throw new Error(json?.detail || `PDF extraction failed (${resp.status})`);
      }
      return json;
    },
    onSuccess: (data) => {
      setBatchResult(data);
      setEditsByDraft({});
      setConflictsByDraft({});
      setIdentityConfirmedByDraft({});
      setAmbigResolvedByDraft({});
      setScoredByDraft({});
      setCollapsedSections({});
      setLastSyncedInfo(null);
      const firstId = data?.drafts?.[0]?.draft_id || null;
      setSelectedDraftId(firstId);
      const sum = data?.summary || {};
      pushToast(
        `Parsed ${sum.documents_parsed ?? 0}/${sum.files_received ?? 0} PDF(s) into ${sum.patients_identified ?? 0} patient draft(s)`,
        sum.invalid_or_unreadable_documents > 0 ? "info" : "ok"
      );
    },
    onError: (err: Error) => {
      pushToast(err.message, "error");
    },
  });

  const splitDraftMut = useMutation({
    mutationFn: async (draftId: string) => {
      return apiRequest<any>(`/api/v1/onboarding/pdf/drafts/${encodeURIComponent(draftId)}/split`, {
        method: "POST",
      });
    },
    onSuccess: (splitRes) => {
      const splitDrafts = splitRes?.drafts || [];
      setBatchResult((prev: any) => {
        const prevFailed = prev?.failed_documents || [];
        return {
          ...splitRes,
          failed_documents: [...prevFailed, ...(splitRes?.failed_documents || [])],
        };
      });
      setEditsByDraft({});
      setConflictsByDraft({});
      setIdentityConfirmedByDraft({});
      setAmbigResolvedByDraft({});
      setScoredByDraft({});
      setCollapsedSections({});
      setSelectedDraftId(splitDrafts[0]?.draft_id || null);
      pushToast(
        `Separated multi-patient PDF into ${splitDrafts.length} individual patient record(s). Ready to send to Call List!`,
        "ok"
      );
    },
    onError: (err: Error) => pushToast(err.message, "error"),
  });

  const confirmSingleMut = useMutation({
    mutationFn: async (draft: any) => {
      const did = draft.draft_id;
      const fieldsPayload = sanitizeConfirmPayload(
        draft,
        editsByDraft[did] || {},
        conflictsByDraft[did] || {}
      );
      return apiRequest<any>("/api/v1/onboarding/pdf/confirm", {
        method: "POST",
        body: JSON.stringify({
          draft_id: did,
          confirm: true,
          fields: fieldsPayload,
          resolved_conflicts: conflictsByDraft[did] || {},
          resolve_ambiguous_identity: Boolean(ambigResolvedByDraft[did]),
          enroll_for_recovery: enrollMonitoring,
          target_discharge_date: assignToSelectedDate && targetDischargeDate.trim() ? targetDischargeDate.trim() : null,
          note: "Confirmed via Lumera adaptive PDF clinical review",
        }),
      });
    },
    onSuccess: (data) => {
      const did = data.draft_id;
      setScoredByDraft((prev) => ({ ...prev, [did]: data }));
      const pat = data?.patients?.[0];
      const wk = pat?.discharge_week_start || targetDischargeDate;
      if (pat?.discharge_week_start && onWeekChange) {
        onWeekChange(pat.discharge_week_start);
      }
      if (pat?.encounter_id) {
        setLastSyncedInfo({ count: 1, week: wk, encounters: [pat.encounter_id] });
      }
      onEncounterScored?.(pat || data);
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["patients"] });
      qc.invalidateQueries({ queryKey: ["weeks"] });
      qc.invalidateQueries({ queryKey: ["worklists"] });
      qc.invalidateQueries({ queryKey: ["interventions"] });
      qc.invalidateQueries({ queryKey: ["reg-patient-search"] });
      pushToast(
        `Encounter ${pat?.encounter_id} scored (${((pat?.calibrated_risk_score ?? 0) * 100).toFixed(1)}%) & sent directly to Call List (${wk})`,
        "ok"
      );
    },
    onError: (err: Error) => pushToast(err.message, "error"),
  });

  const confirmBatchMut = useMutation({
    mutationFn: async (readyDrafts: any[]) => {
      const targetIso = assignToSelectedDate && targetDischargeDate.trim() ? targetDischargeDate.trim() : null;
      const items = readyDrafts.map((d) => ({
        draft_id: d.draft_id,
        confirm: true,
        fields: sanitizeConfirmPayload(d, editsByDraft[d.draft_id] || {}, conflictsByDraft[d.draft_id] || {}),
        resolved_conflicts: conflictsByDraft[d.draft_id] || {},
        resolve_ambiguous_identity: Boolean(ambigResolvedByDraft[d.draft_id]),
        enroll_for_recovery: enrollMonitoring,
        target_discharge_date: targetIso,
        note: "Batch confirmed via Lumera adaptive PDF workflow",
      }));
      return apiRequest<any>("/api/v1/onboarding/pdf/confirm-batch", {
        method: "POST",
        body: JSON.stringify({ items }),
      });
    },
    onSuccess: (res) => {
      const nextScored: Record<string, any> = { ...scoredByDraft };
      const encs: string[] = [];
      let wkOut = targetDischargeDate;
      (res.succeeded || []).forEach((s: any) => {
        if (s.draft_id) nextScored[s.draft_id] = s;
        const pat = s.patients?.[0];
        if (pat?.encounter_id) encs.push(pat.encounter_id);
        if (pat?.discharge_week_start) wkOut = pat.discharge_week_start;
        if (pat) onEncounterScored?.(pat);
      });
      setScoredByDraft(nextScored);
      if (wkOut && onWeekChange) {
        onWeekChange(wkOut);
      }
      if (encs.length > 0) {
        setLastSyncedInfo({ count: encs.length, week: wkOut, encounters: encs });
      }
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["patients"] });
      qc.invalidateQueries({ queryKey: ["weeks"] });
      qc.invalidateQueries({ queryKey: ["worklists"] });
      qc.invalidateQueries({ queryKey: ["interventions"] });
      qc.invalidateQueries({ queryKey: ["reg-patient-search"] });
      pushToast(
        `Sent ${res.confirmed_count ?? 0} PDF patient(s) directly to Call List (${wkOut})${res.failed_count > 0 ? `, ${res.failed_count} failed` : ""}`,
        res.failed_count > 0 ? "info" : "ok"
      );
    },
    onError: (err: Error) => pushToast(err.message, "error"),
  });

  const handleFilePick = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    setStagedFiles(files);
    extractMut.mutate(files);
  };

  const setFieldEdit = (draftId: string, field: string, value: string) => {
    setEditsByDraft((prev) => ({
      ...prev,
      [draftId]: { ...(prev[draftId] || {}), [field]: value },
    }));
  };

  const resolveConflict = (draftId: string, field: string, value: any) => {
    setConflictsByDraft((prev) => ({
      ...prev,
      [draftId]: { ...(prev[draftId] || {}), [field]: value },
    }));
    setFieldEdit(draftId, field, String(value));
  };

  const downloadStructured = async (draftId: string, fmt: "json" | "csv") => {
    try {
      const token = getStoredToken();
      const resp = await fetch(`/api/v1/onboarding/pdf/drafts/${encodeURIComponent(draftId)}/export.${fmt}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      });
      if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${draftId}_structured.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      pushToast((err as Error).message, "error");
    }
  };

  const readyDraftsForBatch = useMemo(() => {
    return drafts.filter((d) => {
      if (scoredByDraft[d.draft_id]) return false;
      const unresolved = (d.conflicts || []).some((c: any) => !(conflictsByDraft[d.draft_id] || {})[c.field]);
      if (unresolved || d.requires_identity_resolution || d.is_duplicate_encounter) return false;
      const payload = sanitizeConfirmPayload(d, editsByDraft[d.draft_id] || {}, conflictsByDraft[d.draft_id] || {});
      return Boolean(
        payload.admit_date &&
          (payload.discharge_date || (assignToSelectedDate && targetDischargeDate.trim())) &&
          Number.isFinite(payload.age) &&
          payload.age >= 18 &&
          payload.sex &&
          payload.department &&
          payload.primary_dx_code &&
          payload.discharge_disposition
      );
    });
  }, [drafts, scoredByDraft, conflictsByDraft, editsByDraft, assignToSelectedDate, targetDischargeDate]);

  const activeDraftScored = activeDraft ? scoredByDraft[activeDraft.draft_id] : null;
  const activePatScored = activeDraftScored?.patients?.[0] || null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Top Upload & Batch Summary Panel */}
      <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <div>
            <h3 className="panel-title">Review discharge documents</h3>
            <p className="panel-sub" style={{ margin: 0 }}>
              Upload synthetic discharge summaries, lab sheets, surgical notes or prescriptions. Verify the extracted fields against each source page before confirming.
            </p>
          </div>
          {readyDraftsForBatch.length >= 1 && (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={confirmBatchMut.isPending}
              onClick={() => confirmBatchMut.mutate(readyDraftsForBatch)}
            >
              <Layers size={14} />
              <span>
                {confirmBatchMut.isPending
                  ? "Scoring & Syncing to Call List..."
                  : `Confirm ${readyDraftsForBatch.length > 1 ? `All Ready (${readyDraftsForBatch.length})` : "Ready Record"} & Send to Call List`}
              </span>
            </button>
          )}
        </div>

        {/* Step 1: Target Discharge Date selector (mirrors CSV Upload & Sync) */}
        <div
          className="glass-subtle"
          style={{
            padding: "10px 14px",
            display: "flex",
            flexWrap: "wrap",
            gap: 14,
            alignItems: "center",
            justifyContent: "space-between",
          }}
        >
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5 }}>
            <Calendar size={14} style={{ color: "var(--teal-700)" }} />
            <span style={{ fontWeight: 600 }}>Target discharge date</span>
            <input
              type="date"
              className="input mono"
              style={{ width: 165, padding: "4px 8px", fontSize: 12.5 }}
              value={targetDischargeDate}
              onChange={(e) => {
                setDateManuallySet(true);
                setTargetDischargeDate(e.target.value);
              }}
              aria-label="PDF Target Discharge Date"
            />
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 12, color: "var(--ink-secondary)" }}>
            <input
              type="checkbox"
              checked={assignToSelectedDate}
              onChange={(e) => setAssignToSelectedDate(e.target.checked)}
            />
            <span>Use this date for all confirmed records. Clear to keep each PDF’s discharge date.</span>
          </label>
        </div>

        {lastSyncedInfo && (
          <div
            className="glass-accent"
            style={{
              padding: "10px 14px",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 10,
              borderColor: "var(--accent-border)",
            }}
          >
            <div style={{ fontSize: 12.5, display: "flex", alignItems: "center", gap: 8 }}>
              <CheckCircle2 size={16} style={{ color: "var(--moss)" }} />
              <span>
                <strong>{lastSyncedInfo.count} patient(s)</strong> scored by CatBoost and added directly to the{" "}
                <strong className="mono">{lastSyncedInfo.week}</strong> Top-50 Call List ({lastSyncedInfo.encounters.join(", ")}).
              </span>
            </div>
            {onJumpToCallList && isPathAllowedForRole(user?.role, "/call-list") && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => onJumpToCallList(lastSyncedInfo.week)}
              >
                <span>Open Call List ({lastSyncedInfo.week})</span>
                <ArrowRight size={13} />
              </button>
            )}
          </div>
        )}

        <label className={`pdf-target ${extractMut.isPending ? "is-processing" : ""}`} style={{ cursor: extractMut.isPending ? "wait" : "pointer" }}>
          <span
            style={{
              width: 48,
              height: 48,
              borderRadius: 12,
              background: "#eaf3f0",
              color: "#0f5247",
              display: "grid",
              placeItems: "center",
              marginBottom: 12,
            }}
          >
            <Upload size={22} aria-hidden="true" />
          </span>
          <div style={{ fontSize: 15, fontWeight: 650, color: "var(--ink)" }}>
            {extractMut.isPending
              ? `Extracting & categorizing ${stagedFiles.length} PDF document(s)...`
              : "Click or drop synthetic medical PDFs"}
          </div>
          <div style={{ fontSize: 12.5, color: "var(--ink-muted)", marginTop: 4 }}>
            Up to 25 files / 50 MB · Auto-separates multi-patient bundles · Preserves page provenance
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", justifyContent: "center", marginTop: 14 }}>
            {["Multi-Patient PDFs", "Discharge Summaries", "Lab & Rx Sheets", "Zero Fabrication"].map((tag) => (
              <span
                key={tag}
                style={{
                  fontSize: 11,
                  fontWeight: 600,
                  padding: "4px 9px",
                  borderRadius: 6,
                  background: "var(--surface)",
                  border: "1px solid var(--line)",
                  color: "var(--secondary)",
                }}
              >
                {tag}
              </span>
            ))}
          </div>
          <input
            type="file"
            multiple
            accept=".pdf"
            disabled={extractMut.isPending}
            className="pdf-input"
            onChange={(e) => handleFilePick(e.target.files)}
          />
        </label>

        {!batchResult && (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 10, paddingTop: 4 }}>
            {[
              { step: "1", title: "Pick target week", desc: "Matches the Discharge week selector or keeps each PDF's own date." },
              { step: "2", title: "Extract & review", desc: "Inspect parsed diagnoses, labs, meds, and source PDF pages side by side." },
              { step: "3", title: "Sync to Call List", desc: "Scores confirmed records with h3_prod_v1.1.0 and refreshes P1/P2/P3." },
            ].map((it) => (
              <div key={it.step} className="glass-subtle" style={{ padding: "12px 14px", borderRadius: 10, border: "1px solid var(--line)" }}>
                <div className="mono" style={{ fontSize: 10.5, fontWeight: 700, color: "var(--mint)", marginBottom: 4 }}>
                  STEP {it.step}
                </div>
                <div style={{ fontSize: 13, fontWeight: 650, color: "var(--ink)" }}>{it.title}</div>
                <div style={{ fontSize: 11.5, color: "var(--ink-muted)", marginTop: 3, lineHeight: 1.45 }}>{it.desc}</div>
              </div>
            ))}
          </div>
        )}

        {batchResult && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <span className="badge badge-neutral mono">Files: {batchResult.summary?.files_received ?? 0}</span>
            <span className="badge badge-teal mono">Parsed: {batchResult.summary?.documents_parsed ?? 0}</span>
            <span className="badge badge-neutral mono">Patients: {batchResult.summary?.patients_identified ?? 0}</span>
            <span className="badge badge-ok mono">Ready: {batchResult.summary?.records_ready_for_prediction ?? 0}</span>
            {(batchResult.summary?.records_requiring_review ?? 0) > 0 && (
              <span className="badge badge-warn mono">Need Review: {batchResult.summary.records_requiring_review}</span>
            )}
            {(batchResult.summary?.invalid_or_unreadable_documents ?? 0) > 0 && (
              <span className="badge badge-danger mono">Invalid PDFs: {batchResult.summary.invalid_or_unreadable_documents}</span>
            )}
          </div>
        )}

        {batchResult?.failed_documents?.length > 0 && (
          <div className="glass-subtle" style={{ padding: 10, borderColor: "var(--danger)" }}>
            <div style={{ fontSize: 12, fontWeight: 600, color: "var(--danger)", marginBottom: 4 }}>
              Isolated Unreadable / Invalid Documents (valid records still processed):
            </div>
            {batchResult.failed_documents.map((fd: any, idx: number) => (
              <div key={idx} style={{ fontSize: 11.5, color: "var(--soot)" }}>
                <code>{fd.filename}</code>: {fd.error}
              </div>
            ))}
          </div>
        )}

        {/* Clean Extracted Patient Batch Summary Table */}
        {drafts.length >= 1 && (
          <div className="table-wrap" style={{ maxHeight: 260, overflowY: "auto", marginTop: 4 }}>
            <table className="clinical" style={{ fontSize: 12 }}>
              <thead>
                <tr>
                  <th>Patient / Encounter</th>
                  <th>Age · Sex</th>
                  <th>Department</th>
                  <th>Primary ICD-10</th>
                  <th>Meds</th>
                  <th>Target Date</th>
                  <th>ML Risk &amp; Call List Status</th>
                </tr>
              </thead>
              <tbody>
                {drafts.map((d, i) => {
                  const isSelected = activeDraft?.draft_id === d.draft_id;
                  const scored = scoredByDraft[d.draft_id];
                  const pat = scored?.patients?.[0];
                  const ef = d.extracted_fields || {};
                  const eid = editsByDraft[d.draft_id]?.encounter_id || ef.encounter_id || `Patient #${i + 1}`;
                  const effDate =
                    pat?.discharge_date ||
                    (assignToSelectedDate && targetDischargeDate.trim() ? targetDischargeDate.trim() : ef.discharge_date || "Missing");
                  return (
                    <tr
                      key={d.draft_id}
                      style={{
                        cursor: "pointer",
                        background: isSelected ? "var(--accent-soft)" : undefined,
                      }}
                      onClick={() => setSelectedDraftId(d.draft_id)}
                    >
                      <td className="mono" style={{ fontWeight: 600 }}>{eid}</td>
                      <td>
                        {ef.age ?? "—"} · {ef.sex ?? "—"}
                      </td>
                      <td>{editsByDraft[d.draft_id]?.department || ef.department || "—"}</td>
                      <td className="mono">{editsByDraft[d.draft_id]?.primary_dx_code || ef.primary_dx_code || "—"}</td>
                      <td className="num">{ef.n_discharge_medications ?? 0}</td>
                      <td className="mono">{effDate}</td>
                      <td>
                        {pat ? (
                          <span className={`badge ${pat.calibrated_risk_score >= 0.2 ? "badge-danger" : "badge-teal"} mono`}>
                            {((pat.calibrated_risk_score ?? 0) * 100).toFixed(1)}% · Synced ({pat.discharge_week_start})
                          </span>
                        ) : d.validation?.valid_for_confirmation ? (
                          <span className="badge badge-ok">Ready for ML Sync</span>
                        ) : (
                          <span className="badge badge-warn">Needs Review</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Side-by-Side Document Viewer + Adaptive Categorized Review */}
      {activeDraft && (
        <div className="grid-2" style={{ gap: 18, alignItems: "start" }}>
          {/* LEFT: Visual PDF Preview & Source Document Diagnostics */}
          <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
              <h3 className="panel-title" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <Eye size={16} /> Source PDF Inspection
              </h3>
              <div style={{ display: "flex", gap: 6 }}>
                <button type="button" className="btn btn-sm" onClick={() => downloadStructured(activeDraft.draft_id, "json")}>
                  <Download size={12} /> JSON
                </button>
                <button type="button" className="btn btn-sm" onClick={() => downloadStructured(activeDraft.draft_id, "csv")}>
                  <Download size={12} /> CSV
                </button>
              </div>
            </div>

            {/* File switch pills when a patient has multiple PDFs */}
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {(activeDraft.documents || []).map((doc: any) => (
                <button
                  key={doc.document_id}
                  type="button"
                  className={`btn btn-sm ${selectedDocId === doc.document_id ? "btn-primary" : ""}`}
                  onClick={() => setSelectedDocId(doc.document_id)}
                >
                  <FileText size={12} />
                  <span className="mono">{doc.filename}</span>
                  <span style={{ opacity: 0.75 }}>({doc.page_count}p)</span>
                </button>
              ))}
            </div>

            {activeDraft.validation?.warnings?.length > 0 && (
              <div className="glass-subtle" style={{ padding: 10, fontSize: 11.5 }}>
                <div style={{ fontWeight: 600, marginBottom: 4, display: "flex", alignItems: "center", gap: 6, color: "var(--warn)" }}>
                  <AlertTriangle size={13} /> Extraction &amp; Security Notices
                </div>
                <ul style={{ margin: 0, paddingLeft: 16 }}>
                  {activeDraft.validation.warnings.slice(0, 6).map((w: string, i: number) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              </div>
            )}

            {pdfPreviewUrl ? (
              <iframe
                title="Uploaded PDF Source Preview"
                src={pdfPreviewUrl}
                style={{
                  width: "100%",
                  height: 560,
                  border: "1px solid var(--hairline)",
                  borderRadius: 12,
                  background: "var(--surface)",
                }}
              />
            ) : (
              <div
                className="glass-subtle"
                style={{ padding: 28, textAlign: "center", color: "var(--ink-muted)", fontSize: 12.5, minHeight: 220, display: "flex", alignItems: "center", justifyContent: "center" }}
              >
                {previewNote || "Select a document above to preview PDF pages side by side."}
              </div>
            )}
          </div>

          {/* RIGHT: Adaptive Profile, Conflicts, Categorized Sections & ML Confirmation */}
          <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {/* Adaptive Disease/Procedure Profile Banner */}
            <div className="glass-accent" style={{ padding: 12 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <span className="badge badge-teal">{activeDraft.adaptive_profile?.profile_label || "Clinical Focus"}</span>
                <span className="mono" style={{ fontSize: 10, color: "var(--ink-muted)" }}>
                  Draft {activeDraft.draft_id}
                </span>
              </div>
              <div style={{ fontSize: 12, color: "var(--soot)", marginTop: 6 }}>
                {activeDraft.adaptive_profile?.description}
              </div>
              {activeDraft.adaptive_profile?.active_domains?.length > 0 && (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
                  {activeDraft.adaptive_profile.active_domains.map((dom: any) => (
                    <span key={dom.domain} className="badge badge-neutral" style={{ fontSize: 10 }}>
                      {dom.label}: {dom.evidence_basis}
                    </span>
                  ))}
                </div>
              )}
            </div>

            {/* Scored Result Banner after confirmation */}
            {activePatScored && (
              <div className="glass-accent" style={{ padding: 14, borderColor: "var(--accent-border)" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                  <span style={{ fontSize: 13.5, fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
                    <CheckCircle2 size={16} style={{ color: "var(--moss)" }} /> Registered &amp; Scored by {activePatScored.model_version}
                  </span>
                  <span className="badge badge-teal mono">
                    {((activePatScored.calibrated_risk_score ?? 0) * 100).toFixed(1)}% · {activePatScored.risk_band}
                  </span>
                </div>
                <div style={{ fontSize: 12, marginTop: 6, color: "var(--soot)" }}>
                  Encounter <strong>{activePatScored.encounter_id}</strong> ({activePatScored.department} · {activePatScored.primary_dx_norm}) added to week{" "}
                  <code>{activePatScored.discharge_week_start}</code> and Top-50 ranking.
                </div>
                {activeDraftScored.manual_corrections?.length > 0 && (
                  <div style={{ fontSize: 11, color: "var(--ink-muted)", marginTop: 4 }}>
                    Audit logged {activeDraftScored.manual_corrections.length} manual correction(s).
                  </div>
                )}
                {onJumpToEnrollment && (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    style={{ marginTop: 8 }}
                    onClick={() => onJumpToEnrollment(activePatScored.encounter_id)}
                  >
                    <QrCode size={13} /> Issue Android Enrollment Code
                  </button>
                )}
              </div>
            )}

            {/* Multi-patient Identity Ambiguity Blocker + 1-Click Split */}
            {activeDraft.requires_identity_resolution && (
              <div className="glass-subtle" style={{ padding: 12, borderColor: "var(--accent-border)" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                  <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--danger)", display: "flex", alignItems: "center", gap: 6 }}>
                    <ShieldAlert size={15} /> Multi-Patient PDF Detected
                  </div>
                  {activeDraft.documents?.some((d: any) => (d.page_count || 1) > 1) && (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={splitDraftMut.isPending}
                      onClick={() => splitDraftMut.mutate(activeDraft.draft_id)}
                    >
                      <Scissors size={13} />
                      <span>
                        {splitDraftMut.isPending
                          ? "Separating Patient Pages..."
                          : "Separate Into Individual Patient Records"}
                      </span>
                    </button>
                  )}
                </div>
                <div style={{ fontSize: 11.5, marginTop: 4 }}>
                  Multiple patient/encounter identifiers were found across pages. Click <strong>Separate Into Individual Patient Records</strong> above to split safely without mixing patient data, or verify which single patient applies:
                </div>
                <ul style={{ margin: "6px 0", paddingLeft: 16, fontSize: 11 }}>
                  {(activeDraft.ambiguous_identities || []).slice(0, 12).map((idItem: any, idx: number) => (
                    <li key={idx}>
                      <code>{idItem.field}</code> = <strong>{idItem.value}</strong> ({idItem.filename} p.{idItem.page_number})
                    </li>
                  ))}
                </ul>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, marginTop: 6 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(ambigResolvedByDraft[activeDraft.draft_id])}
                    onChange={(e) =>
                      setAmbigResolvedByDraft((prev) => ({ ...prev, [activeDraft.draft_id]: e.target.checked }))
                    }
                  />
                  <span>I have separated/verified the intended synthetic patient identity above.</span>
                </label>
              </div>
            )}

            {/* Cross-Document Conflicts */}
            {activeDraft.conflicts?.length > 0 && (
              <div className="glass-subtle" style={{ padding: 12, borderColor: "var(--warn)" }}>
                <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--warn)", marginBottom: 6 }}>
                  Resolve Cross-Document Value Conflicts
                </div>
                {activeDraft.conflicts.map((conf: any) => {
                  const chosen = conflictsByDraft[activeDraft.draft_id]?.[conf.field];
                  return (
                    <div key={conf.field} style={{ marginBottom: 8 }}>
                      <div style={{ fontSize: 12, fontWeight: 600 }}>
                        <code>{conf.field}</code> — {chosen !== undefined ? `Selected: ${chosen}` : "Selection required"}
                      </div>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
                        {(conf.candidates || []).map((cand: any, idx: number) => (
                          <button
                            key={idx}
                            type="button"
                            className={`btn btn-sm ${chosen === cand.value ? "btn-primary" : ""}`}
                            onClick={() => resolveConflict(activeDraft.draft_id, conf.field, cand.value)}
                          >
                            Use {String(cand.value)} ({cand.filename} p.{cand.page_number})
                          </button>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Disease-Aware Categorized Sections */}
            <div style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 540, overflowY: "auto", paddingRight: 4 }}>
              {(activeDraft.categorized_sections || []).map((sec: any) => {
                const isCollapsed = collapsedSections[`${activeDraft.draft_id}:${sec.section_id}`] ?? (!sec.has_evidence && sec.section_id === "surgical_and_procedural");
                return (
                  <div key={sec.section_id} className="glass-subtle" style={{ padding: 10 }}>
                    <button
                      type="button"
                      onClick={() =>
                        setCollapsedSections((prev) => ({
                          ...prev,
                          [`${activeDraft.draft_id}:${sec.section_id}`]: !isCollapsed,
                        }))
                      }
                      style={{
                        width: "100%",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        background: "transparent",
                        border: "none",
                        padding: 0,
                        cursor: "pointer",
                        color: "var(--ink)",
                      }}
                    >
                      <span style={{ fontSize: 12.5, fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
                        {isCollapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
                        {sec.title}
                      </span>
                      <span className={`badge mono ${sec.has_evidence ? "badge-teal" : "badge-neutral"}`} style={{ fontSize: 9.5 }}>
                        {sec.has_evidence ? "DOCUMENTED" : "NO RECORD"}
                      </span>
                    </button>

                    {!isCollapsed && (
                      <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 8 }}>
                        {sec.fields?.length > 0 && (
                          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(195px, 1fr))", gap: 8 }}>
                            {sec.fields.map((fld: any) => {
                              const editedVal = editsByDraft[activeDraft.draft_id]?.[fld.field];
                              const displayVal = editedVal !== undefined ? editedVal : fld.value !== null && fld.value !== undefined ? String(fld.value) : "";
                              const isCorrected = editedVal !== undefined && editedVal !== String(fld.value ?? "");
                              const statusLabel = isCorrected ? "CORRECTED" : fld.status;
                              const isMandatoryMissing = MANDATORY_FIELDS.has(fld.field) && !displayVal.trim();
                              return (
                                <div
                                  key={fld.field}
                                  style={{
                                    background: "var(--raised)",
                                    border: `1px solid ${isMandatoryMissing ? "var(--danger)" : "var(--hairline)"}`,
                                    borderRadius: 8,
                                    padding: 8,
                                  }}
                                >
                                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 4, marginBottom: 4 }}>
                                    <span style={{ fontSize: 11, fontWeight: 600 }}>
                                      {fld.label}
                                      {MANDATORY_FIELDS.has(fld.field) ? " *" : ""}
                                    </span>
                                    <span
                                      className={`badge mono ${
                                        statusLabel === "EXTRACTED" || statusLabel === "DERIVED"
                                          ? "badge-teal"
                                          : statusLabel === "CORRECTED"
                                          ? "badge-neutral"
                                          : "badge-warn"
                                      }`}
                                      style={{ fontSize: 8.5 }}
                                    >
                                      {statusLabel}
                                    </span>
                                  </div>
                                  <input
                                    className="input"
                                    style={{ padding: "5px 7px", fontSize: 12 }}
                                    value={displayVal}
                                    placeholder={MANDATORY_FIELDS.has(fld.field) ? "Required — enter value" : "Not documented"}
                                    disabled={Boolean(activePatScored)}
                                    onChange={(e) => setFieldEdit(activeDraft.draft_id, fld.field, e.target.value)}
                                  />
                                  <div className="mono" style={{ fontSize: 9, color: "var(--ink-muted)", marginTop: 3 }}>
                                    {fld.source_filename
                                      ? `${fld.source_filename}${fld.page_number ? ` · p.${fld.page_number}` : ""}${
                                          fld.raw_unit && fld.unit && fld.raw_unit !== fld.unit
                                            ? ` · ${fld.raw_value} ${fld.raw_unit} → ${fld.unit}`
                                            : fld.unit
                                            ? ` · ${fld.unit}`
                                            : ""
                                        }`
                                      : "No source text extracted"}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}

                        {sec.operation_date && (
                          <div style={{ fontSize: 11.5 }}>
                            <strong>Operation Date:</strong> <code>{sec.operation_date}</code>
                          </div>
                        )}
                        {sec.postoperative_observations?.length > 0 && (
                          <div style={{ fontSize: 11.5 }}>
                            <strong>Post-Operative Observations:</strong>
                            <ul style={{ margin: "2px 0 0 16px" }}>
                              {sec.postoperative_observations.map((obs: string, i: number) => (
                                <li key={i}>{obs}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                        {sec.documented_complications?.length > 0 && (
                          <div style={{ fontSize: 11.5, color: "var(--danger)" }}>
                            <strong>Documented Complications:</strong> {sec.documented_complications.join("; ")}
                          </div>
                        )}
                        {sec.medications?.length > 0 && (
                          <div style={{ fontSize: 11.5 }}>
                            <strong>Documented Medications ({sec.medications.length}):</strong>
                            <ul style={{ margin: "2px 0 0 16px" }}>
                              {sec.medications.slice(0, 12).map((m: any, i: number) => (
                                <li key={i}>
                                  {m.name} {m.instructions ? `— ${m.instructions}` : ""}{" "}
                                  <span className="mono" style={{ fontSize: 9.5, color: "var(--ink-muted)" }}>
                                    ({m.source_filename} p.{m.page_number})
                                  </span>
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                        {sec.followup_instructions?.length > 0 && (
                          <div style={{ fontSize: 11.5 }}>
                            <strong>Follow-Up Details:</strong> {sec.followup_instructions.join(" · ")}
                          </div>
                        )}
                        {sec.discharge_instructions?.length > 0 && (
                          <div style={{ fontSize: 11.5 }}>
                            <strong>Discharge Instructions:</strong> {sec.discharge_instructions.join(" ")}
                          </div>
                        )}
                        {sec.notes?.length > 0 && (
                          <div style={{ fontSize: 11, color: "var(--ink-muted)" }}>{sec.notes.join(" · ")}</div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            {!activePatScored && (
              <>
                <div style={{ display: "flex", flexDirection: "column", gap: 6, paddingTop: 4 }}>
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={Boolean(identityConfirmedByDraft[activeDraft.draft_id])}
                      onChange={(e) =>
                        setIdentityConfirmedByDraft((prev) => ({ ...prev, [activeDraft.draft_id]: e.target.checked }))
                      }
                    />
                    <span>I confirm this synthetic patient record and all extracted/corrected ML inputs.</span>
                  </label>
                  <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12 }}>
                    <input
                      type="checkbox"
                      checked={enrollMonitoring}
                      onChange={(e) => setEnrollMonitoring(e.target.checked)}
                    />
                    <span>Generate optional post-discharge wearable enrollment invitation on confirmation.</span>
                  </label>
                </div>

                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={confirmSingleMut.isPending}
                  onClick={() => {
                    const payload = sanitizeConfirmPayload(
                      activeDraft,
                      editsByDraft[activeDraft.draft_id] || {},
                      conflictsByDraft[activeDraft.draft_id] || {}
                    );
                    const missingMand = Array.from(MANDATORY_FIELDS).filter((f) => {
                      const val = (payload as Record<string, any>)[f];
                      return val === null || val === undefined || String(val).trim() === "" || (f === "age" && !Number.isFinite(Number(val)));
                    });
                    if (missingMand.length > 0) {
                      pushToast(`Complete mandatory fields before prediction: ${missingMand.join(", ")}`, "error");
                      return;
                    }
                    if (!identityConfirmedByDraft[activeDraft.draft_id]) {
                      pushToast("Confirm synthetic patient verification before scoring.", "error");
                      return;
                    }
                    confirmSingleMut.mutate(activeDraft);
                  }}
                >
                  <Sparkles size={14} />
                  <span>
                    {confirmSingleMut.isPending
                      ? "Validating & Scoring..."
                      : "Confirm Verified Record & Run CatBoost h3_prod_v1.1.0"}
                  </span>
                </button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
