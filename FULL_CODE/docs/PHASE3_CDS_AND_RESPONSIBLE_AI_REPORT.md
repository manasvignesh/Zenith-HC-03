> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# ZENITH'26 HC-03 — Phase 3 Clinical Decision Support, Explainability, Safety & Responsible AI Report

All outputs below are generated offline from the frozen `h3_prod_v1.0.0` model (`models/production/production_model.joblib`) and persisted in [phase3_production_verification.json](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/phase3_production_verification.json) and [phase3_cds_summary.json](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/phase3_cds_summary.json).

---

## 1. Production Verification Gate
- **Artifact SHA-256 verified:** `0684f7f5f38fd3198e32f718fb006c382f9a0fbd4adaffce90659c4bf219ea7d`
- **Feature schema exact match:** 95/95 features match `get_feature_columns()`.
- **Reload determinism:** `reload_determinism_ok = true` (`atol <= 1e-12`).
- **Submission integrity:** `submission/H3_predictions.csv` matches recomputed batch predictions with `max_submission_diff = 0.0`.
- **Single vs Batch distinction:** Single-encounter predictions match unharmonized batch predictions (`single_vs_unharmonized_batch_ok = true`) and explicitly disclose that standalone single-encounter calls lack batch duplicate context (`278` test encounters adjusted by batch `HIGH`-confidence duplicate harmonization).

---

## 2. Patient Intelligence & Faithful Explanations ([patient_intelligence.py](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/src/h3_readmission/patient_intelligence.py))
Every discharge is represented as a `PatientIntelligenceRecord` separating `source_observations`, `cleaned_values`, `inferred_attributes`, `model_predictions`, `explanations`, `safety`, `interventions`, and `workflow_status`.
Explanations separate:
1. **Observed patient facts** (human-readable verified fields).
2. **Model-associated risk contributors** (TreeSHAP log-odds in raw CatBoost space, explicitly distinct from calibrated probability and non-causal).
3. **Missing or uncertain information** (missing labs, unrecorded follow-up, ambiguous creatinine).
4. **Possible care coordination opportunities** (primary & secondary clinician-reviewed rules).

---

## 3. Evidence-Backed Intervention Registry ([interventions.py](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/src/h3_readmission/interventions.py))
Grounded in transitional care literature (Project RED / Coleman Care Transitions Intervention):

| Rule ID | Category | Trigger Condition | Responsible Role | Human Review |
|---|---|---|---|---|
| `RULE-INT-001` | Clinician escalation | `is_lama_dama == 1` | Nurse | Required |
| `RULE-INT-002` | Pharmacist medication reconciliation | `n_discharge_medications >= 8` | Pharmacist (or Nurse if unavailable) | Required |
| `RULE-INT-003` | Follow-up appointment coordination | `followup_scheduled_clean == "N"` | Nurse | Required |
| `RULE-INT-004` | Discharge instruction clarification | `followup_scheduled_clean == "UNKNOWN"` (verifies missingness) | Nurse | Required |
| `RULE-INT-005` | Nurse outreach (continuity review) | `prior_admissions_6m >= 2` or (`HF/CKD` & `risk >= 0.15`) | Nurse | Required |
| `RULE-INT-006` | Home visit eligibility assessment | Explicitly enabled & `age >= 75` & (`comorb >= 2` or `meds >= 8`) | Nurse | Required |
| `RULE-INT-007` | Nurse outreach (standard) | Selected on call list without above triggers | Nurse | Required |

- **26-week test distribution (1,300 selected patients):** Pharmacist med reconciliation (`743`), Clinician escalation (`201`), Follow-up coordination (`166`), Nurse outreach (`114`), Discharge instruction clarification (`76`).

---

## 4. Official vs Operational Prioritization & Monday Morning Call List
- **Official mode (`select_official_top_k_encounters`):** Ranks encounters by calibrated `risk_score`, top-50 per week (matches `evaluate.py`).
- **Operational mode (`build_operational_weekly_call_list`):** Selects up to `50` **unique `entity_patient_id`s** per Monday–Sunday week, collapsing `HIGH`-confidence duplicate registrations (preserving all source `encounter_id`s) while keeping `MEDIUM`-confidence duplicates separate and flagged for human identity review.
- **Sample week (`2025-11-24`):** `210` encounters → `206` unique entities (`4` HIGH duplicates collapsed) → `50` selected + `15` waitlist. Staff workload: `50` unique patients contacted (`Nurse-1: 15`, `Nurse-2: 14`, `Pharmacist-1: 21`), `91` total tasks (primary + secondary).
- **Exports:** [monday_morning_call_list_2025-11-24.pdf](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/monday_morning_call_list_2025-11-24.pdf) (1-page printable A4 landscape) and [monday_morning_call_list_2025-11-24.csv](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/monday_morning_call_list_2025-11-24.csv).

---

## 5. Clinical Safety, Persistent Workflow & Audit History
- **Safety Layer ([safety.py](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/src/h3_readmission/safety.py)):** Independent of ML risk score—flags critical labs (`Hb < 7.0`, `K+ > 5.5` or `< 3.0`, `Na+ < 125`, `Cr > 3.0`), LAMA/DAMA, ambiguous creatinine `(20–35]`, unseen DX, missing critical info, and `MEDIUM` duplicate identity warnings. Never acts as emergency triage.
- **Workflow ([workflow.py](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/src/h3_readmission/workflow.py)):** SQLite state machine (`pending_review` → `approved` → `assigned` → `contact_attempted` → `contact_completed` → `intervention_completed` / `closed_with_reason`) with SHA-256 hash-chained append-only `audit_log` (`is_simulated = 1`).

---

## 6. Impact Estimation & Fairness Audit
- **26-week test impact scenarios (1,300 selected patients, sum of calibrated risk = `212.018` expected unplanned readmissions):**
  - **Conservative** (`65%` reach, `12%` RRR): **`16.537`** averted (`0.636`/week)
  - **Moderate** (`75%` reach, `18%` RRR): **`28.622`** averted (`1.101`/week)
  - **Optimistic** (`85%` reach, `25%` RRR): **`45.054`** averted (`1.733`/week)
  - Capacity sensitivity (`moderate`): `K=25` → `19.289`; `K=50` → `28.622`; `K=75` → `34.927`.
- **Fairness policy comparison (`protected_holdout`):** Reserving 5 slots/week for `<40` increases `<40` call-list share (`7.08%` → `10.62%`) without reducing `40-59`, `60-74`, or `75+` recall (`0.5000`, `0.7447`, `0.8108`), though `<40` recall remained `0.2683` because `<40` readmissions are rare (`3.27%`) and less predictable from static discharge summaries.

---

## 7. Surprise Challenge Readiness ([cds_config.yaml](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/configs/cds_config.yaml))
- `K=35` capacity simulation: `35` unique patients (`Nurse-1: 11`, `Nurse-2: 11`, `Pharmacist-1: 13`, `67` total tasks).
- `Pharmacist unavailable` simulation: `50` unique patients cleanly re-routed to nurses (`Nurse-1: 25`, `Nurse-2: 25`, `91` total tasks).
