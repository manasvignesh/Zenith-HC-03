# HC-03 Scope, Compliance Review & Requirements Traceability Matrix

Aligned strictly with **ZENITH'26 Prototype Building Guidelines** (`prototype building guidelines.pdf`) and **Problem Statement ID: HC-03 ("Predicting the 30-Day Readmission, And Doing Something About It")** (`4248914e-fd33-4a64-9fd6-79445d8f43a1 (1).pdf`, p. 4).

---

## 1. Core Architectural Guardrails & Compliance Summary

| Compliance Guardrail | Verification Status | Implementation / Evidence |
| :--- | :--- | :--- |
| Primary objective preserved (30-day readmission prediction & 50-patient/week ranked outreach) | **PASS** | `FULL_CODE/src/h3_readmission/engine.py`, `api/service.py`, `submission/H3_predictions.csv` (5,486 rows unchanged). |
| Frozen CatBoost model `h3_prod_v1.1.0`, calibration, evaluation pipeline, and official submission unchanged | **PASS** | SHA-256 verified against `phase6_submission_preflight.json`; `submission_preflight.py` `max_abs_diff = 0.0`. |
| Wearable data influences operational review priorities without fabricating clinical risk probabilities | **PASS** | `wearables/agent_orchestrator.py` computes an explicitly labeled *"Unvalidated operational priority indicator"*; `calibrated_risk_score` remains frozen. |
| Discharge-time prediction clearly separated from post-discharge telemetry | **PASS** | `RecoveryMonitoringPage.tsx` displays `Frozen Discharge CatBoost Risk (unchanged)` in a distinct card/column alongside `Official Rank` vs `Operational Indicator (Unvalidated)`. |
| 50-patient weekly outreach capacity constraint strictly enforced | **PASS** | Official worklist caps selection at `50`; agent checks `check_weekly_outreach_capacity`, refuses silent displacement (`displaces_approved_patient=false`), and returns `409 Conflict` if `apply_to_worklist=True` overflows 50. |
| Staff eligibility, role boundaries, human approval, and clinical safety | **PASS** | Config updates require `admin` RBAC; proposal approvals require `reviewer` (`clinical_reviewer`) RBAC; unavailable pharmacist triggers `DEFERRED-PHARMACIST` (never reassigned to nurses); agents never diagnose, prescribe, or perform emergency triage. |
| Personal `hardware_test` telemetry isolated from synthetic data, model training & official submission | **PASS** | Cross-provenance mixing rejected (`400 Bad Request` in `wearables/service.py`); physical `FB BSW052` measurements stay in local runtime SQLite `telemetry_measurements(provenance='hardware_test')`, never in datasets, CatBoost training, or `submission/`. |
| Standard care preserved for patients without wearables | **PASS** | Official `WorklistsPage` / CatBoost ranking ignores wearable enrollment; `wearables/priority-queue` runs a live `fairness_allocation_audit` comparing enrolled vs non-wearable top-50 allocation rates. |
| Core HC-03 remains functional if wearable/mobile/agent subsystem is unavailable | **PASS** | `H3_ENABLE_WEARABLES=0` (and `try/except` in `app.py` / `api/service.py`) lets core HC-03 boot cleanly and generate 50-patient worklists without wearable modules. |
| Only verified wearable capabilities advertised | **PASS** | `MoyoungBleAdapter` advertises only hardware-verified `FB BSW052` capabilities (`battery`, `live_steps`, `step_history`, `hr_history_5min`, `hr_spot_history`, `spo2_history`, `spo2_on_demand`); live continuous HR streaming and watch sleep staging are explicitly excluded. |
| Modular & configurable for confidential on-site surprise requirements | **PASS** | `config/policy.json`, live versioned `Config` (`/api/v1/config/update` triggering `replan_for_environment_change`), standalone `wearables/` router, and `WearableAdapter` interface. |
| Third-party repository license obligations respected | **PASS** | Only MIT (`OpenWrist`) and Apache-2.0 (`androidx.health.connect`) code used with attribution preserved; zero AGPL-3.0 (`Gadgetbridge*`, `open-health-sync`) or unlicensed (`DaFit_open`) code copied. |

---

## 2. Requirements Traceability Matrix

### Category 1: Mandatory HC-03 Requirements (Official Problem Statement)

| Feature / Requirement | Source Specification | Implementation Location | Verification Status |
| :--- | :--- | :--- | :--- |
| Calibrated 30-day readmission risk per patient (`h3_prod_v1.1.0`, 95 features) | HC-03 Deliverable #1 | `h3_readmission/engine.py`, `features.py`, `models/production/` | **Verified** (`max_abs_diff = 0.0`, 5,486 rows) |
| Official evaluation (`AUC-PR + recall@50 - calibration error`) | HC-03 Deliverable #2 | `evaluate_sha256` (`phase6_submission_preflight.json`), `scripts/submission_preflight.py` | **Verified** (`evaluate_sha256` unchanged) |
| Messy data handling (~15% missing labs, informative missingness, duplicates, ICD normalization) | HC-03 Resources & Assumptions | `h3_readmission/clean.py`, `patient_intelligence.py`, `dedup.py` | **Verified** (existing pytest Phase 1–2) |
| Per-patient nurse-actionable risk drivers (SHAP + clinical phrasing) | HC-03 Deliverable #3 | `patient_intelligence.py`, `PrioritizationPage` / `PatientsPage` | **Verified** (existing pytest Phase 2–4) |
| Required bias audit across age, sex, and payer type + mitigation | HC-03 Deliverable #4 | `h3_readmission/fairness.py`, `InsightsPage` / `/api/v1/fairness` | **Verified** (existing pytest + API) |
| Ranked "Monday morning call list" capped at 50 patients/week + averted readmissions estimate | HC-03 Constraint & Deliverable #5 | `api/service.py`, `WorklistsPage` / `PriorityPatientsPage`, CSV/PDF export, `impact.py` | **Verified** (existing pytest + `409` cap guard) |
| Tamper-evident audit history & role-based human sign-off (`coordinator`, `reviewer`, `admin`, `nurse`, `pharmacist`) | ZENITH'26 Clinical Governance & Prototype Guidelines | `api/auth.py`, `api/storage.py`, `AuditHistoryPage` | **Verified** (SHA-256 chain `VALID`, RBAC tested) |

### Category 2: Official Stretch Goal

| Feature / Requirement | Source Specification | Implementation Location | Verification Status |
| :--- | :--- | :--- | :--- |
| Intervention-type recommendation per patient (pharmacist call vs. nurse outreach vs. home visit / appointment booking) with rationale | HC-03 Stretch Goal | `patient_intelligence.py` (`rules_interventions`), `api/service.py` (`/interventions`), `CareJourneyPage` / `StaffWorkloadPage` | **Verified** (existing Phase 3–4 tests + `Pharmacist medication reconciliation` routing) |

### Category 3: Supporting Innovations (Wearable, Longitudinal Intelligence & Agentic Extension)

| Feature / Innovation | Purpose Relative to HC-03 | Implementation Location | Verification Status |
| :--- | :--- | :--- | :--- |
| Isolated longitudinal wearable schema (10 tables) | Separates post-discharge recovery data & agent workflow from frozen discharge predictions | `FULL_CODE/src/h3_readmission/wearables/storage_ext.py` | **Verified** (`pytest` + live SQLite) |
| Token-scoped enrollment & granular patient consent (`HC3-XXXX-YYYY`, pause/revoke) | Ensures patients only access their own monitoring session and control data sharing | `wearables/auth_patient.py`, `wearables/routes.py`, `patient_app/.../MainActivity.kt` | **Verified** (403 cross-scope test + live Samsung phone enroll) |
| Modular `WearableAdapter` framework (`MoyoungBleAdapter`, `StandardBleSigAdapter`, `HealthConnectAdapter`, `SyntheticTelemetryAdapter`, `HealthKitContractStub`) | Enables real smartwatch sync (`FB BSW052`), Health Connect interoperability, and isolated synthetic demos | `FULL_CODE/patient_app/app/src/main/java/com/hc03/patient/wearable/` | **Verified** (4 Android JUnit tests + live `FB BSW052` BLE sync of 32 records) |
| Longitudinal recovery intelligence engine (`policy_version 1.0.0`, quiet vs mixed HR, missing vs zero separation, stale detection) | Summarizes post-discharge changes & evidence cleanly into grounded daily/weekly reports | `wearables/recovery_engine.py`, `RecoveryMonitoringPage.tsx` | **Verified** (`pytest` + live browser + phone) |
| Event-driven agent orchestrator (13 typed tools, deterministic planner, bounded retries, dedup, `DEFERRED-PHARMACIST` replanning) | Adapts operational care-review proposals and respects staff availability & 50-patient cap | `wearables/agent_orchestrator.py`, `AgentActivityPage.tsx` | **Verified** (`pytest` + live browser Config->Agent Replan->Reviewer Approval) |
| Recovery-aware operational queue & wearable fairness audit | Surfaces wearable-flagged patients for human review while preserving standard non-wearable care | `wearables/service.py` (`/priority-queue`), `RecoveryMonitoringPage.tsx` | **Verified** (`pytest` + live browser + dual-stream contrast check) |

### Category 4: Out-of-Scope Functionality (Removed, Disabled, or Strictly Blocked)

| Out-of-Scope Area | Decision / Control Applied | Implementation Proof |
| :--- | :--- | :--- |
| General fitness calories tracking (`calories_kcal`) | **Removed** from backend `TelemetryMeasurementIn`, `recovery_engine.py`, and `wearables/service.py` ingestion filtering (422 validation error if submitted) | `wearables/schemas.py`, verified by `test_core_hc03_resilient_when_wearables_disabled_and_out_of_scope_rejected` |
| Workout / sports tracking summaries (`WORKOUT_SUMMARIES` / `0x37` workouts) | **Removed** unused `WORKOUT_SUMMARIES` capability from `WearableModels.kt`; protocol probe `0x37` excluded from mobile ingestion | `patient_app/.../WearableModels.kt` |
| Clinical sleep staging / polysomnography (`sleep_stage`) | **Removed** from telemetry ingestion schema; any movement-derived `sleep_duration_min` displays explicit disclaimer | `wearables/schemas.py`, `recovery_engine.py` |
| Continuous real-time HR / emergency ECG alerting | **Excluded & Blocked** — continuous HR (`0x68`) remains unverified and disabled; mobile UI displays prominent non-emergency banner | `MoyoungBleAdapter.kt`, `MainActivity.kt` |
| Autonomous diagnosis, prescribing, medication changes, or clinical care cancellation | **Blocked** — agent restricted to typed read/proposal tools and requires `clinical_reviewer` RBAC human approval | `wearables/agent_orchestrator.py`, `wearables/routes.py` |
| Using wearable fields to overwrite frozen CatBoost readmission probability | **Blocked** — CatBoost engine inputs frozen at 95 discharge features; `priority_indicator` explicitly separated & labeled unvalidated | `RecoveryMonitoringPage.tsx`, `submission_preflight.py` |
| Telemedicine video/chat, insurance billing, or unrelated EHR/hospital workflows | **Not implemented** — strictly excluded from scope | N/A |
