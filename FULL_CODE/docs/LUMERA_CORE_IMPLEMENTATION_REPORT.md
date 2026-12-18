# HC-03 Lumera Core Backend — Implementation & Team Integration Report

**Branch:** `feature/lumera-core` (checkpoint tag before work: `backup-main-88cd6be` at `main` `88cd6be`)
**Scope:** Backend API, database schema, role-based access control, multi-document PDF pipeline, enrollment invitation lifecycle, API contracts, and backend regression verification.
**Boundary Respected:** Teammate UI directories (`FULL_CODE/frontend/` and `FULL_CODE/patient_app/`) remain unmodified (`0` changed files), and live AWS deployment remains paused.

---

## 1. Preserved Artifacts & ML Integrity

- **Production Model:** Frozen CatBoost `h3_prod_v1.1.0` (`95` discharge features, first-stay out-of-fold Platt calibration, TreeSHAP explanations) verified untouched via SHA-256 (`305e9ceae6c50e142613f7fcacff69c810954e1bbde8e3a4f1cf920257adc986`).
- **Official Submission:** `submission/H3_predictions.csv` (`5,486` rows, `max_abs_diff_vs_frozen_engine: 0.0`) verified untouched (`6467c9a42d27ae3cab3b959647f4817ed71b5f54ee4d8bf6ba15d6bad700dab2`).
- **Official Evaluator:** `evaluate.py` verified untouched (`85aa5ffbd6c48e58c98b146f2dd62085fc8eca5f35473b1ae707a49c84ffbe63`).
- **Wearable & Agentic Separation:** Frozen discharge probability remains immutable after post-discharge telemetry or agentic priority proposals.

---

## 2. Database Schema & Entity Relationships

Extended SQLite WAL persistence in [storage.py](../src/h3_readmission/api/storage.py) and [service.py](../src/h3_readmission/api/service.py) (`SCHEMA_VERSION = "1.1.0"`):

- **`patients` (Master Registry Table):** Tracks normalized patient records (`entity_patient_id` PK, `patient_id` UHID/MRN, `sex`, `latest_age`, `payer_type`, `latest_encounter_id`, `encounter_count`) synced across initial bootstrap and every new discharge onboarding without duplicating patients across repeat visits.
- **`uploaded_documents` & `document_extractions`:** Persists multi-PDF upload metadata (`document_id`, `draft_id`, `encounter_id`, `entity_patient_id`, `document_type`, `filename`, `content_sha256`, `byte_size`, `page_count`, `has_text_layer`, `status`, `uploaded_by`, `confirmed_by`, `confirmed_at`) and structured draft extraction state (`extracted_fields_json`, `field_provenance_json`, `conflicts_json`, `missing_mandatory_json`, `confirmed_record_json`).
- **Preserved Relationships:** `patients` (1) -> `encounters_index` (N) -> `shap_cache`, `interventions`, `uploaded_documents`, `document_extractions`, `monitoring_enrollments` -> `registered_devices`, `telemetry_measurements`, `sync_history`, `patient_checkins`, `patient_care_plans`, `recovery_summaries`, `agent_tasks`, `proposed_care_changes`, and hash-chained `audit_log`.

---

## 3. Role-Based Access Control (RBAC)

Implemented in [auth.py](../src/h3_readmission/api/auth.py) and [auth_patient.py](../src/h3_readmission/wearables/auth_patient.py):

- Added **Patient Registration Officer** (`registration_officer`, account `registrar1`, password injected via `H3_STAFF_PASSWORD_REGISTRAR1`) with permissions `read`, `onboarding:write`, `documents:read`, `documents:write`, `enrollment:manage`, explicitly blocked (`403`) from worklist generation/approval, clinical approvals, staff assignment, audit, config, and demo reset.
- Preserved permission enforcement across `care_coordinator` (`coordinator`), `nurse` (`nurse1`), `pharmacist` (`pharmacist1`), `clinical_reviewer` (`reviewer`), `admin`, and enrollment-scoped `patient` bearer tokens (`jti` revocation check on every `/api/v1/patient/*` request).

---

## 4. Multi-Document PDF Pipeline & Unified Onboarding

Implemented in [pdf_ingestion.py](../src/h3_readmission/pdf_ingestion.py):

- **Library & License:** Uses pure-Python `pypdf==6.21.4` (`BSD-3-Clause`), pinned in `requirements.txt` and `requirements-lock.txt`, and documented in [AI_USAGE_AND_ORIGINALITY.md](AI_USAGE_AND_ORIGINALITY.md).
- **Security & Validation:** Enforces `.pdf` suffix, `%PDF-` magic header, `10 MB` per file, `25 MB` batch limit, `1..10` files, `1..50` pages/file, encryption rejection, non-execution of directive-like document text (emitting safety warnings only), and missing-text-layer warnings for scanned PDFs without fabricating values.
- **Normalization & Conflict Detection:** Reuses `onboarding.py` date/sex/follow-up/ICD-10 normalizers plus laboratory unit normalization (`Hb g/L -> g/dL`, `Creatinine umol/L -> mg/dL`, `Albumin g/L -> g/dL`, `WBC /uL -> 10^9/L`), stores per-field document/page/snippet provenance, flags cross-document conflicts, and requires explicit `confirm=true` plus conflict resolution via `POST /api/v1/onboarding/pdf/confirm` before persisting and running genuine CatBoost + TreeSHAP inference.

---

## 5. Mobile Enrollment Lifecycle & Team API Contracts

- **Contracts & Fixtures:** [LUMERA_BACKEND_API_CONTRACTS.md](LUMERA_BACKEND_API_CONTRACTS.md) and [lumera_api_fixtures.json](fixtures/lumera_api_fixtures.json).
- **Added / Extended Endpoints:**
  - `GET /api/v1/patients/registry` & `GET /api/v1/patients/registry/{entity_patient_id}/encounters`
  - `GET /api/v1/patients/{encounter_id}/documents`
  - `POST /api/v1/onboarding/pdf/extract` (`/api/v1/documents/extract`), `GET .../pdf/drafts/{draft_id}`, `POST .../pdf/confirm`
  - `GET /api/v1/onboarding/export.json`
  - `GET /api/v1/wearables/enrollments`, `POST /api/v1/wearables/enrollments/{enrollment_id}/regenerate`, `POST /api/v1/wearables/enrollments/{enrollment_id}/revoke`
- **Privacy Guarantee:** QR payloads emit only `{type, code, expires_at}`; revoking invalidates unredeemed codes and live `patient_token_jti` tokens immediately.

---

## 5.5 Mentor Feedback Safeguards & Operational Enhancements

- **Transient Wearable HR Spike Suppression (`RECOVERY_POLICY_VERSION = "1.1.0"`):** Updated [recovery_engine.py](../src/h3_readmission/wearables/recovery_engine.py) to summarize daily heart rate using robust medians (`resting_hr_median`, `ambulatory_hr_median`) rather than peak excursions, track filtered excursions under `noise_filtering` (`transient_hr_spikes_filtered`, `sustained_resting_hr_days`, `sustained_ambulatory_hr_days`), and require sustained multi-day drift or symptom/SpO2 corroboration before emitting `SIG-RESTING-HR-RISE` or `SIG-AMBULATORY-HR-RISE`.
- **P1 / P2 / P3 Weekly Call Stratification:** Extended [cds_config.yaml](../configs/cds_config.yaml), [prioritization.py](../src/h3_readmission/prioritization.py), and [call_list.py](../src/h3_readmission/call_list.py) so the 50-call weekly operational budget is explicitly partitioned into `P1` (urgent follow-up calls) and `P2` (scheduled follow-up calls), while `P3` (`call_required=false`, `assigned_staff_slot="P3-NO-CALL-STANDARD-CARE"`) indicates discharged patients who do not require an outreach call. CSV and 1-page PDF Monday call list exports include tier tags and `P1/P2/P3` counts.
- **Explainable AI Clinical Notes:** Added `build_ai_clinical_notes(...)` in [patient_intelligence.py](../src/h3_readmission/patient_intelligence.py) and backfilled it in [service.py](../src/h3_readmission/api/service.py) so `GET /api/v1/patients/{encounter_id}/explanation` returns `explanations.ai_clinical_notes` explaining both how risk factors arose (recorded facts + TreeSHAP associations) and the 5-step ML scoring/calibration pipeline (`processing_pipeline_points`).
- **Demographic Neutrality Verification:** Added counterfactual sex invariance and subgroup calibration verification (`sex`, `age_band`) in [test_mentor_feedback_safeguards.py](../tests/test_mentor_feedback_safeguards.py), alongside out-of-sample fairness metrics in [phase2_fairness_and_stress.json](../reports/phase2_fairness_and_stress.json).

---

## 6. Verification Evidence

- **Backend & ML Regression Suite (`pytest FULL_CODE/tests -q`):** **`57 passed`** (`4 warnings`, `454.45s`), covering all preserved Phase 0–6 suites, onboarding/cloud security tests, wearable/agentic orchestration tests, `registration_officer` RBAC, multi-PDF parsing/unit-normalization/conflict/injection safety tests, multi-encounter registry persistence, enrollment lifecycle, warm restart integrity, and [test_mentor_feedback_safeguards.py](../tests/test_mentor_feedback_safeguards.py).
- **OpenAPI Schema Verification:** `create_app().openapi()` exported cleanly to [openapi_v1.json](../reports/openapi_v1.json) (`70` paths).
- **Dependency & Lint Checks:** `pip check` returned `No broken requirements found.`; `ruff check FULL_CODE/src FULL_CODE/tests FULL_CODE/scripts --select F,E9,I,RUF100` returned `All checks passed!`.
- **Submission & Model Integrity (`submission_preflight.py`):** `passed: true` (`5,486` rows, `max_abs_diff_vs_frozen_engine: 0.0`, original model/submission/evaluator SHA-256 unchanged, `clean_room_reproducibility.passed: true`).
- **Teammate Isolation:** `git diff --name-only FULL_CODE/frontend FULL_CODE/patient_app` returned empty (`0` teammate UI files touched).

---

## 7. Known Limitations

- Prototype local HMAC/PBKDF2 environment-injected authentication (`NOT` a production clinical IdP/HIPAA vault).
- PDF ingestion handles text-based PDFs cleanly; image-only scanned PDFs flag `has_text_layer=false` for manual entry rather than OCR.
- Competition data and validation remain 100% synthetic; physical smartwatch telemetry tests stay isolated locally (`hardware_test` provenance).
- AWS cloud deployment remains paused per instruction.
