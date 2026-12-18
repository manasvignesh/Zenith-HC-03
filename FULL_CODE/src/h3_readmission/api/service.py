"""Core application service orchestrating ML inference, CDS, persistence, and reporting."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import shap

from h3_readmission.ai_analysis import synthesize_clinical_explanation
from h3_readmission.api.storage import INTERVENTION_TRANSITIONS, CareAppDB, ConflictError
from h3_readmission.call_list import export_monday_morning_call_list
from h3_readmission.cds_config import load_cds_config
from h3_readmission.config import ProjectPaths, get_paths
from h3_readmission.engine import REQUIRED_INPUT_COLS, ProductionReadmissionEngine
from h3_readmission.impact_and_fairness import estimate_scenario_impact
from h3_readmission.patient_intelligence import (
    PatientIntelligenceRecord,
    _humanize_feature,
    build_patient_intelligence_batch,
    classify_clinical_risk_category,
)
from h3_readmission.prioritization import build_operational_weekly_call_list, select_official_top_k_encounters

TRAINING_OUTCOME = """
    o.observed_readmitted_30d IS NOT NULL
    AND date(e.discharge_date, '+30 days') <= date('now')
    AND date(o.recorded_at) >= date(e.discharge_date)
    AND (o.observed_readmitted_30d = 1 OR date(o.recorded_at) >= date(e.discharge_date, '+30 days'))
"""

# Operational display categories (NOT clinically validated diagnostic thresholds)
OPERATIONAL_RISK_BANDS = {
    "high": (0.20, 1.01),
    "moderate": (0.10, 0.20),
    "low": (0.0, 0.10),
}


class H3ApplicationService:
    """Reusable application service backing the FastAPI v1 endpoints."""

    def __init__(self, paths: ProjectPaths | None = None, db_path: Path | None = None) -> None:
        self.paths = paths or get_paths()
        self.db_path = db_path or (self.paths.full_code_root / "data" / "h3_app.db")
        self.db = CareAppDB(self.db_path)
        self.cfg: dict[str, Any] = {}
        self.engine: ProductionReadmissionEngine | None = None
        self.raw_test_df: pd.DataFrame | None = None
        self.feat_test_df: pd.DataFrame | None = None
        self.startup_stats: dict[str, Any] = {}
        self.ready: bool = False

    def initialize(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        # 1. Validate official datasets & paths
        for p_req, label in [(self.paths.test_csv, "test.csv"), (self.paths.icd10_csv, "icd10_reference.csv")]:
            if not p_req.exists():
                raise FileNotFoundError(f"Required dataset missing: {label} at {p_req}")

        prod_dir = self.paths.project_root / "models" / "production"
        if not (prod_dir / "production_model.joblib").exists() or not (prod_dir / "manifest.json").exists():
            raise FileNotFoundError(
                f"Production model artifact missing under {prod_dir}. "
                "Reconstruct via: python -m h3_readmission.phase2_finalize"
            )

        # 2. Load production model (verifies SHA-256 checksum) & CDS config
        self.engine = ProductionReadmissionEngine.load(prod_dir, icd10_csv=self.paths.icd10_csv)
        self.cfg = load_cds_config()
        self.raw_test_df = pd.read_csv(self.paths.test_csv, dtype={"encounter_id": str, "patient_id": str})
        missing_cols = [c for c in REQUIRED_INPUT_COLS if c not in self.raw_test_df.columns]
        if missing_cols:
            raise ValueError(f"test.csv missing required schema columns: {missing_cols}")

        # Prepare features in memory (fast, ~1.5s) for lazy SHAP & ad-hoc queries
        self.feat_test_df, _ = self.engine.validate_and_prepare(self.raw_test_df)

        # 3. Check cache validity: model_sha256 + config_version
        model_sha = self.engine.manifest.get("artifact_sha256", "")
        cfg_ver = str(self.cfg.get("version", "1.0.0"))
        cache_key = f"{model_sha}:{cfg_ver}"
        cached_key = self.db.get_meta("index_cache_key")

        warm_start = cached_key == cache_key and self._count_official_indexed() == len(self.raw_test_df)
        if not warm_start:
            self._rebuild_index_and_interventions(cache_key)
        else:
            with self.db._connect() as conn:
                if int(conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]) == 0:
                    self._sync_patients_table(conn)
                    conn.commit()

        self.ready = True
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self.startup_stats = {
            "ready": True,
            "warm_start": warm_start,
            "startup_ms": dt_ms,
            "model_version": self.engine.version,
            "config_version": cfg_ver,
            "indexed_encounters": self._count_indexed(),
        }
        return self.startup_stats

    def _count_indexed(self) -> int:
        with self.db._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM encounters_index").fetchone()[0])

    def _count_official_indexed(self) -> int:
        with self.db._connect() as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM encounters_index WHERE COALESCE(source_pathway, 'official_test_dataset') = 'official_test_dataset'"
                ).fetchone()[0]
            )

    def _rebuild_index_and_interventions(self, cache_key: str) -> None:
        assert self.engine is not None and self.raw_test_df is not None
        records, _, _ = build_patient_intelligence_batch(
            self.engine, self.raw_test_df, cfg=self.cfg, harmonize_duplicates=True, compute_shap=True
        )
        ts = datetime.now(timezone.utc).isoformat()
        model_sha = self.engine.manifest.get("artifact_sha256", "")
        with self.db._connect() as conn:
            conn.execute("DELETE FROM encounters_index WHERE COALESCE(source_pathway, 'official_test_dataset') = 'official_test_dataset'")
            enc_rows = []
            int_rows = []
            shap_rows = []
            for r in records:
                contrib_block = r.explanations["model_associated_risk_contributors"]
                shap_rows.append((
                    r.encounter_id,
                    model_sha,
                    json.dumps({
                        "risk_increasing": contrib_block["risk_increasing"],
                        "protective": contrib_block["protective"],
                    }),
                ))
                prim_cat = r.interventions[0]["category"] if r.interventions else "Nurse outreach"
                enc_rows.append((
                    r.encounter_id, r.patient_id, r.inferred_attributes["entity_patient_id"],
                    r.admit_date, r.discharge_date, r.discharge_week_start,
                    r.source_observations["age"], r.source_observations["sex"], r.source_observations["payer_type"],
                    self._raw_val(r.encounter_id, "admission_type"),
                    self._raw_val(r.encounter_id, "department"),
                    r.source_observations["primary_dx_code_raw"],
                    r.cleaned_values["primary_dx_norm"], r.cleaned_values["primary_dx_cat3"], r.cleaned_values["primary_dx_chapter"],
                    self._raw_val(r.encounter_id, "discharge_disposition"),
                    r.cleaned_values["followup_scheduled_clean"],
                    r.cleaned_values["n_discharge_medications"], r.cleaned_values["prior_admissions_6m"], r.cleaned_values["prior_admissions_12m"],
                    r.inferred_attributes["duplicate_confidence"],
                    r.model_predictions["raw_risk_score"], r.model_predictions["calibrated_unharmonized_score"],
                    r.model_predictions["calibrated_risk_score"], r.model_predictions["harmonization_delta"],
                    1 if r.safety["requires_clinician_escalation"] else 0,
                    prim_cat, r.model_predictions["model_version"], json.dumps(r.to_dict()),
                    "official_test_dataset", ts, None,
                ))
                for idx_rec, iv in enumerate(r.interventions):
                    rec_id = f"{r.encounter_id}:{iv['rule_id']}:{idx_rec}"
                    status = "deferred" if iv.get("deferred_reason") else "pending_review"
                    int_rows.append((
                        rec_id, r.encounter_id, r.inferred_attributes["entity_patient_id"], r.discharge_week_start,
                        iv["rule_id"], iv["rule_version"], iv["category"], 1 if iv["is_primary"] else 0,
                        iv["responsible_role"], None, status, iv["reason"],
                        json.dumps(iv["triggering_facts"]), json.dumps(iv["missing_info"]),
                        iv["evidence_source"], iv["limitations"], iv.get("deferred_reason"), "", 1, 1, ts,
                    ))
            conn.executemany(
                """
                INSERT OR REPLACE INTO encounters_index(
                    encounter_id, patient_id, entity_patient_id, admit_date, discharge_date, discharge_week_start,
                    age, sex, payer_type, admission_type, department, primary_dx_code_raw, primary_dx_norm,
                    primary_dx_cat3, primary_dx_chapter, discharge_disposition, followup_scheduled_clean,
                    n_discharge_medications, prior_admissions_6m, prior_admissions_12m, duplicate_confidence,
                    raw_risk_score, calibrated_unharmonized_score, calibrated_risk_score, harmonization_delta,
                    requires_escalation, primary_intervention, model_version, record_json,
                    source_pathway, prediction_timestamp, onboarding_batch_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                enc_rows,
            )
            conn.executemany(
                """
                INSERT OR IGNORE INTO interventions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                int_rows,
            )
            conn.executemany(
                """
                INSERT OR REPLACE INTO shap_cache(encounter_id, model_sha256, shap_json) VALUES (?, ?, ?)
                """,
                shap_rows,
            )
            self._sync_patients_table(conn)
            conn.commit()
        self.db.set_meta("index_cache_key", cache_key)

    def _sync_patients_table(self, conn: Any, entity_ids: list[str] | None = None) -> None:
        """Keep normalized patients registry table synced with 1-to-many encounters_index."""
        ts = datetime.now(timezone.utc).isoformat()
        where_clause = ""
        params: list[Any] = []
        if entity_ids:
            placeholders = ",".join("?" for _ in entity_ids)
            where_clause = f"WHERE e.entity_patient_id IN ({placeholders})"
            params.extend(entity_ids)
        conn.execute(
            f"""
            INSERT INTO patients(
                entity_patient_id, patient_id, sex, latest_age, payer_type,
                latest_encounter_id, encounter_count, created_at, updated_at
            )
            SELECT
                e.entity_patient_id,
                MAX(e.patient_id),
                MAX(e.sex),
                MAX(e.age),
                MAX(e.payer_type),
                (SELECT e2.encounter_id FROM encounters_index e2
                 WHERE e2.entity_patient_id = e.entity_patient_id
                 ORDER BY e2.discharge_date DESC, e2.encounter_id DESC LIMIT 1),
                COUNT(*),
                ?,
                ?
            FROM encounters_index e
            {where_clause}
            GROUP BY e.entity_patient_id
            ON CONFLICT(entity_patient_id) DO UPDATE SET
                patient_id = excluded.patient_id,
                sex = excluded.sex,
                latest_age = excluded.latest_age,
                payer_type = excluded.payer_type,
                latest_encounter_id = excluded.latest_encounter_id,
                encounter_count = excluded.encounter_count,
                updated_at = excluded.updated_at
            """,
            [ts, ts, *params],
        )

    def query_patient_registry(self, search: str | None = None, page: int = 1, page_size: int = 25) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if search and search.strip():
            q = f"%{search.strip()}%"
            clauses.append("(entity_patient_id LIKE ? OR patient_id LIKE ? OR latest_encounter_id LIKE ?)")
            params.extend([q, q, q])
        where_sql = " AND ".join(clauses)
        offset = (page - 1) * page_size
        with self.db._connect() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM patients WHERE {where_sql}", params).fetchone()[0])
            rows = conn.execute(
                f"""
                SELECT * FROM patients
                WHERE {where_sql}
                ORDER BY updated_at DESC, encounter_count DESC, entity_patient_id ASC
                LIMIT ? OFFSET ?
                """,
                [*params, page_size, offset],
            ).fetchall()
        return {"page": page, "page_size": page_size, "total": total, "items": [dict(r) for r in rows]}

    def get_patient_encounters(self, entity_patient_id: str) -> dict[str, Any]:
        with self.db._connect() as conn:
            pat = conn.execute("SELECT * FROM patients WHERE entity_patient_id = ?", (entity_patient_id,)).fetchone()
            encs = conn.execute(
                """
                SELECT encounter_id, patient_id, entity_patient_id, admit_date, discharge_date,
                       discharge_week_start, department, primary_dx_norm, calibrated_risk_score,
                       requires_escalation, primary_intervention, duplicate_confidence,
                       model_version, COALESCE(source_pathway, 'official_test_dataset') AS source_pathway,
                       prediction_timestamp
                FROM encounters_index
                WHERE entity_patient_id = ?
                ORDER BY discharge_date DESC, encounter_id DESC
                """,
                (entity_patient_id,),
            ).fetchall()
            if not pat and not encs:
                raise KeyError(f"Patient '{entity_patient_id}' not found.")
            docs = conn.execute(
                """
                SELECT document_id, draft_id, encounter_id, document_type, filename, page_count,
                       content_sha256, has_text_layer, status, uploaded_by, uploaded_at, confirmed_at
                FROM uploaded_documents
                WHERE entity_patient_id = ?
                ORDER BY uploaded_at DESC
                """,
                (entity_patient_id,),
            ).fetchall()
            enrs = conn.execute(
                """
                SELECT enrollment_id, encounter_id, discharge_week_start, status, consent_granted,
                       code_expires_at, code_redeemed_at, created_at, updated_at
                FROM monitoring_enrollments
                WHERE entity_patient_id = ?
                ORDER BY created_at DESC
                """,
                (entity_patient_id,),
            ).fetchall()
        return {
            "patient": dict(pat) if pat else {"entity_patient_id": entity_patient_id, "encounter_count": len(encs)},
            "encounters": [dict(r) for r in encs],
            "documents": [dict(d) for d in docs],
            "enrollments": [dict(e) for e in enrs],
        }

    def list_encounter_documents(self, encounter_id: str) -> dict[str, Any]:
        with self.db._connect() as conn:
            exists = conn.execute("SELECT 1 FROM encounters_index WHERE encounter_id = ?", (encounter_id,)).fetchone()
            if not exists:
                raise KeyError(f"Encounter not found: {encounter_id}")
            docs = conn.execute(
                """
                SELECT document_id, draft_id, encounter_id, entity_patient_id, document_type, filename,
                       content_sha256, byte_size, page_count, has_text_layer, status, warnings_json,
                       uploaded_by, uploaded_role, uploaded_at, confirmed_by, confirmed_at
                FROM uploaded_documents
                WHERE encounter_id = ?
                ORDER BY uploaded_at DESC
                """,
                (encounter_id,),
            ).fetchall()
            ext = conn.execute(
                "SELECT * FROM document_extractions WHERE encounter_id = ? ORDER BY created_at DESC LIMIT 1",
                (encounter_id,),
            ).fetchone()
        items = []
        for d in docs:
            dd = dict(d)
            dd["warnings"] = json.loads(dd.pop("warnings_json") or "[]")
            dd["has_text_layer"] = bool(dd["has_text_layer"])
            items.append(dd)
        extraction_summary = None
        if ext:
            extraction_summary = {
                "draft_id": ext["draft_id"],
                "status": ext["status"],
                "field_provenance": json.loads(ext["field_provenance_json"] or "{}"),
                "conflicts": json.loads(ext["conflicts_json"] or "[]"),
                "confirmed_by": ext["confirmed_by"],
                "confirmed_at": ext["confirmed_at"],
            }
        return {"encounter_id": encounter_id, "documents": items, "extraction": extraction_summary}

    def _raw_val(self, encounter_id: str, col: str) -> str:
        assert self.feat_test_df is not None
        # Fast lookup via cached dict if needed; build once lazily
        if not hasattr(self, "_raw_lookup"):
            self._raw_lookup = self.feat_test_df.set_index("encounter_id")[["admission_type", "department", "discharge_disposition"]].to_dict("index")
        return str(self._raw_lookup[encounter_id][col])

    # ---------------------------- Dashboard & Weeks ----------------------------
    def list_weeks(self) -> list[dict[str, Any]]:
        with self.db._connect() as conn:
            rows = conn.execute("""
                SELECT discharge_week_start AS week,
                       COUNT(*) AS n_encounters,
                       COUNT(DISTINCT entity_patient_id) AS n_unique_entities,
                       SUM(requires_escalation) AS n_escalations,
                       ROUND(AVG(calibrated_risk_score), 4) AS mean_calibrated_risk
                FROM encounters_index
                GROUP BY discharge_week_start
                ORDER BY discharge_week_start ASC
            """).fetchall()
        return [dict(r) for r in rows]

    def get_dashboard(self, discharge_week_start: str | None = None) -> dict[str, Any]:
        weeks = self.list_weeks()
        sel_week = discharge_week_start or (weeks[-1]["week"] if weeks else None)
        cap = int(self.cfg["prioritization"]["default_weekly_capacity"])
        with self.db._connect() as conn:
            tot_enc = int(conn.execute("SELECT COUNT(*) FROM encounters_index").fetchone()[0])
            tot_ent = int(conn.execute("SELECT COUNT(DISTINCT entity_patient_id) FROM encounters_index").fetchone()[0])
            wk_row = conn.execute(
                "SELECT COUNT(*) AS n_enc, COUNT(DISTINCT entity_patient_id) AS n_ent FROM encounters_index WHERE discharge_week_start = ?",
                (sel_week,),
            ).fetchone()
            wl = conn.execute(
                "SELECT * FROM worklists WHERE discharge_week_start = ? AND mode = 'operational' ORDER BY created_at DESC LIMIT 1",
                (sel_week,),
            ).fetchone()
            int_stats = conn.execute("""
                SELECT status, COUNT(*) AS cnt FROM interventions
                WHERE discharge_week_start = ?
                GROUP BY status
            """, (sel_week,)).fetchall()
            esc_pending = int(conn.execute(
                "SELECT COUNT(*) FROM encounters_index WHERE discharge_week_start = ? AND requires_escalation = 1",
                (sel_week,),
            ).fetchone()[0])
            case_stats = conn.execute("""
                SELECT status, COUNT(*) AS cnt FROM care_cases WHERE discharge_week_start = ? GROUP BY status
            """, (sel_week,)).fetchall()
            int_dist_rows = conn.execute("""
                SELECT primary_intervention AS category, COUNT(*) AS cnt FROM encounters_index
                WHERE discharge_week_start = ? GROUP BY primary_intervention ORDER BY cnt DESC
            """, (sel_week,)).fetchall()
            risk_bins_rows = conn.execute("""
                SELECT CASE
                    WHEN calibrated_risk_score < 0.05 THEN '0-5%'
                    WHEN calibrated_risk_score < 0.10 THEN '5-10%'
                    WHEN calibrated_risk_score < 0.20 THEN '10-20%'
                    WHEN calibrated_risk_score < 0.35 THEN '20-35%'
                    ELSE '35%+' END AS bin,
                    COUNT(*) AS cnt
                FROM encounters_index WHERE discharge_week_start = ?
                GROUP BY bin
                ORDER BY MIN(calibrated_risk_score) ASC
            """, (sel_week,)).fetchall()

        int_map = {r["status"]: int(r["cnt"]) for r in int_stats}
        case_map = {r["status"]: int(r["cnt"]) for r in case_stats}
        selected_count = 0
        expected_readm_selected = 0.0
        staff_workload: dict[str, Any] = {}
        if wl:
            payload = json.loads(wl["payload_json"])
            selected_count = len(payload["selected"])
            expected_readm_selected = round(sum(s["calibrated_risk_score"] for s in payload["selected"]), 3)
            staff_workload = payload["staff_workload"]
        else:
            # Preview top-K sum from index without creating persistent worklist
            with self.db._connect() as conn:
                top_r = conn.execute(
                    "SELECT MAX(calibrated_risk_score) AS r FROM encounters_index WHERE discharge_week_start = ? GROUP BY entity_patient_id ORDER BY r DESC LIMIT ?",
                    (sel_week, cap),
                ).fetchall()
                selected_count = len(top_r)
                expected_readm_selected = round(sum(float(x["r"]) for x in top_r), 3)

        mod = self.cfg["impact_scenarios"]["moderate"]
        est_averted_mod = round(expected_readm_selected * mod["contact_success_prob"] * mod["relative_risk_reduction"], 3)

        return {
            "total_discharge_encounters": tot_enc,
            "unique_inferred_entities": tot_ent,
            "selected_week": sel_week,
            "weekly_patient_volume": int(wk_row["n_ent"]) if wk_row else 0,
            "weekly_encounter_volume": int(wk_row["n_enc"]) if wk_row else 0,
            "weekly_outreach_capacity": cap,
            "selected_patient_count": selected_count,
            "remaining_capacity": max(0, cap - selected_count),
            "pending_review_interventions": int_map.get("pending_review", 0),
            "approved_interventions": int_map.get("approved", 0),
            "assigned_interventions": int_map.get("assigned", 0) + int_map.get("reassigned", 0),
            "deferred_interventions": int_map.get("deferred", 0),
            "simulated_contact_attempts": int_map.get("contact_attempted", 0) + case_map.get("contact_attempted", 0),
            "completed_simulated_interventions": int_map.get("completed", 0),
            "pending_escalations": esc_pending,
            "staff_workload": staff_workload,
            "intervention_distribution": [dict(r) for r in int_dist_rows],
            "risk_distribution": [dict(r) for r in risk_bins_rows],
            "workflow_status_distribution": [{"status": k, "count": v} for k, v in int_map.items()],
            "expected_readmissions_among_selected_predicted": expected_readm_selected,
            "scenario_moderate_readmissions_averted_estimate": est_averted_mod,
            "data_distinction_notice": "Probabilities are calibrated model predictions; workflow/contact counts are simulated prototype actions; test outcomes are unobserved.",
        }

    # ---------------------------- Patient Management ----------------------------
    def query_patients(
        self,
        page: int = 1,
        page_size: int = 25,
        search: str | None = None,
        week: str | None = None,
        department: str | None = None,
        min_risk: float | None = None,
        max_risk: float | None = None,
        risk_band: str | None = None,
        intervention_type: str | None = None,
        review_status: str | None = None,
        assigned_staff: str | None = None,
        sort_desc: bool = True,
    ) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if search:
            like = f"%{search.strip()}%"
            clauses.append("(e.encounter_id LIKE ? OR e.patient_id LIKE ? OR e.entity_patient_id LIKE ?)")
            params.extend([like, like, like])
        if week:
            clauses.append("e.discharge_week_start = ?")
            params.append(week)
        if department:
            clauses.append("e.department = ?")
            params.append(department)
        if min_risk is not None:
            clauses.append("e.calibrated_risk_score >= ?")
            params.append(min_risk)
        if max_risk is not None:
            clauses.append("e.calibrated_risk_score <= ?")
            params.append(max_risk)
        if risk_band and risk_band.lower() in OPERATIONAL_RISK_BANDS:
            lo, hi = OPERATIONAL_RISK_BANDS[risk_band.lower()]
            clauses.append("(e.calibrated_risk_score >= ? AND e.calibrated_risk_score < ?)")
            params.extend([lo, hi])
        if intervention_type:
            clauses.append("e.primary_intervention = ?")
            params.append(intervention_type)
        if review_status:
            clauses.append("EXISTS (SELECT 1 FROM interventions i WHERE i.encounter_id = e.encounter_id AND i.status = ?)")
            params.append(review_status)
        if assigned_staff:
            clauses.append("EXISTS (SELECT 1 FROM interventions i WHERE i.encounter_id = e.encounter_id AND i.assigned_staff = ?)")
            params.append(assigned_staff)

        where_sql = " AND ".join(clauses)
        order_sql = "DESC" if sort_desc else "ASC"
        offset = (max(1, page) - 1) * page_size

        with self.db._connect() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM encounters_index e WHERE {where_sql}", params).fetchone()[0])
            rows = conn.execute(
                f"""
                SELECT e.encounter_id, e.patient_id, e.entity_patient_id, e.admit_date, e.discharge_date,
                       e.discharge_week_start, e.age, e.sex, e.payer_type, e.department,
                       e.primary_dx_norm, e.discharge_disposition, e.followup_scheduled_clean,
                       e.n_discharge_medications, e.prior_admissions_6m, e.duplicate_confidence,
                       e.calibrated_risk_score, e.requires_escalation, e.primary_intervention,
                       COALESCE(e.source_pathway, 'official_test_dataset') AS source_pathway,
                       e.prediction_timestamp
                FROM encounters_index e
                WHERE {where_sql}
                ORDER BY e.calibrated_risk_score {order_sql}, e.encounter_id ASC
                LIMIT ? OFFSET ?
                """,
                [*params, page_size, offset],
            ).fetchall()

        items = []
        for r in rows:
            d = dict(r)
            cat = classify_clinical_risk_category(
                {
                    "primary_dx_norm": d.get("primary_dx_norm", ""),
                    "primary_dx_cat3": str(d.get("primary_dx_norm", ""))[:3],
                    "department": d.get("department", ""),
                    "n_discharge_medications": d.get("n_discharge_medications", 0),
                    "prior_admissions_6m": d.get("prior_admissions_6m", 0),
                },
                {"department": d.get("department", ""), "primary_dx_code": d.get("primary_dx_norm", "")},
                float(d.get("calibrated_risk_score", 0.0)),
            )
            d["clinical_risk_category"] = cat
            items.append(d)

        return {
            "page": page,
            "page_size": page_size,
            "total": total,
            "operational_risk_band_definitions": OPERATIONAL_RISK_BANDS,
            "items": items,
        }

    def get_patient_detail(self, encounter_id: str, *, include_wearables: bool = True) -> dict[str, Any]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM encounters_index WHERE encounter_id = ?", (encounter_id,)).fetchone()
            if not row:
                raise KeyError(f"Encounter not found: {encounter_id}")
            rec = json.loads(row["record_json"])
            related = conn.execute(
                "SELECT encounter_id, patient_id, discharge_date, calibrated_risk_score, duplicate_confidence FROM encounters_index WHERE entity_patient_id = ? AND encounter_id != ?",
                (row["entity_patient_id"], encounter_id),
            ).fetchall()
            ivs = conn.execute(
                "SELECT * FROM interventions WHERE encounter_id = ? ORDER BY is_primary DESC",
                (encounter_id,),
            ).fetchall()
            wl_rows = conn.execute(
                "SELECT worklist_id, status, payload_json FROM worklists WHERE discharge_week_start = ? ORDER BY created_at DESC LIMIT 3",
                (row["discharge_week_start"],),
            ).fetchall()
            enr_row = conn.execute(
                "SELECT * FROM monitoring_enrollments WHERE encounter_id = ? ORDER BY created_at DESC LIMIT 1",
                (encounter_id,),
            ).fetchone()
            batch_ref = row["onboarding_batch_id"] if "onboarding_batch_id" in row.keys() else None
            audit_rows = conn.execute(
                """
                SELECT seq, timestamp_utc, actor, actor_role, action, previous_state, updated_state, reason
                FROM audit_log
                WHERE target_id IN (?, ?, COALESCE(?, '__NONE__'))
                   OR target_id IN (SELECT recommendation_id FROM interventions WHERE encounter_id = ?)
                   OR target_id IN (SELECT enrollment_id FROM monitoring_enrollments WHERE encounter_id = ?)
                ORDER BY seq DESC LIMIT 15
                """,
                (encounter_id, row["entity_patient_id"], batch_ref, encounter_id, encounter_id),
            ).fetchall()

        iv_list = [dict(r) for r in ivs]
        in_worklist = False
        for wl in wl_rows:
            payload = json.loads(wl["payload_json"])
            if any(
                s.get("primary_encounter_id") == encounter_id
                or encounter_id in (s.get("source_encounter_ids") or [])
                or s.get("entity_patient_id") == row["entity_patient_id"]
                for s in payload.get("selected", [])
            ):
                in_worklist = True
                break

        any_reviewed = any(iv["status"] in ("approved", "assigned", "reassigned", "contact_attempted", "contact_completed", "follow_up_arranged", "escalated", "completed", "deferred") for iv in iv_list)
        any_completed = any(iv["status"] in ("completed", "contact_completed", "follow_up_arranged") for iv in iv_list)
        wearable_summary = None
        enr_active = False
        if enr_row:
            enr_dict = dict(enr_row)
            enr_active = enr_dict["status"] == "active"
            ws = self._get_wearable_service() if include_wearables else None
            if ws is not None:
                try:
                    wearable_summary = ws.get_patient_portal_dashboard(enr_dict["enrollment_id"])
                except Exception:
                    wearable_summary = {"enrollment": enr_dict}

        src_pathway = str(row["source_pathway"] or "official_test_dataset") if "source_pathway" in row.keys() else "official_test_dataset"
        pred_ts = row["prediction_timestamp"] if "prediction_timestamp" in row.keys() else None
        care_journey_steps = [
            {"key": "registered", "label": "Registered / Imported", "completed": True, "detail": src_pathway.replace("_", " ")},
            {"key": "validated", "label": "Validated", "completed": True, "detail": f"ICD-10 {row['primary_dx_norm']}"},
            {"key": "risk_predicted", "label": "Risk Predicted", "completed": True, "detail": f"{round(float(row['calibrated_risk_score']) * 100, 1)}% ({row['model_version']})"},
            {"key": "priority_assigned", "label": "Priority Assigned", "completed": in_worklist or any_reviewed, "detail": row["primary_intervention"] if in_worklist else "Indexed in weekly cohort"},
            {"key": "discharged", "label": "Discharged", "completed": True, "detail": row["discharge_date"]},
            {"key": "recovery_enrolled", "label": "Recovery Monitoring", "completed": enr_active, "detail": "Enrolled" if enr_row else "Optional (not enrolled)"},
            {"key": "staff_reviewed", "label": "Staff Reviewed", "completed": any_reviewed, "detail": iv_list[0]["status"] if iv_list else "pending_review"},
            {"key": "followup_completed", "label": "Follow-up Completed", "completed": any_completed, "detail": "Completed" if any_completed else "Pending"},
        ]

        rec["related_encounters"] = [dict(r) for r in related]
        rec["persisted_interventions"] = iv_list
        rec["source_pathway"] = src_pathway
        rec["prediction_timestamp"] = pred_ts
        rec["care_journey_steps"] = care_journey_steps
        rec["wearable_summary"] = wearable_summary
        with self.db._connect() as conn_docs:
            doc_rows = conn_docs.execute(
                "SELECT document_id, draft_id, document_type, filename, page_count, status, uploaded_at, confirmed_at FROM uploaded_documents WHERE encounter_id = ? ORDER BY uploaded_at DESC",
                (encounter_id,),
            ).fetchall()
            out_row = conn_docs.execute(
                "SELECT * FROM post_discharge_outcomes WHERE encounter_id = ?",
                (encounter_id,),
            ).fetchone()
        rec["documents"] = [dict(d) for d in doc_rows]
        rec["post_discharge_outcome"] = dict(out_row) if out_row else None
        rec["activity_history"] = [dict(a) for a in audit_rows]
        return rec

    # ---------------------------- Lazy TreeSHAP Explanation ----------------------------
    def get_patient_explanation(self, encounter_id: str) -> dict[str, Any]:
        assert self.engine is not None and self.feat_test_df is not None
        detail = self.get_patient_detail(encounter_id)
        model_sha = self.engine.manifest["artifact_sha256"]

        with self.db._connect() as conn:
            cached = conn.execute(
                "SELECT shap_json FROM shap_cache WHERE encounter_id = ? AND model_sha256 = ?",
                (encounter_id, model_sha),
            ).fetchone()
            if cached:
                shap_data = json.loads(cached["shap_json"])
            else:
                feat_row_df = self.feat_test_df[self.feat_test_df["encounter_id"] == encounter_id]
                if feat_row_df.empty:
                    with self.db._connect() as c2:
                        raw_onb = c2.execute(
                            "SELECT raw_row_json FROM onboarded_raw_encounters WHERE encounter_id = ?",
                            (encounter_id,),
                        ).fetchone()
                    if not raw_onb:
                        raise KeyError(f"Encounter not in feature cache: {encounter_id}")
                    onb_df = pd.DataFrame([json.loads(raw_onb["raw_row_json"])])
                    feat_row_df, _ = self.engine.validate_and_prepare(onb_df)
                feat_row = feat_row_df.iloc[0]
                comp = self.engine.components[0]
                X_p = comp["model"]._prepare_X(feat_row_df, fit=False)
                explainer = shap.TreeExplainer(comp["model"].model)
                sv = explainer.shap_values(X_p)
                if isinstance(sv, list):
                    sv = sv[1]
                sv0 = sv[0]
                pos, neg = [], []
                for j in np.argsort(-sv0):
                    if sv0[j] > 0 and len(pos) < 5:
                        fname = str(X_p.columns[j])
                        pos.append({"feature": fname, "readable": _humanize_feature(fname, feat_row), "shap_log_odds_raw_model": round(float(sv0[j]), 4)})
                for j in np.argsort(sv0):
                    if sv0[j] < 0 and len(neg) < 3:
                        fname = str(X_p.columns[j])
                        neg.append({"feature": fname, "readable": _humanize_feature(fname, feat_row), "shap_log_odds_raw_model": round(float(sv0[j]), 4)})
                shap_data = {"risk_increasing": pos, "protective": neg}
                conn.execute(
                    "INSERT OR REPLACE INTO shap_cache(encounter_id, model_sha256, shap_json) VALUES (?, ?, ?)",
                    (encounter_id, model_sha, json.dumps(shap_data)),
                )
                conn.commit()

        exp = detail["explanations"]
        exp["model_associated_risk_contributors"]["risk_increasing"] = shap_data["risk_increasing"]
        exp["model_associated_risk_contributors"]["protective"] = shap_data["protective"]
        if "clinical_risk_category" not in exp:
            obs = detail.get("source_observations", {})
            cln = detail.get("cleaned_values", {})
            exp["clinical_risk_category"] = classify_clinical_risk_category(
                cln,
                obs,
                float(detail["model_predictions"]["calibrated_risk_score"]),
            )
        if "ai_clinical_notes" not in exp:
            from h3_readmission.patient_intelligence import build_ai_clinical_notes

            exp["ai_clinical_notes"] = build_ai_clinical_notes(
                calibrated_risk_score=float(detail["model_predictions"]["calibrated_risk_score"]),
                raw_risk_score=float(detail["model_predictions"]["raw_risk_score"]),
                model_version=self.engine.version,
                calibration_method=str(self.engine.manifest.get("calibration_method", "first_stay_oof_platt")),
                pos_contribs=shap_data["risk_increasing"],
                neg_contribs=shap_data["protective"],
                observed_facts=exp.get("observed_patient_facts", []),
                clinical_risk_category=exp.get("clinical_risk_category"),
            )
        exp["ai_synthesis"] = synthesize_clinical_explanation(
            {
                "calibrated_risk_score": detail["model_predictions"]["calibrated_risk_score"],
                "clinical_risk_category": exp.get("clinical_risk_category"),
                "primary_dx": detail.get("cleaned_values", {}).get("primary_dx_norm"),
                "department": detail.get("source_observations", {}).get("department"),
                "procedures": detail.get("source_observations", {}).get("procedures"),
                "n_discharge_medications": detail.get("cleaned_values", {}).get("n_discharge_medications"),
                "prior_admissions_6m": detail.get("cleaned_values", {}).get("prior_admissions_6m"),
                "followup_scheduled": detail.get("cleaned_values", {}).get("followup_scheduled_clean"),
                "top_risk_increasing": shap_data["risk_increasing"],
                "top_protective": shap_data["protective"],
                "post_discharge_outcome": detail.get("post_discharge_outcome"),
            }
        )
        return {
            "encounter_id": encounter_id,
            "model_version": self.engine.version,
            "calibration_method": self.engine.manifest.get("calibration_method", "first_stay_oof_platt"),
            "raw_risk_score": detail["model_predictions"]["raw_risk_score"],
            "calibrated_unharmonized_score": detail["model_predictions"]["calibrated_unharmonized_score"],
            "calibrated_risk_score": detail["model_predictions"]["calibrated_risk_score"],
            "harmonization_delta": detail["model_predictions"]["harmonization_delta"],
            "explanation_method_and_limitations": (
                "TreeSHAP attributions in raw uncalibrated CatBoost log-odds paired with recorded discharge facts; "
                "final probability applies 5-fold grouped OOF Platt scaling. Statistical associations only — never causal medical diagnoses."
            ),
            "safety_warnings": detail["safety"],
            "explanations": exp,
        }

    # ---------------------------- Predictions ----------------------------
    def predict_single_encounter(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert self.engine is not None
        t0 = time.perf_counter()
        res = self.engine.predict_single(payload)
        exp = self.engine.explain_patient(payload)
        risk_val = float(res["risk_score"])
        raw_val = float(res["raw_risk_score"])
        feat_proxy = pd.Series(payload)
        clinical_cat = classify_clinical_risk_category(feat_proxy, payload, risk_val)
        from h3_readmission.patient_intelligence import build_ai_clinical_notes

        assoc = exp.get("model_associations_not_causal", {})
        pos_contribs = [
            {
                "feature": c["feature"],
                "readable": c.get("readable") or _humanize_feature(str(c["feature"]), feat_proxy),
                "shap_log_odds_raw_model": float(c.get("weighted_log_odds_contrib", 0.0)),
            }
            for c in assoc.get("risk_increasing", [])
        ]
        neg_contribs = [
            {
                "feature": c["feature"],
                "readable": c.get("readable") or _humanize_feature(str(c["feature"]), feat_proxy),
                "shap_log_odds_raw_model": float(c.get("weighted_log_odds_contrib", 0.0)),
            }
            for c in assoc.get("protective", [])
        ]

        ai_notes = build_ai_clinical_notes(
            calibrated_risk_score=risk_val,
            raw_risk_score=raw_val,
            model_version=self.engine.version,
            calibration_method=str(self.engine.manifest.get("calibration_method", "first_stay_oof_platt")),
            pos_contribs=pos_contribs,
            neg_contribs=neg_contribs,
            observed_facts=exp.get("observed_patient_facts", []),
            clinical_risk_category=clinical_cat,
        )
        ai_synthesis = synthesize_clinical_explanation(
            {
                "calibrated_risk_score": risk_val,
                "clinical_risk_category": clinical_cat,
                "primary_dx": payload.get("primary_dx_code"),
                "department": payload.get("department"),
                "procedures": payload.get("procedures"),
                "n_discharge_medications": payload.get("n_discharge_medications"),
                "prior_admissions_6m": payload.get("prior_admissions_6m"),
                "followup_scheduled": payload.get("followup_scheduled"),
                "top_risk_increasing": pos_contribs,
                "top_protective": neg_contribs,
            }
        )
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        risk_band = "High" if risk_val >= 0.20 else ("Moderate" if risk_val >= 0.10 else "Low")
        return {
            **res,
            "calibrated_risk": risk_val,
            "risk_band": risk_band,
            "model_version": self.engine.version,
            "inference_ms": dt_ms,
            "clinical_risk_category": clinical_cat,
            "ai_clinical_notes": ai_notes,
            "ai_synthesis": ai_synthesis,
            "duplicate_context_disclosure": "Standalone single-encounter inference cannot apply batch-level HIGH-confidence duplicate harmonization.",
            "explanation": exp,
        }

    def predict_batch_records(self, raw_df: pd.DataFrame) -> dict[str, Any]:
        assert self.engine is not None
        t0 = time.perf_counter()
        preds = self.engine.predict_batch(raw_df, harmonize_duplicates=True)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "model_version": self.engine.version,
            "n_records": len(preds),
            "inference_ms": dt_ms,
            "predictions": preds.to_dict("records"),
        }

    # ---------------------------- Hospital Data Onboarding ----------------------------
    def _existing_encounter_ids(self) -> set[str]:
        with self.db._connect() as conn:
            return {str(r[0]) for r in conn.execute("SELECT encounter_id FROM encounters_index").fetchall()}

    def _persist_onboarded_dataframe(
        self,
        formatted_df: pd.DataFrame,
        *,
        source_pathway: str,
        batch_id: str,
        filename: str,
        total_rows: int,
        invalid_rows: int,
        actor: str,
        actor_role: str,
    ) -> dict[str, Any]:
        assert self.engine is not None
        if formatted_df.empty:
            raise ValueError("No valid records to predict and persist.")

        t0 = time.perf_counter()
        records, _, _ = build_patient_intelligence_batch(
            self.engine, formatted_df, cfg=self.cfg, harmonize_duplicates=True, compute_shap=True
        )
        ts = datetime.now(timezone.utc).isoformat()
        model_sha = self.engine.manifest.get("artifact_sha256", "")
        cfg_ver = str(self.cfg.get("version", "1.1.0"))
        raw_lookup = formatted_df.set_index("encounter_id").to_dict("index")

        enc_rows = []
        raw_rows = []
        int_rows = []
        shap_rows = []
        items_out = []
        weeks_touched: set[str] = set()

        for r in records:
            weeks_touched.add(r.discharge_week_start)
            contrib_block = r.explanations["model_associated_risk_contributors"]
            shap_rows.append((
                r.encounter_id,
                model_sha,
                json.dumps({
                    "risk_increasing": contrib_block["risk_increasing"],
                    "protective": contrib_block["protective"],
                }),
            ))
            prim_cat = r.interventions[0]["category"] if r.interventions else "Nurse outreach"
            raw_rec = raw_lookup.get(r.encounter_id, {})
            enc_rows.append((
                r.encounter_id,
                r.patient_id,
                r.inferred_attributes["entity_patient_id"],
                r.admit_date,
                r.discharge_date,
                r.discharge_week_start,
                r.source_observations["age"],
                r.source_observations["sex"],
                r.source_observations["payer_type"],
                str(raw_rec.get("admission_type", "Emergency")),
                str(raw_rec.get("department", "General Medicine")),
                r.source_observations["primary_dx_code_raw"],
                r.cleaned_values["primary_dx_norm"],
                r.cleaned_values["primary_dx_cat3"],
                r.cleaned_values["primary_dx_chapter"],
                str(raw_rec.get("discharge_disposition", "Home")),
                r.cleaned_values["followup_scheduled_clean"],
                r.cleaned_values["n_discharge_medications"],
                r.cleaned_values["prior_admissions_6m"],
                r.cleaned_values["prior_admissions_12m"],
                r.inferred_attributes["duplicate_confidence"],
                r.model_predictions["raw_risk_score"],
                r.model_predictions["calibrated_unharmonized_score"],
                r.model_predictions["calibrated_risk_score"],
                r.model_predictions["harmonization_delta"],
                1 if r.safety["requires_clinician_escalation"] else 0,
                prim_cat,
                r.model_predictions["model_version"],
                json.dumps(r.to_dict()),
                source_pathway,
                ts,
                batch_id,
            ))
            raw_clean = {k: (None if pd.isna(v) else (v.item() if hasattr(v, "item") else v)) for k, v in raw_rec.items()}
            raw_rows.append((r.encounter_id, batch_id, source_pathway, ts, json.dumps(raw_clean), ts))

            for idx_rec, iv in enumerate(r.interventions):
                rec_id = f"{r.encounter_id}:{iv['rule_id']}:{idx_rec}"
                status = "deferred" if iv.get("deferred_reason") else "pending_review"
                int_rows.append((
                    rec_id, r.encounter_id, r.inferred_attributes["entity_patient_id"], r.discharge_week_start,
                    iv["rule_id"], iv["rule_version"], iv["category"], 1 if iv["is_primary"] else 0,
                    iv["responsible_role"], None, status, iv["reason"],
                    json.dumps(iv["triggering_facts"]), json.dumps(iv["missing_info"]),
                    iv["evidence_source"], iv["limitations"], iv.get("deferred_reason"), "", 1, 1, ts,
                ))

            items_out.append({
                "encounter_id": r.encounter_id,
                "patient_id": r.patient_id,
                "entity_patient_id": r.inferred_attributes["entity_patient_id"],
                "discharge_date": r.discharge_date,
                "discharge_week_start": r.discharge_week_start,
                "department": str(raw_rec.get("department", "")),
                "primary_dx_norm": r.cleaned_values["primary_dx_norm"],
                "raw_risk_score": r.model_predictions["raw_risk_score"],
                "calibrated_risk_score": r.model_predictions["calibrated_risk_score"],
                "requires_escalation": bool(r.safety["requires_clinician_escalation"]),
                "primary_intervention": prim_cat,
                "observed_clinical_facts": r.explanations["observed_patient_facts"],
                "risk_increasing_drivers": contrib_block["risk_increasing"],
                "protective_drivers": contrib_block["protective"],
                "model_version": r.model_predictions["model_version"],
                "prediction_timestamp": ts,
            })

        dups_cnt = sum(1 for r in records if r.inferred_attributes.get("duplicate_confidence") in ("HIGH", "MEDIUM"))
        batch_summary = {
            "batch_id": batch_id,
            "source_pathway": source_pathway,
            "filename": filename,
            "total_rows": total_rows,
            "valid_rows": len(records),
            "invalid_rows": invalid_rows,
            "duplicates_detected": dups_cnt,
            "weeks_touched": sorted(weeks_touched),
            "model_version": self.engine.version,
            "prediction_timestamp": ts,
        }

        with self.db._connect() as conn:
            conn.executemany(
                """
                INSERT INTO encounters_index(
                    encounter_id, patient_id, entity_patient_id, admit_date, discharge_date, discharge_week_start,
                    age, sex, payer_type, admission_type, department, primary_dx_code_raw, primary_dx_norm,
                    primary_dx_cat3, primary_dx_chapter, discharge_disposition, followup_scheduled_clean,
                    n_discharge_medications, prior_admissions_6m, prior_admissions_12m, duplicate_confidence,
                    raw_risk_score, calibrated_unharmonized_score, calibrated_risk_score, harmonization_delta,
                    requires_escalation, primary_intervention, model_version, record_json,
                    source_pathway, prediction_timestamp, onboarding_batch_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                enc_rows,
            )
            conn.executemany(
                "INSERT OR REPLACE INTO onboarded_raw_encounters VALUES (?,?,?,?,?,?)",
                raw_rows,
            )
            conn.executemany(
                "INSERT OR IGNORE INTO interventions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                int_rows,
            )
            conn.executemany(
                "INSERT OR REPLACE INTO shap_cache(encounter_id, model_sha256, shap_json) VALUES (?, ?, ?)",
                shap_rows,
            )
            conn.execute(
                "INSERT INTO onboarding_batches VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_id, source_pathway, filename, actor, actor_role,
                    total_rows, len(records), invalid_rows, dups_cnt,
                    self.engine.version, json.dumps(batch_summary), ts,
                ),
            )
            self._sync_patients_table(conn, [r.inferred_attributes["entity_patient_id"] for r in records])
            self.db.append_audit(
                actor=actor,
                actor_role=actor_role,
                action="PATIENTS_ONBOARDED",
                target_type="onboarding_batch",
                target_id=batch_id,
                previous_state=None,
                updated_state=f"valid={len(records)},weeks={','.join(sorted(weeks_touched))}",
                reason=f"Onboarded {len(records)} synthetic record(s) via {source_pathway} ({filename})",
                config_version=cfg_ver,
                model_version=self.engine.version,
                conn=conn,
            )
            conn.commit()

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self.startup_stats["indexed_encounters"] = self._count_indexed()

        worklists_updated: list[str] = []
        for wk in sorted(weeks_touched):
            try:
                wl_res = self.generate_worklist(
                    discharge_week_start=wk,
                    capacity=50,
                    waitlist_size=15,
                    mode="operational",
                    actor=actor,
                    actor_role=actor_role,
                )
                worklists_updated.append(str(wl_res["worklist_id"]))
            except Exception:
                # Non-fatal safeguard if a synthetic test mocks worklist table state
                pass

        return {
            **batch_summary,
            "inference_ms": dt_ms,
            "worklists_updated": worklists_updated,
            "patients": items_out,
        }

    def _get_wearable_service(self):
        import os

        if os.environ.get("H3_ENABLE_WEARABLES", "1").strip().lower() in ("0", "false", "no"):
            return None
        if not hasattr(self, "wearable_service") or self.wearable_service is None:
            from h3_readmission.wearables.service import WearableCareService

            self.wearable_service = WearableCareService(self)
        return self.wearable_service

    def register_single_patient(self, payload: dict[str, Any], actor: str, actor_role: str) -> dict[str, Any]:
        from datetime import date as _date

        from h3_readmission.onboarding import format_and_validate_upload

        assert self.engine is not None
        enc_id = (payload.get("encounter_id") or "").strip() or f"ONB-{uuid.uuid4().hex[:8].upper()}"
        pat_id = (payload.get("patient_id") or "").strip() or f"UHID-{enc_id}"
        adm = _date.fromisoformat(str(payload["admit_date"]).strip())
        dis = _date.fromisoformat(str(payload["discharge_date"]).strip())
        if dis < adm:
            raise ValueError(f"discharge_date ({dis}) cannot precede admit_date ({adm}).")
        los = payload.get("length_of_stay_days") or max(1, (dis - adm).days)
        sec_codes = payload.get("secondary_dx_codes") or ""
        n_sec = payload.get("n_secondary_dx")
        if n_sec is None:
            tokens = [t.strip() for t in str(sec_codes).replace(";", ",").split(",") if t.strip()]
            n_sec = len(tokens)
        p6 = int(payload.get("prior_admissions_6m") or 0)
        p12 = int(payload.get("prior_admissions_12m") if payload.get("prior_admissions_12m") is not None else p6)
        if p12 < p6:
            p12 = p6

        row = {
            **payload,
            "encounter_id": enc_id,
            "patient_id": pat_id,
            "length_of_stay_days": int(los),
            "n_secondary_dx": int(n_sec),
            "prior_admissions_6m": p6,
            "prior_admissions_12m": p12,
        }
        enroll_req = bool(row.pop("enroll_for_recovery", False))
        fmt_res = format_and_validate_upload(
            pd.DataFrame([row]),
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        if fmt_res["invalid_count"] > 0:
            err_msg = "; ".join(f"{e['column']}: {e['reason']}" for e in fmt_res["error_rows"])
            raise ValueError(f"Validation failed: {err_msg}")

        batch_id = f"ONB-REG-{uuid.uuid4().hex[:8]}"
        res = self._persist_onboarded_dataframe(
            fmt_res["formatted_df"],
            source_pathway="individual_registration",
            batch_id=batch_id,
            filename="guided_form",
            total_rows=1,
            invalid_rows=0,
            actor=actor,
            actor_role=actor_role,
        )
        res["derived_fields_applied"] = {
            "encounter_id": enc_id,
            "patient_id": pat_id,
            "length_of_stay_days": int(los),
            "n_secondary_dx": int(n_sec),
            "prior_admissions_12m": p12,
        }
        res["cleaning_summary"] = fmt_res["cleaning_summary"]
        if enroll_req:
            ws = self._get_wearable_service()
            if ws is not None:
                res["recovery_enrollment_code"] = ws.generate_enrollment_code_for_encounter(
                    encounter_id=enc_id, actor=actor, actor_role=actor_role, ttl_minutes=120
                )
        return res

    def preview_onboarding_upload(
        self,
        raw_bytes: bytes,
        filename: str,
        column_mapping: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        from h3_readmission.onboarding import format_and_validate_upload, parse_tabular_upload

        assert self.engine is not None
        raw_df = parse_tabular_upload(raw_bytes, filename)
        if raw_df.empty:
            raise ValueError("Uploaded dataset contains 0 data rows.")
        res = format_and_validate_upload(
            raw_df,
            column_mapping=column_mapping,
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        res.pop("formatted_df", None)
        return {"filename": filename, **res}

    def commit_onboarding_upload(
        self,
        raw_bytes: bytes,
        filename: str,
        column_mapping: dict[str, str | None] | None = None,
        *,
        skip_invalid: bool = True,
        target_discharge_date: str | None = None,
        source_pathway: str = "bulk_import",
        actor: str = "system",
        actor_role: str = "care_coordinator",
    ) -> dict[str, Any]:
        from datetime import date

        from h3_readmission.onboarding import format_and_validate_upload, parse_tabular_upload

        assert self.engine is not None
        raw_df = parse_tabular_upload(raw_bytes, filename)
        if raw_df.empty:
            raise ValueError("Uploaded dataset contains 0 data rows.")
        if target_discharge_date and target_discharge_date.strip():
            target_iso = date.fromisoformat(target_discharge_date.strip()).isoformat()
            raw_df["discharge_date"] = target_iso
            if "admit_date" in raw_df.columns:
                admits = pd.to_datetime(raw_df["admit_date"], errors="coerce")
                target_ts = pd.Timestamp(target_iso)
                bad_admit = admits.isna() | (admits > target_ts)
                raw_df.loc[bad_admit, "admit_date"] = (target_ts - pd.Timedelta(days=3)).strftime("%Y-%m-%d")
                raw_df.loc[~bad_admit, "admit_date"] = admits[~bad_admit].dt.strftime("%Y-%m-%d")
                fixed_admits = pd.to_datetime(raw_df["admit_date"])
                raw_df["length_of_stay_days"] = (target_ts - fixed_admits).dt.days.clip(lower=1)
        res = format_and_validate_upload(
            raw_df,
            column_mapping=column_mapping,
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        if res["invalid_count"] > 0 and not skip_invalid:
            raise ValueError(f"{res['invalid_count']} row(s) failed validation; download error report or enable skip_invalid=true.")
        if res["valid_count"] == 0:
            raise ValueError("Zero valid rows remain after validation; cannot onboard batch.")

        batch_id = f"ONB-BULK-{uuid.uuid4().hex[:8]}"
        persisted = self._persist_onboarded_dataframe(
            res["formatted_df"],
            source_pathway=source_pathway,
            batch_id=batch_id,
            filename=filename,
            total_rows=res["total_rows"],
            invalid_rows=res["invalid_count"],
            actor=actor,
            actor_role=actor_role,
        )
        return {
            **persisted,
            "cleaning_summary": res["cleaning_summary"],
            "duplication_summary": res["duplication_summary"],
            "error_rows": res["error_rows"],
            "validation_error_report_csv": res["validation_error_report_csv"],
        }

    def ingest_hospital_discharges(
        self,
        records: list[dict[str, Any]],
        *,
        source_system: str,
        column_mapping: dict[str, str | None] | None,
        actor: str,
        actor_role: str,
    ) -> dict[str, Any]:
        from h3_readmission.onboarding import format_and_validate_upload

        assert self.engine is not None
        raw_df = pd.DataFrame(records)
        res = format_and_validate_upload(
            raw_df,
            column_mapping=column_mapping,
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        if res["valid_count"] == 0:
            raise ValueError("All API discharge records failed schema validation.")

        batch_id = f"ONB-HIS-{uuid.uuid4().hex[:8]}"
        persisted = self._persist_onboarded_dataframe(
            res["formatted_df"],
            source_pathway="hospital_api",
            batch_id=batch_id,
            filename=source_system,
            total_rows=res["total_rows"],
            invalid_rows=res["invalid_count"],
            actor=actor,
            actor_role=actor_role,
        )
        return {
            **persisted,
            "source_system": source_system,
            "integration_boundary_note": "Authenticated HIS/EHR REST ingestion endpoint active; not pre-connected to an external live hospital EHR.",
            "error_rows": res["error_rows"],
        }

    def list_onboarding_batches(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.db._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM onboarding_batches ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d.pop("summary_json") or "{}")
            out.append(d)
        return out

    def _pdf_tmp_dir(self) -> Path:
        root = (self.db_path.parent / "pdf_tmp").resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _safe_blob_path(self, document_id: str) -> Path:
        if not document_id or any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in document_id):
            raise ValueError("Invalid document identifier.")
        tmp_dir = self._pdf_tmp_dir()
        target = (tmp_dir / f"{document_id}.pdf").resolve()
        if not target.is_relative_to(tmp_dir):
            raise ValueError("Invalid document storage path.")
        return target

    def _purge_draft_blobs(self, documents: list[dict[str, Any]]) -> None:
        for doc in documents:
            doc_id = str(doc.get("document_id") or "")
            if not doc_id:
                continue
            try:
                p = self._safe_blob_path(doc_id)
                if p.is_file():
                    p.unlink()
            except Exception:
                pass

    def _persist_pdf_draft(
        self,
        draft: dict[str, Any],
        *,
        batch_id: str | None = None,
        patient_id: str | None = None,
        actor: str = "system",
        actor_role: str = "registration_officer",
    ) -> dict[str, Any]:
        assert self.engine is not None
        raw_blobs: dict[str, bytes] = draft.pop("_raw_blobs", {})
        for doc_id, raw_bytes in raw_blobs.items():
            try:
                self._safe_blob_path(doc_id).write_bytes(raw_bytes)
            except Exception:
                pass

        extras = {
            "field_statuses": draft.get("field_statuses", {}),
            "ambiguous_identities": draft.get("ambiguous_identities", []),
            "requires_identity_resolution": bool(draft.get("requires_identity_resolution", False)),
            "is_duplicate_encounter": bool(draft.get("is_duplicate_encounter", False)),
            "missing_important_fields": draft.get("missing_important_fields", []),
            "categorized_sections": draft.get("categorized_sections", []),
            "adaptive_profile": draft.get("adaptive_profile", {}),
            "clinical_details": draft.get("clinical_details", {}),
        }
        ts = datetime.now(timezone.utc).isoformat()
        with self.db._connect() as conn:
            for d in draft["documents"]:
                conn.execute(
                    """
                    INSERT INTO uploaded_documents(
                        document_id, draft_id, encounter_id, entity_patient_id, patient_id_hint,
                        document_type, filename, content_sha256, byte_size, page_count, has_text_layer,
                        status, warnings_json, uploaded_by, uploaded_role, uploaded_at
                    ) VALUES (?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, 'parsed_pending_confirmation', ?, ?, ?, ?)
                    """,
                    (
                        d["document_id"], draft["draft_id"], patient_id, d["document_type"],
                        d["filename"], d["content_sha256"], d["byte_size"], d["page_count"],
                        1 if d["has_text_layer"] else 0, json.dumps(d["warnings"]), actor, actor_role, ts,
                    ),
                )
            conn.execute(
                """
                INSERT INTO document_extractions(
                    draft_id, batch_id, encounter_id, entity_patient_id, status, extracted_fields_json,
                    field_provenance_json, conflicts_json, missing_mandatory_json,
                    missing_optional_json, validation_json, extras_json, created_by, created_at
                ) VALUES (?, ?, NULL, NULL, 'pending_confirmation', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft["draft_id"],
                    batch_id,
                    json.dumps(draft["extracted_fields"]),
                    json.dumps(draft["field_provenance"]),
                    json.dumps(draft["conflicts"]),
                    json.dumps(draft["missing_mandatory_fields"]),
                    json.dumps(draft["missing_optional_fields"]),
                    json.dumps(draft["validation"]),
                    json.dumps(extras),
                    actor,
                    ts,
                ),
            )
            self.db.append_audit(
                actor=actor,
                actor_role=actor_role,
                action="PDF_EXTRACTION_DRAFT_CREATED",
                target_type="document_draft",
                target_id=draft["draft_id"],
                previous_state=None,
                updated_state="pending_confirmation",
                reason=f"Extracted {len(draft['documents'])} PDF file(s); conflicts={len(draft['conflicts'])}",
                config_version=str(self.cfg.get("version", "1.0.0")),
                model_version=self.engine.version,
                conn=conn,
            )
            conn.commit()
        return draft

    def extract_pdf_draft(
        self,
        files: list[tuple[str, bytes, str]],
        *,
        patient_id: str | None = None,
        encounter_id: str | None = None,
        actor: str = "system",
        actor_role: str = "registration_officer",
    ) -> dict[str, Any]:
        from h3_readmission.pdf_ingestion import parse_pdf_documents_to_draft

        assert self.engine is not None
        draft = parse_pdf_documents_to_draft(
            files,
            patient_id_hint=patient_id,
            encounter_id_hint=encounter_id,
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        return self._persist_pdf_draft(draft, patient_id=patient_id, actor=actor, actor_role=actor_role)

    def extract_pdf_batch(
        self,
        files: list[tuple[str, bytes, str]],
        *,
        actor: str = "system",
        actor_role: str = "registration_officer",
    ) -> dict[str, Any]:
        from h3_readmission.pdf_ingestion import parse_pdf_batch_to_drafts

        assert self.engine is not None
        batch_res = parse_pdf_batch_to_drafts(
            files,
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        batch_id = batch_res["batch_id"]
        persisted_drafts = [
            self._persist_pdf_draft(d, batch_id=batch_id, actor=actor, actor_role=actor_role)
            for d in batch_res["drafts"]
        ]
        batch_res["drafts"] = persisted_drafts
        return batch_res

    def get_pdf_draft(self, draft_id: str) -> dict[str, Any]:
        with self.db._connect() as conn:
            ext = conn.execute("SELECT * FROM document_extractions WHERE draft_id = ?", (draft_id,)).fetchone()
            if not ext:
                raise KeyError(f"PDF extraction draft '{draft_id}' not found.")
            docs = conn.execute(
                "SELECT * FROM uploaded_documents WHERE draft_id = ? ORDER BY uploaded_at ASC",
                (draft_id,),
            ).fetchall()
        doc_items = []
        for d in docs:
            dd = dict(d)
            dd["warnings"] = json.loads(dd.pop("warnings_json") or "[]")
            dd["has_text_layer"] = bool(dd["has_text_layer"])
            doc_items.append(dd)
        extras = json.loads(ext["extras_json"] or "{}") if "extras_json" in ext.keys() else {}
        return {
            "draft_id": ext["draft_id"],
            "batch_id": ext["batch_id"] if "batch_id" in ext.keys() else None,
            "status": ext["status"],
            "encounter_id": ext["encounter_id"],
            "entity_patient_id": ext["entity_patient_id"],
            "documents": doc_items,
            "extracted_fields": json.loads(ext["extracted_fields_json"] or "{}"),
            "field_provenance": json.loads(ext["field_provenance_json"] or "{}"),
            "field_statuses": extras.get("field_statuses", {}),
            "conflicts": json.loads(ext["conflicts_json"] or "[]"),
            "ambiguous_identities": extras.get("ambiguous_identities", []),
            "requires_identity_resolution": bool(extras.get("requires_identity_resolution", False)),
            "is_duplicate_encounter": bool(extras.get("is_duplicate_encounter", False)),
            "missing_mandatory_fields": json.loads(ext["missing_mandatory_json"] or "[]"),
            "missing_important_fields": extras.get("missing_important_fields", []),
            "missing_optional_fields": json.loads(ext["missing_optional_json"] or "[]"),
            "categorized_sections": extras.get("categorized_sections", []),
            "adaptive_profile": extras.get("adaptive_profile", {}),
            "clinical_details": extras.get("clinical_details", {}),
            "validation": json.loads(ext["validation_json"] or "{}"),
            "created_by": ext["created_by"],
            "created_at": ext["created_at"],
            "confirmed_by": ext["confirmed_by"],
            "confirmed_at": ext["confirmed_at"],
        }

    def get_pdf_document_bytes(self, draft_id: str, document_id: str) -> tuple[bytes, str]:
        draft = self.get_pdf_draft(draft_id)
        doc = next((d for d in draft["documents"] if d["document_id"] == document_id), None)
        if not doc:
            raise KeyError(f"Document '{document_id}' not found in draft '{draft_id}'.")
        p = self._safe_blob_path(document_id)
        if not p.is_file():
            raise KeyError(f"Temporary preview for '{doc['filename']}' was purged after confirmation or cleanup.")
        return p.read_bytes(), str(doc["filename"])

    def delete_pdf_document_preview(self, draft_id: str, document_id: str, actor: str, actor_role: str) -> dict[str, Any]:
        draft = self.get_pdf_draft(draft_id)
        doc = next((d for d in draft["documents"] if d["document_id"] == document_id), None)
        if not doc:
            raise KeyError(f"Document '{document_id}' not found in draft '{draft_id}'.")
        self._purge_draft_blobs([doc])
        with self.db._connect() as conn:
            self.db.append_audit(
                actor=actor,
                actor_role=actor_role,
                action="PDF_DOCUMENT_PREVIEW_PURGED",
                target_type="uploaded_document",
                target_id=document_id,
                previous_state=draft["status"],
                updated_state="preview_purged",
                reason=f"Purged temporary PDF binary for {doc['filename']}",
                config_version=str(self.cfg.get("version", "1.0.0")),
                model_version=self.engine.version if self.engine else "h3_prod_v1.1.0",
                conn=conn,
            )
            conn.commit()
        return {"status": "purged", "draft_id": draft_id, "document_id": document_id}

    def split_pdf_draft_by_patient(
        self,
        *,
        draft_id: str,
        actor: str = "system",
        actor_role: str = "registration_officer",
    ) -> dict[str, Any]:
        """Split a multi-patient PDF draft into independent per-patient drafts upon staff request."""
        from h3_readmission.pdf_ingestion import (
            parse_pdf_batch_to_drafts,
            split_multi_patient_pdf_to_slices,
        )

        assert self.engine is not None
        draft = self.get_pdf_draft(draft_id)
        if draft["status"] == "confirmed":
            raise ConflictError(f"PDF draft '{draft_id}' has already been confirmed.")
        if draft["status"] == "split":
            raise ConflictError(f"PDF draft '{draft_id}' has already been split into patient drafts.")

        slices: list[tuple[str, bytes, str]] = []
        for doc in draft["documents"]:
            raw_bytes, fname = self.get_pdf_document_bytes(draft_id, doc["document_id"])
            if int(doc.get("page_count") or 1) > 1:
                slices.extend(
                    split_multi_patient_pdf_to_slices(
                        raw_bytes,
                        fname,
                        normalizer=self.engine.normalizer,
                    )
                )
            else:
                slices.append((fname, raw_bytes, str(doc.get("document_type") or "auto")))

        batch_res = parse_pdf_batch_to_drafts(
            slices,
            existing_encounter_ids=self._existing_encounter_ids(),
            normalizer=self.engine.normalizer,
        )
        batch_id = batch_res["batch_id"]
        persisted_drafts = [
            self._persist_pdf_draft(d, batch_id=batch_id, actor=actor, actor_role=actor_role)
            for d in batch_res["drafts"]
        ]
        batch_res["drafts"] = persisted_drafts

        with self.db._connect() as conn:
            conn.execute(
                "UPDATE document_extractions SET status = 'split', confirmation_note = ? WHERE draft_id = ?",
                (f"Split into {len(persisted_drafts)} patient drafts ({batch_id})", draft_id),
            )
            conn.execute(
                "UPDATE uploaded_documents SET status = 'split' WHERE draft_id = ?",
                (draft_id,),
            )
            self.db.append_audit(
                actor=actor,
                actor_role=actor_role,
                action="PDF_MULTI_PATIENT_SPLIT",
                target_type="document_draft",
                target_id=draft_id,
                previous_state="pending_confirmation",
                updated_state=f"split:{len(persisted_drafts)}",
                reason=f"Staff split multi-patient PDF draft into {len(persisted_drafts)} patient records",
                config_version=str(self.cfg.get("version", "1.0.0")),
                model_version=self.engine.version,
                conn=conn,
            )
            conn.commit()

        self._purge_draft_blobs(draft["documents"])
        return {
            "source_draft_id": draft_id,
            **batch_res,
        }

    def confirm_pdf_draft(
        self,
        *,
        draft_id: str,
        confirm: bool,
        fields: dict[str, Any],
        resolved_conflicts: dict[str, Any],
        resolve_ambiguous_identity: bool = False,
        enroll_for_recovery: bool = False,
        target_discharge_date: str | None = None,
        note: str = "",
        actor: str = "system",
        actor_role: str = "registration_officer",
    ) -> dict[str, Any]:
        from datetime import date as _date
        from datetime import timedelta as _timedelta

        if not confirm:
            raise ValueError("Explicit staff confirmation (confirm=true) is required before persistence.")

        draft = self.get_pdf_draft(draft_id)
        if draft["status"] == "confirmed":
            raise ConflictError(f"PDF draft '{draft_id}' has already been confirmed.")
        if draft["status"] == "split":
            raise ConflictError(f"PDF draft '{draft_id}' was already split; confirm the separated patient drafts instead.")
        if draft.get("requires_identity_resolution") and not resolve_ambiguous_identity:
            raise ValueError("Multiple patient/encounter IDs were detected in uploaded documents; explicitly confirm patient identity before proceeding.")

        merged_fields = dict(fields)
        for k, v in resolved_conflicts.items():
            merged_fields[k] = v

        # Every detected cross-document conflict must be explicitly resolved by staff
        unresolved = [c["field"] for c in draft["conflicts"] if c["field"] not in resolved_conflicts]
        if unresolved:
            raise ValueError(f"Explicitly resolve extracted document conflicts in resolved_conflicts before confirmation: {unresolved}")

        if target_discharge_date and target_discharge_date.strip():
            target_iso = _date.fromisoformat(target_discharge_date.strip()).isoformat()
            old_adm_str = str(merged_fields.get("admit_date") or "").strip()
            old_dis_str = str(merged_fields.get("discharge_date") or "").strip()
            orig_los = merged_fields.get("length_of_stay_days")
            try:
                los_days = int(orig_los) if orig_los is not None else max(1, (_date.fromisoformat(old_dis_str) - _date.fromisoformat(old_adm_str)).days)
            except Exception:
                los_days = 3
            los_days = max(1, los_days)
            target_d = _date.fromisoformat(target_iso)
            try:
                old_adm = _date.fromisoformat(old_adm_str)
            except Exception:
                old_adm = None
            if old_adm is None or old_adm > target_d:
                merged_fields["admit_date"] = (target_d - _timedelta(days=los_days)).isoformat()
                merged_fields["length_of_stay_days"] = los_days
            else:
                merged_fields["length_of_stay_days"] = max(1, (target_d - old_adm).days)
            merged_fields["discharge_date"] = target_iso

        # Audit any manual edits made during review
        orig_extracted = draft.get("extracted_fields", {})
        manual_edits: list[dict[str, Any]] = []
        for k, new_val in merged_fields.items():
            if k == "enroll_for_recovery":
                continue
            old_val = orig_extracted.get(k)
            old_str = "" if old_val is None else str(old_val).strip()
            new_str = "" if new_val is None else str(new_val).strip()
            if not new_str or old_str == new_str:
                continue
            if isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)) and abs(float(old_val) - float(new_val)) < 1e-6:
                continue
            manual_edits.append({"field": k, "extracted": old_val, "confirmed": new_val})

        merged_fields["enroll_for_recovery"] = enroll_for_recovery
        onboarded = self.register_single_patient(merged_fields, actor=actor, actor_role=actor_role)
        confirmed_pat = onboarded["patients"][0]
        enc_id = confirmed_pat["encounter_id"]
        ent_id = confirmed_pat["entity_patient_id"]
        ts = datetime.now(timezone.utc).isoformat()
        assert self.engine is not None

        with self.db._connect() as conn:
            conn.execute(
                "UPDATE encounters_index SET source_pathway = 'pdf_document_import' WHERE encounter_id = ?",
                (enc_id,),
            )
            conn.execute(
                "UPDATE onboarded_raw_encounters SET source_pathway = 'pdf_document_import' WHERE encounter_id = ?",
                (enc_id,),
            )
            conn.execute(
                "UPDATE onboarding_batches SET source_pathway = 'pdf_document_import' WHERE batch_id = ?",
                (onboarded["batch_id"],),
            )
            conn.execute(
                """
                UPDATE uploaded_documents
                SET status = 'confirmed', encounter_id = ?, entity_patient_id = ?, confirmed_by = ?, confirmed_at = ?
                WHERE draft_id = ?
                """,
                (enc_id, ent_id, actor, ts, draft_id),
            )
            conn.execute(
                """
                UPDATE document_extractions
                SET status = 'confirmed', encounter_id = ?, entity_patient_id = ?,
                    confirmed_record_json = ?, confirmation_note = ?, confirmed_by = ?, confirmed_at = ?
                WHERE draft_id = ?
                """,
                (enc_id, ent_id, json.dumps(merged_fields), note, actor, ts, draft_id),
            )
            if manual_edits:
                self.db.append_audit(
                    actor=actor,
                    actor_role=actor_role,
                    action="PDF_MANUAL_CORRECTIONS_RECORDED",
                    target_type="document_draft",
                    target_id=draft_id,
                    previous_state="extracted",
                    updated_state=f"corrected:{len(manual_edits)}",
                    reason=json.dumps(manual_edits)[:480],
                    config_version=str(self.cfg.get("version", "1.0.0")),
                    model_version=self.engine.version,
                    conn=conn,
                )
            self.db.append_audit(
                actor=actor,
                actor_role=actor_role,
                action="PDF_DRAFT_CONFIRMED_AND_ONBOARDED",
                target_type="document_draft",
                target_id=draft_id,
                previous_state="pending_confirmation",
                updated_state=f"confirmed:{enc_id}",
                reason=note or f"Confirmed PDF extraction and predicted risk for {enc_id}",
                config_version=str(self.cfg.get("version", "1.0.0")),
                model_version=self.engine.version,
                conn=conn,
            )
            conn.commit()

        # Purge temporary uploaded PDF binary after confirmation while retaining extracted evidence/audit
        self._purge_draft_blobs(draft["documents"])

        onboarded["source_pathway"] = "pdf_document_import"
        onboarded["draft_id"] = draft_id
        onboarded["linked_documents"] = [d["document_id"] for d in draft["documents"]]
        onboarded["manual_corrections"] = manual_edits
        return onboarded

    def confirm_pdf_batch(
        self,
        *,
        items: list[dict[str, Any]],
        actor: str,
        actor_role: str,
    ) -> dict[str, Any]:
        succeeded: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for item in items:
            did = str(item.get("draft_id", ""))
            try:
                res = self.confirm_pdf_draft(
                    draft_id=did,
                    confirm=bool(item.get("confirm", False)),
                    fields=dict(item.get("fields", {})),
                    resolved_conflicts=dict(item.get("resolved_conflicts", {})),
                    resolve_ambiguous_identity=bool(item.get("resolve_ambiguous_identity", False)),
                    enroll_for_recovery=bool(item.get("enroll_for_recovery", False)),
                    target_discharge_date=item.get("target_discharge_date"),
                    note=str(item.get("note", "")),
                    actor=actor,
                    actor_role=actor_role,
                )
                succeeded.append(res)
            except Exception as exc:
                failed.append({"draft_id": did, "error": str(exc)})
        return {
            "confirmed_count": len(succeeded),
            "failed_count": len(failed),
            "succeeded": succeeded,
            "failed": failed,
        }

    def export_pdf_draft_structured(self, draft_id: str) -> tuple[dict[str, Any], str]:
        import csv as _csv
        import io as _io

        from h3_readmission.engine import REQUIRED_INPUT_COLS

        draft = self.get_pdf_draft(draft_id)
        src = dict(draft["extracted_fields"])
        row = {col: src.get(col) for col in REQUIRED_INPUT_COLS}
        buf = _io.StringIO()
        writer = _csv.DictWriter(buf, fieldnames=REQUIRED_INPUT_COLS)
        writer.writeheader()
        writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
        return {
            "draft_id": draft_id,
            "status": draft["status"],
            "model_input_schema_columns": REQUIRED_INPUT_COLS,
            "structured_record": row,
            "categorized_sections": draft.get("categorized_sections", []),
            "adaptive_profile": draft.get("adaptive_profile", {}),
        }, buf.getvalue()

    def export_onboarded_json(
        self,
        *,
        week: str | None = None,
        batch_id: str | None = None,
        source_pathway: str | None = None,
        limit: int = 500,
    ) -> dict[str, Any]:
        clauses = ["COALESCE(source_pathway, 'official_test_dataset') != 'official_test_dataset'"]
        params: list[Any] = []
        if week:
            clauses.append("discharge_week_start = ?")
            params.append(week)
        if batch_id:
            clauses.append("onboarding_batch_id = ?")
            params.append(batch_id)
        if source_pathway:
            clauses.append("source_pathway = ?")
            params.append(source_pathway)
        where_sql = " AND ".join(clauses)
        with self.db._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT encounter_id, patient_id, entity_patient_id, admit_date, discharge_date,
                       discharge_week_start, department, primary_dx_norm, calibrated_risk_score,
                       requires_escalation, primary_intervention, model_version, source_pathway,
                       prediction_timestamp, onboarding_batch_id, record_json
                FROM encounters_index
                WHERE {where_sql}
                ORDER BY prediction_timestamp DESC, calibrated_risk_score DESC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            rec = json.loads(d.pop("record_json") or "{}")
            d["explanations"] = rec.get("explanations", {})
            d["interventions"] = rec.get("interventions", [])
            items.append(d)
        return {"count": len(items), "items": items}

    # ---------------------------- Worklists & Exports ----------------------------
    def generate_worklist(
        self,
        discharge_week_start: str,
        capacity: int = 50,
        waitlist_size: int = 15,
        mode: str = "operational",
        forced_entity_ids: dict[str, str] | None = None,
        excluded_entity_ids: dict[str, str] | None = None,
        actor: str = "system",
        actor_role: str = "care_coordinator",
    ) -> dict[str, Any]:
        assert self.engine is not None
        with self.db._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM encounters_index WHERE discharge_week_start = ?",
                (discharge_week_start,),
            ).fetchall()
        if not rows:
            raise KeyError(f"No encounters found for discharge week: {discharge_week_start}")

        recs = [PatientIntelligenceRecord(**json.loads(r["record_json"])) for r in rows]
        cfg_ver = str(self.cfg.get("version", "1.0.0"))

        if mode == "official":
            df_wk = pd.DataFrame([{"encounter_id": r.encounter_id, "risk_score": r.model_predictions["calibrated_risk_score"], "discharge_week_start": r.discharge_week_start} for r in recs])
            top_df = select_official_top_k_encounters(df_wk, k=capacity)
            payload = {
                "discharge_week_start": discharge_week_start,
                "mode": "official",
                "capacity": capacity,
                "n_week_encounters": len(recs),
                "selected": top_df.to_dict("records"),
                "waitlist": [],
                "staff_workload": {},
            }
        else:
            payload = build_operational_weekly_call_list(
                recs, discharge_week_start, capacity=capacity, waitlist_size=waitlist_size,
                cfg=self.cfg, forced_entity_ids=forced_entity_ids, excluded_entity_ids=excluded_entity_ids,
            )
            payload["mode"] = "operational"

        wl_id = f"WL-{discharge_week_start}-{mode}-{uuid.uuid4().hex[:8]}"
        ts = datetime.now(timezone.utc).isoformat()
        with self.db._connect() as conn:
            conn.execute(
                "INSERT INTO worklists VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (wl_id, discharge_week_start, mode, capacity, waitlist_size, cfg_ver, self.engine.version, "draft", None, None, ts, json.dumps(payload)),
            )
            self.db.append_audit(
                actor, actor_role, "WORKLIST_GENERATED", "worklist", wl_id,
                None, "draft", f"week={discharge_week_start}, mode={mode}, cap={capacity}",
                cfg_ver, self.engine.version, conn=conn,
            )
            conn.commit()
        return {"worklist_id": wl_id, "status": "draft", "config_version": cfg_ver, "model_version": self.engine.version, "created_at": ts, **payload}

    def list_worklists(self, week: str | None = None) -> list[dict[str, Any]]:
        with self.db._connect() as conn:
            if week:
                rows = conn.execute(
                    "SELECT worklist_id, discharge_week_start, mode, capacity, waitlist_size, config_version, model_version, status, approved_by, approved_at, created_at FROM worklists WHERE discharge_week_start = ? ORDER BY created_at DESC",
                    (week,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT worklist_id, discharge_week_start, mode, capacity, waitlist_size, config_version, model_version, status, approved_by, approved_at, created_at FROM worklists ORDER BY created_at DESC LIMIT 50"
                ).fetchall()
        return [dict(r) for r in rows]

    def get_worklist(self, worklist_id: str) -> dict[str, Any]:
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM worklists WHERE worklist_id = ?", (worklist_id,)).fetchone()
            if not row:
                raise KeyError(f"Worklist not found: {worklist_id}")
        payload = json.loads(row["payload_json"])
        return {
            "worklist_id": row["worklist_id"],
            "status": row["status"],
            "approved_by": row["approved_by"],
            "approved_at": row["approved_at"],
            "config_version": row["config_version"],
            "model_version": row["model_version"],
            "created_at": row["created_at"],
            **payload,
        }

    def approve_worklist(self, worklist_id: str, actor: str, actor_role: str, note: str) -> dict[str, Any]:
        assert self.engine is not None
        ts = datetime.now(timezone.utc).isoformat()
        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM worklists WHERE worklist_id = ?", (worklist_id,)).fetchone()
            if not row:
                raise KeyError(f"Worklist not found: {worklist_id}")
            prev = row["status"]
            conn.execute(
                "UPDATE worklists SET status = 'approved', approved_by = ?, approved_at = ? WHERE worklist_id = ?",
                (actor, ts, worklist_id),
            )
            self.db.append_audit(
                actor, actor_role, "WORKLIST_APPROVED", "worklist", worklist_id,
                prev, "approved", note, row["config_version"], self.engine.version, conn=conn,
            )
            conn.commit()
        return self.get_worklist(worklist_id)

    def export_worklist_files(self, worklist_id: str) -> tuple[Path, Path]:
        wl = self.get_worklist(worklist_id)
        if wl.get("mode") != "operational":
            raise ValueError("Printable 1-page call list export is supported for operational worklists.")
        out_dir = self.paths.reports_dir / "exports"
        return export_monday_morning_call_list(
            wl, out_csv=out_dir / f"{worklist_id}.csv", out_pdf=out_dir / f"{worklist_id}.pdf",
            hospital_name=self.cfg["hospital_name"],
        )

    # ---------------------------- Interventions & Staff ----------------------------
    def list_interventions(self, week: str | None = None, status: str | None = None, role: str | None = None, page: int = 1, page_size: int = 50) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if week:
            clauses.append("discharge_week_start = ?")
            params.append(week)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if role:
            clauses.append("responsible_role = ?")
            params.append(role)
        where_sql = " AND ".join(clauses)
        offset = (max(1, page) - 1) * page_size
        with self.db._connect() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM interventions WHERE {where_sql}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM interventions WHERE {where_sql} ORDER BY is_primary DESC, updated_at DESC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
        return {"page": page, "page_size": page_size, "total": total, "items": [dict(r) for r in rows]}

    def act_on_intervention(
        self,
        recommendation_id: str,
        action: str,
        actor: str,
        actor_role: str,
        assigned_staff: str | None = None,
        reason: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        assert self.engine is not None
        action_to_status = {
            "approve": "approved",
            "reject": "rejected",
            "assign": "assigned",
            "reassign": "reassigned",
            "defer": "deferred",
            "contact_attempted": "contact_attempted",
            "contact_completed": "contact_completed",
            "contact_unsuccessful": "contact_unsuccessful",
            "follow_up_arranged": "follow_up_arranged",
            "escalate": "escalated",
            "complete": "completed",
            "close": "closed",
        }
        target_status = action_to_status[action]
        cfg_ver = str(self.cfg.get("version", "1.0.0"))
        pharm_avail = bool(self.cfg["staff"]["roles"]["pharmacist"]["available"])

        with self.db._connect() as conn:
            row = conn.execute("SELECT * FROM interventions WHERE recommendation_id = ?", (recommendation_id,)).fetchone()
            if not row:
                raise KeyError(f"Intervention not found: {recommendation_id}")
            prev_status = row["status"]
            if target_status not in INTERVENTION_TRANSITIONS.get(prev_status, set()):
                raise ValueError(f"Invalid intervention transition: {prev_status} -> {target_status}")

            # Safeguard: never assign pharmacist-only task to a nurse or when pharmacist is unavailable
            if target_status in ("assigned", "reassigned"):
                if not assigned_staff:
                    raise ValueError("assigned_staff is required for assign/reassign.")
                if row["responsible_role"] == "pharmacist":
                    if not pharm_avail:
                        raise ValueError("Pharmacist is currently unavailable; pharmacist medication reconciliation must be deferred, not assigned.")
                    if not assigned_staff.lower().startswith("pharmacist"):
                        raise ValueError("Pharmacist-specific intervention cannot be assigned to non-pharmacist staff.")

            if target_status in ("rejected", "closed", "deferred") and not (reason or note):
                raise ValueError(f"Action '{action}' requires a documented reason.")

            new_staff = assigned_staff if assigned_staff is not None else row["assigned_staff"]
            new_def = reason if target_status == "deferred" else row["deferred_reason"]
            new_notes = (row["notes"] + "\n" + note).strip() if note else row["notes"]
            ts = datetime.now(timezone.utc).isoformat()
            cur = conn.execute(
                """
                UPDATE interventions
                SET status = ?, assigned_staff = ?, deferred_reason = ?, notes = ?, version = version + 1, updated_at = ?
                WHERE recommendation_id = ? AND version = ?
                """,
                (target_status, new_staff, new_def, new_notes, ts, recommendation_id, row["version"]),
            )
            if cur.rowcount == 0:
                raise ConflictError("Concurrent modification detected on intervention record.")
            self.db.append_audit(
                actor, actor_role, f"INTERVENTION_{action.upper()}", "intervention", recommendation_id,
                prev_status, target_status, reason or note, cfg_ver, self.engine.version, conn=conn,
            )
            conn.commit()
            updated = dict(conn.execute("SELECT * FROM interventions WHERE recommendation_id = ?", (recommendation_id,)).fetchone())
        return updated

    def get_staff_summary(self, week: str | None = None) -> dict[str, Any]:
        roles_cfg = self.cfg["staff"]["roles"]
        enforce_limits = bool(self.cfg["staff"].get("enforce_staff_workload_limits", True))
        nurse_cap = int(roles_cfg.get("nurse", {}).get("max_weekly_patients", 22))
        pharm_cap = int(roles_cfg.get("pharmacist", {}).get("max_weekly_patients", 15))
        clauses = ["1=1"]
        params: list[Any] = []
        if week:
            clauses.append("discharge_week_start = ?")
            params.append(week)
        where_sql = " AND ".join(clauses)
        with self.db._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT assigned_staff, status, COUNT(*) AS tasks, COUNT(DISTINCT entity_patient_id) AS unique_patients
                FROM interventions
                WHERE {where_sql} AND assigned_staff IS NOT NULL
                GROUP BY assigned_staff, status
                """,
                params,
            ).fetchall()
            deferred_cnt = int(conn.execute(f"SELECT COUNT(*) FROM interventions WHERE {where_sql} AND status = 'deferred'", params).fetchone()[0])

            # Also include latest operational worklist slot counts so StaffPage reflects live call-list workload
            wl_row = None
            if week:
                wl_row = conn.execute(
                    "SELECT payload_json FROM worklists WHERE discharge_week_start = ? AND mode = 'operational' ORDER BY created_at DESC LIMIT 1",
                    (week,),
                ).fetchone()

        agg: dict[str, dict[str, Any]] = {}
        for i in range(1, max(1, int(roles_cfg.get("nurse", {}).get("count", 2))) + 1):
            slot = f"Nurse-{i}"
            agg[slot] = {"staff_member": slot, "role": "nurse", "unique_patients": 0, "total_tasks": 0, "pending_tasks": 0, "completed_tasks": 0, "max_weekly_patients": nurse_cap}
        for i in range(1, max(1, int(roles_cfg.get("pharmacist", {}).get("count", 1))) + 1):
            slot = f"Pharmacist-{i}"
            agg[slot] = {"staff_member": slot, "role": "pharmacist", "unique_patients": 0, "total_tasks": 0, "pending_tasks": 0, "completed_tasks": 0, "max_weekly_patients": pharm_cap}

        if wl_row:
            payload = json.loads(wl_row["payload_json"])
            for s in payload.get("selected", []):
                slot = str(s.get("assigned_staff_slot") or "Unassigned")
                entry = agg.setdefault(slot, {
                    "staff_member": slot,
                    "role": str(s.get("assigned_role", "nurse")),
                    "unique_patients": 0,
                    "total_tasks": 0,
                    "pending_tasks": 0,
                    "completed_tasks": 0,
                    "max_weekly_patients": pharm_cap if "Pharmacist" in slot else nurse_cap,
                })
                entry["unique_patients"] += 1
                entry["total_tasks"] += 1 + len(s.get("secondary_interventions", []))
                if "deferred" in slot.lower():
                    entry["pending_tasks"] += 1
                else:
                    entry["pending_tasks"] += 1
                if "DEFERRED" in slot:
                    deferred_cnt = max(deferred_cnt, entry["unique_patients"])

        for r in rows:
            slot = str(r["assigned_staff"])
            entry = agg.setdefault(slot, {
                "staff_member": slot,
                "role": "pharmacist" if "pharmacist" in slot.lower() else "nurse",
                "unique_patients": 0,
                "total_tasks": 0,
                "pending_tasks": 0,
                "completed_tasks": 0,
                "max_weekly_patients": pharm_cap if "pharmacist" in slot.lower() else nurse_cap,
            })
            if not wl_row:
                entry["unique_patients"] += int(r["unique_patients"])
                entry["total_tasks"] += int(r["tasks"])
            if r["status"] in ("pending_review", "approved", "assigned", "reassigned", "contact_attempted", "contact_unsuccessful"):
                entry["pending_tasks"] += int(r["tasks"]) if not wl_row else 0
            elif r["status"] in ("completed", "contact_completed", "follow_up_arranged"):
                entry["completed_tasks"] += int(r["tasks"])

        breakdown = []
        for item in agg.values():
            cap_val = max(1, int(item["max_weekly_patients"]))
            item["utilization_pct"] = round(min(100.0, (item["unique_patients"] / cap_val) * 100.0), 1)
            breakdown.append(item)

        return {
            "roles_config": roles_cfg,
            "enforce_staff_workload_limits": enforce_limits,
            "workload_limit_note": "Per-staff weekly patient limits are configurable operational guardrails (no cross-role pharmacist-to-nurse reassignment).",
            "deferred_interventions_count": deferred_cnt,
            "staff_breakdown": breakdown,
            "assignments": [dict(r) for r in rows],
        }

    # ---------------------------- Fairness, Impact, Model, Config ----------------------------
    def get_fairness_report(self) -> dict[str, Any]:
        p2 = json.loads((self.paths.reports_dir / "phase2_final_evaluation_and_production.json").read_text(encoding="utf-8"))
        p3 = json.loads((self.paths.reports_dir / "phase3_cds_summary.json").read_text(encoding="utf-8"))
        with self.db._connect() as conn:
            test_dem = {}
            for col in ("age", "sex", "payer_type"):
                if col == "age":
                    rows = conn.execute("""
                        SELECT CASE WHEN age < 40 THEN '<40' WHEN age < 60 THEN '40-59' WHEN age < 75 THEN '60-74' ELSE '75+' END AS grp,
                               COUNT(*) AS n, ROUND(AVG(calibrated_risk_score), 4) AS mean_predicted_risk
                        FROM encounters_index GROUP BY grp
                    """).fetchall()
                else:
                    rows = conn.execute(f"SELECT {col} AS grp, COUNT(*) AS n, ROUND(AVG(calibrated_risk_score), 4) AS mean_predicted_risk FROM encounters_index GROUP BY {col}").fetchall()
                test_dem[col] = [dict(r) for r in rows]

        return {
            "labeled_holdout_evaluation": {
                "cohort": p2["locked_holdout_evaluation"]["cohort"],
                "n_encounters": p2["locked_holdout_evaluation"]["n_encounters"],
                "subgroups_cal": p2["locked_holdout_evaluation"]["subgroups_cal"],
                "policy_comparison": p3["fairness_policy_comparison_holdout"],
                "policy_summary": p3.get("fairness_policy_comparison_oos", {}).get("policy_summary", {}),
            },
            "unlabeled_test_demographic_and_prediction_summary": {
                "cohort": "official_test_unlabeled_5486",
                "note": "Ground-truth outcomes are hidden for test.csv; only demographic counts and predicted probabilities are reported.",
                "groups": test_dem,
            },
        }

    def simulate_impact(
        self,
        discharge_week_start: str | None = None,
        capacity: int = 50,
        scenario: str = "moderate",
        contact_success_prob: float | None = None,
        relative_risk_reduction: float | None = None,
    ) -> dict[str, Any]:
        if scenario == "custom":
            if contact_success_prob is None or relative_risk_reduction is None:
                raise ValueError("Custom scenario requires contact_success_prob and relative_risk_reduction.")
            c_prob, rrr = contact_success_prob, relative_risk_reduction
        else:
            sc = self.cfg["impact_scenarios"][scenario]
            c_prob = contact_success_prob if contact_success_prob is not None else sc["contact_success_prob"]
            rrr = relative_risk_reduction if relative_risk_reduction is not None else sc["relative_risk_reduction"]

        with self.db._connect() as conn:
            if discharge_week_start:
                rows = conn.execute(
                    "SELECT MAX(calibrated_risk_score) AS r FROM encounters_index WHERE discharge_week_start = ? GROUP BY entity_patient_id ORDER BY r DESC LIMIT ?",
                    (discharge_week_start, capacity),
                ).fetchall()
                n_weeks = 1
                period_label = discharge_week_start
            else:
                weeks = [r["week"] for r in self.list_weeks()]
                rows = []
                for wk in weeks:
                    rows.extend(conn.execute(
                        "SELECT MAX(calibrated_risk_score) AS r FROM encounters_index WHERE discharge_week_start = ? GROUP BY entity_patient_id ORDER BY r DESC LIMIT ?",
                        (wk, capacity),
                    ).fetchall())
                n_weeks = len(weeks)
                period_label = f"all_{n_weeks}_test_weeks"

        risks = np.array([float(r["r"]) for r in rows], dtype=float)
        res = estimate_scenario_impact(risks, c_prob, rrr, f"{scenario}_{period_label}_K{capacity}")
        res["period"] = period_label
        res["n_weeks"] = n_weeks
        res["capacity_per_week"] = capacity
        res["weekly_avg_averted"] = round(res["estimated_readmissions_averted"] / max(1, n_weeks), 3)
        res["formula"] = "estimated_readmissions_averted = sum(calibrated_risk) * contact_success_prob * relative_risk_reduction"
        return res

    def get_public_summary(self) -> dict[str, Any]:
        """Non-PHI public model & validation summary for the unauthenticated landing page."""

        assert self.engine is not None
        p2_path = self.paths.reports_dir / "phase2_final_evaluation_and_production.json"
        p2 = json.loads(p2_path.read_text(encoding="utf-8")) if p2_path.exists() else {}
        primary_eval = p2.get("primary_26w_first_stay_evaluation") or p2.get("locked_holdout_evaluation") or {}
        selected_metrics = primary_eval.get("selected_v1_1_0_first_stay_oof_platt") or primary_eval.get("frozen_cb_d4_l2_10_cal") or {}
        baseline_metrics = primary_eval.get("baseline_logreg") or {}
        return {
            "hospital_name": self.cfg.get("hospital_name", "Chandrapuri District Hospital"),
            "model_version": self.engine.version,
            "calibration_method": self.engine.manifest.get("calibration_method"),
            "n_test_encounters": int(self.startup_stats.get("indexed_encounters", 5486)),
            "n_features": int(self.engine.manifest.get("n_features", 95)),
            "weekly_outreach_capacity": int(self.cfg.get("prioritization", {}).get("default_weekly_capacity", 50)),
            "primary_eval_cohort": primary_eval.get("cohort", "org_26w_first_stay"),
            "primary_score": selected_metrics.get("primary_score"),
            "baseline_primary_score": baseline_metrics.get("primary_score"),
            "ece": selected_metrics.get("ece"),
            "baseline_ece": baseline_metrics.get("ece"),
            "recall_at_50": selected_metrics.get("recall_at_50"),
            "local_demo_mode_enabled": False,
        }

    def get_model_verification_report(self) -> dict[str, Any]:
        assert self.engine is not None
        p2 = json.loads((self.paths.reports_dir / "phase2_final_evaluation_and_production.json").read_text(encoding="utf-8"))
        p3_gate = json.loads((self.paths.reports_dir / "phase3_production_verification.json").read_text(encoding="utf-8"))
        p1_lb = json.loads((self.paths.reports_dir / "phase1_leaderboard.json").read_text(encoding="utf-8"))
        return {
            "manifest": self.engine.manifest,
            "verification_gate": p3_gate,
            "primary_26w_first_stay_evaluation": p2.get("primary_26w_first_stay_evaluation", p2["locked_holdout_evaluation"]),
            "locked_holdout_evaluation": p2["locked_holdout_evaluation"],
            "phase1_leaderboard": p1_lb["leaderboard"],
            "reproduction_command": "python -m h3_readmission.phase2_finalize",
        }

    def update_config(
        self,
        actor: str,
        actor_role: str,
        default_weekly_capacity: int | None = None,
        reserve_waitlist_size: int | None = None,
        pharmacist_available: bool | None = None,
        nurse_count: int | None = None,
        nurse_max_weekly_patients: int | None = None,
        pharmacist_max_weekly_patients: int | None = None,
        enforce_staff_workload_limits: bool | None = None,
        preview_only: bool = False,
        reason: str = "Configuration update",
    ) -> dict[str, Any]:
        assert self.engine is not None
        proposed = json.loads(json.dumps(self.cfg))
        if default_weekly_capacity is not None:
            proposed["prioritization"]["default_weekly_capacity"] = default_weekly_capacity
        if reserve_waitlist_size is not None:
            proposed["prioritization"]["reserve_waitlist_size"] = reserve_waitlist_size
        if pharmacist_available is not None:
            proposed["staff"]["roles"]["pharmacist"]["available"] = pharmacist_available
        if nurse_count is not None:
            proposed["staff"]["roles"]["nurse"]["count"] = nurse_count
        if nurse_max_weekly_patients is not None:
            proposed["staff"]["roles"]["nurse"]["max_weekly_patients"] = nurse_max_weekly_patients
        if pharmacist_max_weekly_patients is not None:
            proposed["staff"]["roles"]["pharmacist"]["max_weekly_patients"] = pharmacist_max_weekly_patients
        if enforce_staff_workload_limits is not None:
            proposed["staff"]["enforce_staff_workload_limits"] = enforce_staff_workload_limits

        if preview_only:
            return {"preview_only": True, "proposed_config": proposed, "note": "Existing approved worklists remain unchanged."}

        prev_ver = str(self.cfg.get("version", "1.0.0"))
        parts = prev_ver.split(".")
        new_ver = f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}" if len(parts) == 3 and parts[2].isdigit() else f"{prev_ver}.1"
        proposed["version"] = new_ver
        self.cfg = proposed

        ts = datetime.now(timezone.utc).isoformat()
        with self.db._connect() as conn:
            conn.execute(
                "INSERT INTO config_snapshots(config_version, updated_by, reason, config_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (new_ver, actor, reason, json.dumps(proposed), ts),
            )
            self.db.append_audit(
                actor, actor_role, "CONFIG_UPDATED", "config", new_ver,
                prev_ver, new_ver, reason, new_ver, self.engine.version, conn=conn,
            )
            conn.commit()
        replanned = []
        if hasattr(self, "wearable_service") and self.wearable_service is not None:
            try:
                replanned = self.wearable_service.orchestrator.replan_for_environment_change(
                    reason=f"Config updated ({reason}; pharmacist_available={proposed['staff']['roles']['pharmacist']['available']})",
                    actor=actor,
                    actor_role=actor_role,
                )
            except Exception as exc:  # Preserve core config flow if agent subsystem is unavailable
                logging.getLogger(__name__).warning("Agent replanning skipped during config update: %s", exc)
        return {"preview_only": False, "config": self.cfg, "agent_replanned": replanned}

    # ---------------------------- Post-Prediction Outcomes (+1) & Shadow Retraining ----------------------------
    def record_post_discharge_outcome(
        self,
        *,
        encounter_id: str,
        arrival_status: str,
        reporting_status: str,
        symptom_trajectory: str,
        surgical_complication_flag: bool,
        observed_readmitted_30d: int | None,
        clinical_notes: str,
        actor: str,
        actor_role: str,
    ) -> dict[str, Any]:
        assert self.engine is not None
        ts = datetime.now(timezone.utc).isoformat()
        with self.db._connect() as conn:
            enc = conn.execute(
                """SELECT encounter_id, entity_patient_id, discharge_week_start, discharge_date,
                          date('now') < date(discharge_date, '+30 days') AS window_open
                   FROM encounters_index WHERE encounter_id = ?""",
                (encounter_id,),
            ).fetchone()
            if not enc:
                raise KeyError(f"Encounter not found: {encounter_id}")
            existing = conn.execute(
                "SELECT outcome_id FROM post_discharge_outcomes WHERE encounter_id = ?",
                (encounter_id,),
            ).fetchone()
            outcome_id = existing["outcome_id"] if existing else f"out-{uuid.uuid4().hex[:10]}"
            effective_readmit = observed_readmitted_30d
            if effective_readmit == 0 and arrival_status == "readmitted_unplanned":
                raise ValueError("An unplanned readmission conflicts with a negative 30-day outcome.")
            if effective_readmit is None and arrival_status == "readmitted_unplanned":
                within_window = conn.execute(
                    "SELECT date('now') BETWEEN date(?) AND date(?, '+30 days')",
                    (enc["discharge_date"], enc["discharge_date"]),
                ).fetchone()[0]
                if within_window:
                    effective_readmit = 1
            conn.execute(
                """
                INSERT INTO post_discharge_outcomes(
                    outcome_id, encounter_id, entity_patient_id, discharge_week_start,
                    arrival_status, reporting_status, symptom_trajectory,
                    surgical_complication_flag, observed_readmitted_30d, clinical_notes,
                    recorded_by, recorded_role, recorded_at, used_in_shadow_training
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(encounter_id) DO UPDATE SET
                    arrival_status = excluded.arrival_status,
                    reporting_status = excluded.reporting_status,
                    symptom_trajectory = excluded.symptom_trajectory,
                    surgical_complication_flag = excluded.surgical_complication_flag,
                    observed_readmitted_30d = excluded.observed_readmitted_30d,
                    clinical_notes = excluded.clinical_notes,
                    recorded_by = excluded.recorded_by,
                    recorded_role = excluded.recorded_role,
                    recorded_at = excluded.recorded_at,
                    used_in_shadow_training = CASE
                        WHEN post_discharge_outcomes.observed_readmitted_30d IS excluded.observed_readmitted_30d
                         AND post_discharge_outcomes.used_in_shadow_training = 1 THEN 1
                        ELSE 0
                    END
                """,
                (
                    outcome_id,
                    encounter_id,
                    enc["entity_patient_id"],
                    enc["discharge_week_start"],
                    arrival_status,
                    reporting_status,
                    symptom_trajectory,
                    int(bool(surgical_complication_flag)),
                    effective_readmit,
                    clinical_notes.strip(),
                    actor,
                    actor_role,
                    ts,
                ),
            )
            self.db.append_audit(
                actor,
                actor_role,
                "POST_DISCHARGE_OUTCOME_RECORDED",
                "encounter",
                encounter_id,
                None,
                f"arrival={arrival_status};reporting={reporting_status};symptoms={symptom_trajectory};readmit={effective_readmit}",
                clinical_notes or f"Recorded +1 post-discharge status ({symptom_trajectory})",
                str(self.cfg.get("version", "1.0.0")),
                self.engine.version,
                conn=conn,
            )
            conn.commit()
            saved = dict(conn.execute("SELECT * FROM post_discharge_outcomes WHERE encounter_id = ?", (encounter_id,)).fetchone())
        if effective_readmit is not None:
            if saved["used_in_shadow_training"]:
                training_status = "already_included"
            elif enc["window_open"]:
                training_status = "needs_confirmation" if effective_readmit == 0 else "awaiting_day_30"
            else:
                training_status = "queued"
            saved["shadow_retraining"] = {"status": training_status}
        return saved

    def get_cohort_recovery_pulse(self, week: str | None = None, limit: int = 80) -> dict[str, Any]:
        with self.db._connect() as conn:
            week_filter = "WHERE e.discharge_week_start = ?" if week else ""
            params: list[Any] = [week] if week else []
            rows = conn.execute(
                f"""
                SELECT e.encounter_id, e.patient_id, e.entity_patient_id, e.discharge_date, e.discharge_week_start,
                       e.department, e.primary_dx_norm, e.calibrated_risk_score, e.n_discharge_medications,
                       e.prior_admissions_6m,
                       o.arrival_status, o.reporting_status, o.symptom_trajectory,
                       o.surgical_complication_flag, o.observed_readmitted_30d, o.clinical_notes AS outcome_notes,
                       o.recorded_at AS outcome_recorded_at,
                       (SELECT MAX(me.status) FROM monitoring_enrollments me WHERE me.encounter_id = e.encounter_id) AS enrollment_status,
                       (SELECT COUNT(*) FROM patient_checkins pc JOIN monitoring_enrollments me ON me.enrollment_id = pc.enrollment_id
                        WHERE me.encounter_id = e.encounter_id AND pc.provenance = 'synthetic') AS synthetic_checkin_count,
                       (SELECT MIN(pc.feeling_score) FROM patient_checkins pc JOIN monitoring_enrollments me ON me.enrollment_id = pc.enrollment_id
                        WHERE me.encounter_id = e.encounter_id AND pc.provenance = 'synthetic') AS lowest_feeling_score
                FROM encounters_index e
                LEFT JOIN post_discharge_outcomes o ON o.encounter_id = e.encounter_id
                {week_filter}
                ORDER BY
                    CASE WHEN o.symptom_trajectory = 'worsening' OR o.arrival_status = 'readmitted_unplanned' THEN 0 ELSE 1 END ASC,
                    CASE WHEN o.outcome_id IS NOT NULL THEN 0 ELSE 1 END ASC,
                    e.calibrated_risk_score DESC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()

            coming_counts = {"expected_followup": 0, "arrived_clinic": 0, "readmitted_unplanned": 0, "completed_home": 0}
            reporting_counts = {"reporting_active": 0, "manual_checkin": 0, "silent_nonreporting": 0}
            worsening_patients: list[dict[str, Any]] = []
            items: list[dict[str, Any]] = []

            for r in rows:
                d = dict(r)
                cat = classify_clinical_risk_category(
                    {
                        "primary_dx_norm": d.get("primary_dx_norm", ""),
                        "primary_dx_cat3": str(d.get("primary_dx_norm", ""))[:3],
                        "department": d.get("department", ""),
                        "n_discharge_medications": d.get("n_discharge_medications", 0),
                        "prior_admissions_6m": d.get("prior_admissions_6m", 0),
                    },
                    {"department": d.get("department", ""), "primary_dx_code": d.get("primary_dx_norm", "")},
                    float(d.get("calibrated_risk_score", 0.0)),
                )
                d["clinical_risk_category"] = cat
                arr = d.get("arrival_status") or "expected_followup"
                coming_counts[arr] = coming_counts.get(arr, 0) + 1

                if d.get("reporting_status"):
                    rep_st = d["reporting_status"]
                elif int(d.get("synthetic_checkin_count") or 0) > 0:
                    rep_st = "reporting_active"
                else:
                    rep_st = "silent_nonreporting"
                d["effective_reporting_status"] = rep_st
                reporting_counts[rep_st] = reporting_counts.get(rep_st, 0) + 1

                traj = d.get("symptom_trajectory")
                if not traj and d.get("lowest_feeling_score") is not None and int(d["lowest_feeling_score"]) <= 2:
                    traj = "worsening"
                d["effective_symptom_trajectory"] = traj or "unreported"

                if d["effective_symptom_trajectory"] == "worsening" or arr == "readmitted_unplanned" or d.get("surgical_complication_flag"):
                    worsening_patients.append(d)
                items.append(d)

        return {
            "week": week,
            "total_evaluated": len(items),
            "coming_summary": coming_counts,
            "reporting_summary": reporting_counts,
            "worsening_count": len(worsening_patients),
            "worsening_patients": worsening_patients,
            "items": items,
        }

    def get_shadow_training_status(self) -> dict[str, Any]:
        assert self.engine is not None
        with self.db._connect() as conn:
            total_outcomes = int(conn.execute("SELECT COUNT(*) FROM post_discharge_outcomes").fetchone()[0])
            labeled = int(conn.execute("SELECT COUNT(*) FROM post_discharge_outcomes WHERE observed_readmitted_30d IS NOT NULL").fetchone()[0])
            readmitted = int(conn.execute("SELECT COUNT(*) FROM post_discharge_outcomes WHERE observed_readmitted_30d = 1").fetchone()[0])
            worsening = int(conn.execute("SELECT COUNT(*) FROM post_discharge_outcomes WHERE symptom_trajectory = 'worsening'").fetchone()[0])
            pending = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*) FROM post_discharge_outcomes o
                    JOIN encounters_index e ON e.encounter_id = o.encounter_id
                    WHERE {TRAINING_OUTCOME} AND o.used_in_shadow_training = 0
                    """
                ).fetchone()[0]
            )
            runs = [
                dict(r)
                for r in conn.execute("SELECT * FROM shadow_training_runs ORDER BY created_at DESC LIMIT 10").fetchall()
            ]
        return {
            "frozen_production_model": self.engine.version,
            "frozen_production_intact": True,
            "total_post_discharge_outcomes": total_outcomes,
            "labeled_plus_one_outcomes": labeled,
            "plus_one_readmitted_count": readmitted,
            "worsening_symptom_count": worsening,
            "pending_plus_one_for_retrain": pending,
            "runs": runs,
        }

    def train_due_outcomes(self) -> None:
        with self.db._connect() as conn:
            pending = conn.execute(
                f"""
                SELECT 1 FROM post_discharge_outcomes o
                JOIN encounters_index e ON e.encounter_id = o.encounter_id
                WHERE {TRAINING_OUTCOME} AND o.used_in_shadow_training = 0
                LIMIT 1
                """
            ).fetchone()
        if pending:
            self.run_shadow_retraining(actor="outcome-worker", actor_role="system", pending_only=True)

    def run_shadow_retraining(
        self,
        *,
        actor: str,
        actor_role: str,
        max_base_rows: int = 1200,
        plus_one_weight: float = 3.0,
        reason: str = "Shadow retrain with mature +1 outcomes",
        pending_only: bool = False,
    ) -> dict[str, Any]:
        # Lock a separate SQLite file so fitting never holds a write lock on clinical records.
        lock_path = self.db_path.with_name(f"{self.db_path.name}.training-lock")
        with closing(sqlite3.connect(lock_path, timeout=0)) as lock:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower():
                    if pending_only:
                        return {"status": "already_running"}
                    raise ConflictError("A shadow training run is already in progress.") from exc
                raise
            return self._fit_shadow_candidate(
                actor=actor,
                actor_role=actor_role,
                max_base_rows=max_base_rows,
                plus_one_weight=plus_one_weight,
                reason=reason,
                pending_only=pending_only,
            )

    def _fit_shadow_candidate(
        self,
        *,
        actor: str,
        actor_role: str,
        max_base_rows: int = 1200,
        plus_one_weight: float = 3.0,
        reason: str,
        pending_only: bool,
    ) -> dict[str, Any]:
        assert self.engine is not None
        if not self.paths.train_csv.exists() or not self.paths.train_labels_csv.exists():
            raise FileNotFoundError("Base training dataset is required for shadow retraining.")

        with self.db._connect() as conn:
            plus_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT o.*, e.record_json, ore.raw_row_json
                    FROM post_discharge_outcomes o
                    JOIN encounters_index e ON e.encounter_id = o.encounter_id
                    LEFT JOIN onboarded_raw_encounters ore ON ore.encounter_id = o.encounter_id
                    WHERE {TRAINING_OUTCOME}
                    ORDER BY o.recorded_at ASC
                    """
                ).fetchall()
            ]

        if pending_only and not any(not row["used_in_shadow_training"] for row in plus_rows):
            return {"status": "up_to_date"}
        if not plus_rows:
            raise ValueError("Shadow training requires at least one labeled encounter whose 30-day window has closed.")

        import joblib
        from catboost import CatBoostClassifier
        from sklearn.metrics import brier_score_loss, roc_auc_score
        from sklearn.model_selection import GroupShuffleSplit

        raw_train = pd.read_csv(self.paths.train_csv, dtype={"encounter_id": str, "patient_id": str})
        if "unplanned_30d" not in raw_train.columns:
            labels_train = pd.read_csv(self.paths.train_labels_csv, dtype={"encounter_id": str})
            merged_base = raw_train.merge(labels_train[["encounter_id", "unplanned_30d"]], on="encounter_id", how="inner")
        else:
            merged_base = raw_train.copy()
        merged_base = merged_base.dropna(subset=["unplanned_30d"])
        if len(merged_base) > max_base_rows:
            merged_base = merged_base.sample(n=max_base_rows, random_state=42)

        raw_test_lookup: dict[str, dict[str, Any]] = {}
        missing_raw_ids = [r["encounter_id"] for r in plus_rows if not r.get("raw_row_json")]
        if missing_raw_ids and self.paths.test_csv.exists():
            test_df = pd.read_csv(self.paths.test_csv, dtype={"encounter_id": str, "patient_id": str})
            sub_df = test_df[test_df["encounter_id"].isin(set(missing_raw_ids))]
            raw_test_lookup = {str(row["encounter_id"]): row.to_dict() for _, row in sub_df.iterrows()}

        plus_raw_records: list[dict[str, Any]] = []
        plus_targets: list[int] = []
        trained_rows: list[dict[str, Any]] = []
        for r in plus_rows:
            raw_obj: dict[str, Any] | None = None
            if r.get("raw_row_json"):
                raw_obj = json.loads(r["raw_row_json"])
            elif r["encounter_id"] in raw_test_lookup:
                raw_obj = dict(raw_test_lookup[r["encounter_id"]])
            if raw_obj is None:
                continue
            raw_obj["unplanned_30d"] = int(r["observed_readmitted_30d"])
            trained_rows.append(r)
            plus_raw_records.append(raw_obj)
            plus_targets.append(int(r["observed_readmitted_30d"]))

        if pending_only and not any(not row["used_in_shadow_training"] for row in trained_rows):
            return {"status": "waiting_for_usable_features"}
        if not plus_raw_records:
            raise ValueError("Unable to resolve raw feature rows for recorded +1 outcomes.")

        plus_df = pd.DataFrame(plus_raw_records)
        base_targets = merged_base["unplanned_30d"].astype(int).tolist()
        drop_target_cols = ["unplanned_30d", "readmitted_30d", "readmission_type"]
        base_features_df = merged_base.drop(columns=drop_target_cols, errors="ignore")
        plus_features_df = plus_df.drop(columns=drop_target_cols, errors="ignore")

        combined_raw = pd.concat([base_features_df, plus_features_df], ignore_index=True)
        for col in REQUIRED_INPUT_COLS:
            if col not in combined_raw.columns:
                combined_raw[col] = np.nan

        feat_df, _ = self.engine.validate_and_prepare(combined_raw)
        comp_wrapper = self.engine.components[0]["model"]
        X_all = comp_wrapper._prepare_X(feat_df, fit=False)
        y_all = np.array(base_targets + plus_targets, dtype=int)
        weights = np.array([1.0] * len(base_targets) + [float(plus_one_weight)] * len(plus_targets), dtype=float)

        # Keep all confirmed new labels in fitting. Evaluate on separate historical patient groups.
        plus_ids = {str(row.get("patient_id")) for row in plus_raw_records}
        base_ids = merged_base["patient_id"].astype(str).reset_index(drop=True)
        available = np.flatnonzero(~base_ids.isin(plus_ids).to_numpy())
        split = GroupShuffleSplit(n_splits=1, test_size=.2, random_state=42)
        _, validation = next(split.split(available, groups=base_ids.iloc[available]))
        val_idx = available[validation]
        validation_patients = set(base_ids.iloc[val_idx])
        base_fit = np.flatnonzero(~base_ids.isin(validation_patients).to_numpy())
        train_idx = np.concatenate((base_fit, np.arange(len(base_targets), len(y_all))))
        X_tr, X_val = X_all.iloc[train_idx], X_all.iloc[val_idx]
        y_tr, y_val, w_tr = y_all[train_idx], y_all[val_idx], weights[train_idx]
        cat_idx = [X_all.columns.get_loc(c) for c in comp_wrapper.cat_cols]
        shadow_cb = CatBoostClassifier(
            iterations=180,
            depth=4,
            learning_rate=0.05,
            l2_leaf_reg=10.0,
            random_seed=42,
            verbose=0,
            thread_count=2,
            allow_writing_files=False,
        )
        shadow_cb.fit(X_tr, y_tr, cat_features=cat_idx, sample_weight=w_tr)
        val_probs = shadow_cb.predict_proba(X_val, thread_count=2)[:, 1]
        auc = round(float(roc_auc_score(y_val, val_probs)), 4) if len(np.unique(y_val)) > 1 else None
        brier = round(float(brier_score_loss(y_val, val_probs)), 4)

        shadow_dir = self.db_path.parent / "shadow_models"
        shadow_dir.mkdir(parents=True, exist_ok=True)
        run_id = f"shadow-{uuid.uuid4().hex[:10]}"
        ts = datetime.now(timezone.utc).isoformat()
        model_path = shadow_dir / f"{run_id}.joblib"
        joblib.dump(
            {
                "run_id": run_id,
                "created_at": ts,
                "base_version": self.engine.version,
                "n_base_rows": len(base_fit),
                "n_plus_one_rows": len(plus_targets),
                "plus_one_weight": plus_one_weight,
                "shadow_auc_roc": auc,
                "shadow_brier": brier,
                "model": shadow_cb,
                "feature_cols": list(X_all.columns),
            },
            model_path,
        )

        n_readmit_plus = int(sum(plus_targets))
        with self.db._connect() as conn:
            conn.execute(
                """
                INSERT INTO shadow_training_runs(
                    run_id, created_at, triggered_by, n_base_rows, n_plus_one_rows,
                    n_plus_one_readmitted, shadow_auc_roc, shadow_brier, model_path, status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?)
                """,
                (
                    run_id,
                    ts,
                    actor,
                    len(base_fit),
                    len(plus_targets),
                    n_readmit_plus,
                    auc,
                    brier,
                    str(model_path),
                    reason,
                ),
            )
            conn.executemany(
                """UPDATE post_discharge_outcomes SET used_in_shadow_training = 1
                   WHERE encounter_id = ? AND recorded_at = ? AND observed_readmitted_30d = ?""",
                [(r["encounter_id"], r["recorded_at"], r["observed_readmitted_30d"]) for r in trained_rows],
            )
            self.db.append_audit(
                actor,
                actor_role,
                "SHADOW_MODEL_RETRAINED",
                "shadow_model",
                run_id,
                self.engine.version,
                run_id,
                f"Trained shadow candidate on {len(base_fit)} base + {len(plus_targets)} (+1) rows (readmitted={n_readmit_plus}); frozen {self.engine.version} preserved.",
                str(self.cfg.get("version", "1.0.0")),
                self.engine.version,
                conn=conn,
            )
            conn.commit()

        return {
            "run_id": run_id,
            "created_at": ts,
            "frozen_production_model": self.engine.version,
            "frozen_production_intact": True,
            "n_base_rows": len(base_fit),
            "n_plus_one_rows": len(plus_targets),
            "n_plus_one_readmitted": n_readmit_plus,
            "plus_one_weight": plus_one_weight,
            "shadow_auc_roc": auc,
            "shadow_brier": brier,
            "model_path": str(model_path),
            "status": "completed",
        }
