# ZENITH'26 HC-03 Lumera — Backend API Contracts & Integration Guide

**Branch Owner:** `feature/lumera-core` (`HEAD` checkpoint tag: `backup-main-88cd6be`)
**Backend Stack:** FastAPI v1 + SQLite WAL + CatBoost `h3_prod_v1.1.0` (95 features, TreeSHAP) + `pypdf` (`BSD-3-Clause`)
**Audience:** Hospital web frontend teammates & Lumera Android patient app developers.

> **Stability Guarantee:** Existing v1 paths (`/api/v1/health`, `/api/v1/auth/*`, `/api/v1/patients*`, `/api/v1/onboarding/*`, `/api/v1/worklists*`, `/api/v1/interventions*`, `/api/v1/wearables/*`, `/api/v1/patient/*`) remain backward-compatible. New PDF extraction, patient multi-encounter registry, structured export, `registration_officer` RBAC, and enrollment revocation/status endpoints are additive under `/api/v1/`.

---

## 1. Authentication, Roles & Permission Enforcement

### Transport & Headers
- Local offline base URL: `http://127.0.0.1:8000`
- Staff endpoints require `Authorization: Bearer <staff_jwt_hmac>`
- Patient mobile endpoints (`/api/v1/patient/*`) require `Authorization: Bearer <patient_token>` issued by `POST /api/v1/patient/enroll`
- Common error JSON envelope (`400`, `401`, `403`, `404`, `409`, `413`, `422`, `429`):
  ```json
  {
    "error": "bad_request | conflict | not_found | rate_limit_exceeded",
    "detail": "Human-readable actionable explanation."
  }
  ```
  *(Note: `HTTPException` 401/403/413/422 responses return FastAPI standard `{"detail": "..."}`.)*

### Staff Accounts & RBAC Matrix

Passwords are injected via `H3_STAFF_PASSWORD_<USERNAME>` env vars. The legacy passwordless `POST /api/v1/auth/demo-login` always returns HTTP 403. Staff sign in with an assigned password, including in local demo mode.

| Role | Demo Username | Permitted Operations (`permissions[]`) | Explicitly Restricted (403) |
| :--- | :--- | :--- | :--- |
| **`registration_officer`** | `registrar1` | `read`, `onboarding:write`, `documents:read`, `documents:write`, `enrollment:manage` | Worklist create/approve, intervention approve/complete, staff assignment, audit, config, reset |
| **`care_coordinator`** | `coordinator` | `read`, `worklist:write`, `workflow:write`, `staff:assign`, `impact:run`, `onboarding:write`, `documents:read`, `documents:write`, `enrollment:manage` | Worklist/intervention approval, config write, audit read, demo reset |
| **`nurse`** | `nurse1` | `read`, `workflow:write`, `intervention:complete`, `documents:read` | Onboarding, PDF confirm, worklist generate/approve, intervention approve, staff assign, config, reset |
| **`pharmacist`** | `pharmacist1` | `read`, `workflow:write`, `intervention:approve`, `intervention:complete`, `documents:read` | Onboarding, PDF confirm, worklist generate/approve, staff assign, config, reset |
| **`clinical_reviewer`** | `reviewer` | `read`, `workflow:write`, `intervention:approve`, `worklist:approve`, `audit:read`, `onboarding:write`, `documents:read`, `documents:write`, `enrollment:manage` | Config write, demo reset |
| **`admin`** | `admin` | All staff permissions (`read`, `worklist:*`, `workflow:write`, `staff:assign`, `intervention:*`, `config:write`, `audit:read`, `demo:reset`, `impact:run`, `onboarding:write`, `documents:*`, `enrollment:manage`) | N/A |
| **`patient`** *(Mobile App)* | Scoped (`patient:<enrollment_id>`) | Own enrollment dashboard, consent/status, device registration/revocation, telemetry batch upload, daily check-in, care plan responses, contact requests | Cross-patient records, staff endpoints, discharge ML re-scoring |

### Auth Endpoints
- `POST /api/v1/auth/login` — Body: `{"username": "...", "password": "..."}` -> returns `{access_token, token_type, username, display_name, role, permissions[], auth_notice}`
- `POST /api/v1/auth/demo-login` — Disabled legacy endpoint, always returns HTTP 403.
- `GET /api/v1/auth/me` — Bearer required -> returns `{sub, name, role, permissions[], exp}`

---

## 2. Core Data Entities & Relationships (SQLite WAL)

```
patients (1) ───< (N) encounters_index (1) ───< (1) shap_cache
                                       ├───< (N) interventions
                                       ├───< (N) uploaded_documents
                                       ├───< (1) document_extractions
                                       └───< (N) monitoring_enrollments (1) ───< (N) registered_devices
                                                                             ├───< (N) telemetry_measurements
                                                                             ├───< (N) sync_history
                                                                             ├───< (N) patient_checkins
                                                                             ├───< (1) patient_care_plans
                                                                             ├───< (N) recovery_summaries
                                                                             ├───< (N) agent_tasks
                                                                             └───< (N) proposed_care_changes
```

- **Patient vs Encounter Identity:** A patient (`entity_patient_id` / `patient_id`) can have multiple discharge `encounter_id`s over time. Each discharge encounter gets its own prediction, SHAP cache, interventions, documents, and post-discharge monitoring period. Duplicate stays are guarded against (`duplicate_confidence`), and active wearable tokens remain bound to one `(enrollment_id, encounter_id)` tuple.

### Patient & Multi-Encounter Endpoints
- `GET /api/v1/patients` (`read`) — Paginated encounter directory (`page`, `page_size`, `search`, `week`, `department`, `min_risk`, `max_risk`, `risk_band`, `intervention_type`, `review_status`, `assigned_staff`, `sort_desc`)
- `GET /api/v1/patients/registry` (`read`) — Patient-level directory (`search`, `page`, `page_size`) grouping encounters per `entity_patient_id`
- `GET /api/v1/patients/registry/{entity_patient_id}/encounters` (`read`) — Returns patient profile + chronological encounters + linked uploaded documents + enrollments for one patient
- `GET /api/v1/patients/{encounter_id}` (`read`) — Complete encounter clinical profile, prediction, interventions, linked documents, enrollments
- `GET /api/v1/patients/{encounter_id}/explanation` (`read`) — Actionable TreeSHAP contributors (`risk_increasing`, `protective`, observed patient facts, limitations)

---

## 3. PDF Document Processing Pipeline (Text-Based PDFs)

### Library & Safety Guarantees
- **Parser:** `pypdf` (`BSD-3-Clause`, pure Python).
- **Upload Limits:** `.pdf` extension + `%PDF-` header magic bytes; max **`10 MB` per file**, **`25 MB` total** per draft, max **`10` files** per draft, max **`50` pages** per file. Corrupt, password-encrypted, or oversized payloads fail fast (`400`/`413`).
- **Instruction Injection Safety:** Uploaded text is never passed to `eval`/`exec`/shell/LLM templates; only deterministic regex/pattern extractors run on sanitized text. Scanned-image PDFs without a text layer emit explicit warnings without fabricating values.
- **Provenance & Conflicts:** Every extracted value stores `{value, unit, raw_value, raw_unit, document_id, filename, page_number, snippet}`. Conflicting values across documents/pages populate `conflicts[]` and require explicit staff resolution on confirmation. Missing fields are never invented.

### PDF Pipeline Endpoints
1. **`POST /api/v1/onboarding/pdf/extract`** (alias: `POST /api/v1/documents/extract`)
   - **Permission:** `documents:write` (`registration_officer`, `care_coordinator`, `clinical_reviewer`, `admin`)
   - **Request:** `multipart/form-data`
     - `files`: 1..10 PDF files
     - `document_types` (optional JSON array or comma-separated list matching file order: `discharge_summary` | `lab_report` | `medication_record` | `admission_discharge`)
     - `patient_id` (optional hint)
     - `encounter_id` (optional hint)
   - **Response (`200`):**
     ```json
     {
       "draft_id": "PDFDRAFT-9A2B1C3D",
       "status": "pending_confirmation",
       "documents": [
         {
           "document_id": "DOC-1F2E3D4C",
           "filename": "discharge_summary.pdf",
           "document_type": "discharge_summary",
           "page_count": 2,
           "byte_size": 14820,
           "content_sha256": "...",
           "has_text_layer": true,
           "warnings": []
         }
       ],
       "extracted_fields": {
         "patient_id": "UHID-SYNTH-901",
         "encounter_id": "IPD-SYNTH-901",
         "admit_date": "2025-12-01",
         "discharge_date": "2025-12-05",
         "age": 72,
         "sex": "M",
         "department": "General Medicine",
         "primary_dx_code": "I50.0",
         "discharge_disposition": "Home",
         "creatinine_mg_dl": 1.85,
         "hb_g_dl": 10.4
       },
       "field_provenance": {
         "creatinine_mg_dl": {
           "value": 1.85,
           "unit": "mg/dL",
           "raw_value": "163.5",
           "raw_unit": "umol/L",
           "document_id": "DOC-...",
           "filename": "lab_report.pdf",
           "page_number": 1,
           "snippet": "Serum Creatinine: 163.5 umol/L"
         }
       },
       "conflicts": [
         {
           "field": "n_discharge_medications",
           "reason": "Multiple differing values found across uploaded documents.",
           "candidates": [
             {"value": 7, "document_id": "DOC-1", "filename": "discharge_summary.pdf", "page_number": 1, "snippet": "..."},
             {"value": 9, "document_id": "DOC-2", "filename": "medication_record.pdf", "page_number": 1, "snippet": "..."}
           ]
         }
       ],
       "missing_mandatory_fields": ["followup_scheduled? (optional) / any missing of [age, sex, admit_date, discharge_date, department, primary_dx_code, discharge_disposition]"],
       "missing_optional_fields": ["hba1c_pct", "albumin_g_dl"],
       "validation": {"valid_for_confirmation": true, "errors": [], "warnings": []},
       "non_fabrication_notice": "Values are strictly extracted from uploaded document text; missing clinical fields are never invented."
     }
     ```
2. **`GET /api/v1/onboarding/pdf/drafts/{draft_id}`** (`documents:read`) — Retrieve saved extraction draft, documents, provenance, conflicts, and current status.
3. **`POST /api/v1/onboarding/pdf/confirm`** (alias: `POST /api/v1/documents/confirm`)
   - **Permission:** `documents:write` (`registration_officer`, `care_coordinator`, `clinical_reviewer`, `admin`)
   - **Request (`application/json`):**
     ```json
     {
       "draft_id": "PDFDRAFT-9A2B1C3D",
       "confirm": true,
       "resolved_conflicts": {"n_discharge_medications": 9},
       "fields": { "...editable preview payload matching SinglePatientRegisterRequest..." },
       "enroll_for_recovery": true,
       "note": "Verified against synthetic discharge summary and lab report."
     }
     ```
   - **Behavior:** Fails with `400` if `confirm != true`, mandatory fields are missing/invalid, or unresolved `conflicts` lack explicit staff selection. On success, atomically upserts `patients`, persists encounter, runs `h3_prod_v1.1.0` inference + TreeSHAP + interventions + dashboard ranking + audit entry, links `uploaded_documents` & `document_extractions` to the confirmed `encounter_id`, and optionally generates the single-use `recovery_enrollment_code`.
4. **`GET /api/v1/patients/{encounter_id}/documents`** (`documents:read`) — List linked documents and provenance summary for an encounter.

---

## 4. Patient Onboarding, HIS Integration & Export

All pathways converge on `onboarding.format_and_validate_upload` -> `ProductionReadmissionEngine` (`h3_prod_v1.1.0`, `95` features):
- `GET /api/v1/onboarding/template.csv` / `template.xlsx` (`read`)
- `POST /api/v1/onboarding/register` (`onboarding:write`) — Guided single-patient form with `enroll_for_recovery` option
- `POST /api/v1/onboarding/preview` (`onboarding:write`) — CSV/Excel (`<= 5 MB`, `<= 1000` rows) preview, auto column-mapping, error list, no persistence
- `POST /api/v1/onboarding/commit` (`onboarding:write`) — Bulk CSV/Excel validation, inference, persistence, and dashboard update
- `POST /api/v1/integrations/discharges` (`onboarding:write`) — Authenticated HIS JSON ingestion (`records[1..2000]`)
- `GET /api/v1/onboarding/batches` (`read`) — List onboarding batch audit records
- **`GET /api/v1/onboarding/export.json`** (`read`) — Optional structured JSON export of onboarded encounters (`week`, `batch_id`, `source_pathway`, `limit`) without manual CSV re-upload

---

## 5. Weekly Ranking, Worklists, Interventions & Agentic Coordination

- **Official Top-50 vs Operational Queue:** Preserved strictly separated; `POST /api/v1/worklists/generate` (`worklist:write`, `mode=official|operational`), `POST /api/v1/worklists/{worklist_id}/approve` (`worklist:approve`), `GET /api/v1/exports/{worklist_id}/{csv|pdf}` (`read`).
- **Operational P1 / P2 / P3 Call Stratification (`operational` mode, `50`-call weekly budget):** Every entry carries `call_tier` (`"P1" | "P2" | "P3"`), `call_required` (`bool`), and `tier_reason`, plus worklist-level `tier_summary` (`{"P1", "P2", "P3", "total_calls_required": 50}`):
  - `P1`: Urgent follow-up calls (top priority share / high discharge risk / urgent escalations inside the `50`-call budget).
  - `P2`: Scheduled post-discharge follow-up calls filling the remaining `50`-call weekly budget.
  - `P3`: Standard post-discharge care (`call_required: false`, `assigned_staff_slot: "P3-NO-CALL-STANDARD-CARE"` — outreach phone call not required).
- **Explainable AI Notes (`GET /api/v1/patients/{encounter_id}/explanation`):** Includes structured `explanations.clinical_risk_category` (`SURGICAL_OPERATION`, `ACUTE_COMPLEX_MEDICAL`, `MILD_FEBRILE_LOW_ACUITY`), `explanations.ai_clinical_notes` (`summary_headline`, `observed_facts`, `risk_factor_points`, `processing_pipeline_points`, `demographic_bias_guardrail`), and `explanations.ai_synthesis` (grounded Groq LLM synthesis when `GROQ_API_KEY` is configured cleanly in environment, or deterministic SHAP fallback offline).
- **Post-Prediction Tracking (+1 Outcomes) & Shadow Retraining:**
  - `POST /api/v1/outcomes/{encounter_id}` (`workflow:write`): Records arrival status (`expected_followup | arrived_clinic | readmitted_unplanned | completed_home`), reporting status, symptom trajectory (`improving | stable | worsening`), surgical complication flag, and `+1` 30-day outcome label (`0 | 1 | null`).
  - `GET /api/v1/monitoring/cohort-pulse?week=...` (`read`): Aggregates who is coming, who is reporting, and whose symptoms are worsening.
  - `GET /api/v1/model/shadow-status` (`read`) & `POST /api/v1/model/shadow-retrain` (`config:write`): Trains a separate shadow CatBoost model incorporating `+1` outcomes under `FULL_CODE/data/shadow_models/` while leaving `h3_prod_v1.1.0` and `submission/H3_predictions.csv` untouched.
- **Transient HR Spike Suppression (`recovery_engine.py`, `RECOVERY_POLICY_VERSION = "1.1.0"`):** Daily HR analytics use robust daily medians (`resting_hr_median`, `ambulatory_hr_median`) and track `noise_filtering` (`transient_hr_spikes_filtered`, `sustained_resting_hr_days`, `sustained_ambulatory_hr_days`) so momentary benign HR excursions (e.g., brief excitement/exertion) do not trigger false clinical care escalations.
- **Interventions:** `GET /api/v1/interventions` (`read`), `POST /api/v1/interventions/{recommendation_id}/action` (`intervention:approve` / `staff:assign` / `workflow:write`).
- **Configuration & Capacity:** `GET /api/v1/config` (`read`), `POST /api/v1/config/update` (`config:write`), `GET /api/v1/staff` (`read`), `GET /api/v1/fairness` (`read`), `POST /api/v1/impact/simulate` (`impact:run`), `GET /api/v1/audit` & `GET /api/v1/audit/verify` (`audit:read`).
- **Agentic Care & Monitoring:** `GET /api/v1/wearables/overview` (`read`), `GET /api/v1/wearables/priority-queue?week=...` (`read`), `POST /api/v1/wearables/scenarios/load` (`workflow:write`), `GET /api/v1/wearables/agent/activity` (`read`), `POST /api/v1/wearables/agent/trigger` (`workflow:write`), `POST /api/v1/wearables/proposals/{proposal_id}/review` (`intervention:approve`).

---

## 6. Mobile Enrollment Lifecycle & Patient App Contracts

### Invitation States
`pending_code` -> `active` (when patient redeems with explicit consent) -> optional `paused` -> `revoked` or `terminated`. Unredeemed codes also enforce `code_expires_at` (`expired`). QR payload intentionally omits clinical fields:
```json
{"type": "hc03_patient_enroll", "code": "HC3-XXXX-YYYY", "expires_at": "2025-12-18T08:00:00+00:00"}
```

### Staff Enrollment Management Endpoints (`enrollment:manage` or `workflow:write`)
- `POST /api/v1/wearables/enrollments/generate-code` — Body: `{"encounter_id": "...", "ttl_minutes": 60}` -> creates/refreshes single-use expiring code & QR payload.
- **`GET /api/v1/wearables/enrollments`** (`read`) — Query: `encounter_id`, `entity_patient_id`, `status` -> returns sanitized enrollment status list (`enrollment_code_hash` & patient token never returned).
- **`POST /api/v1/wearables/enrollments/{enrollment_id}/regenerate`** (`enrollment:manage`) — Invalidates previous unredeemed code and issues a fresh expiring single-use code + QR payload (fails `409` if enrollment is `revoked`/`terminated`).
- **`POST /api/v1/wearables/enrollments/{enrollment_id}/revoke`** (`enrollment:manage`) — Revokes invitation & invalidates `patient_token_jti` immediately (`401` on subsequent patient API requests).

### Patient-Scoped Endpoints (`/api/v1/patient/*`)
- `POST /api/v1/patient/enroll` (public, single-use code + explicit `consent_accepted: true` required; returns `patient_token` & `non_emergency_notice`)
- `GET /api/v1/patient/dashboard` (patient bearer -> active encounter summary, care plan items, recovery reports, device status, non-emergency disclaimer; never exposes hospital priority internals or staff-only analytics)
- `PATCH /api/v1/patient/consent`, `POST /api/v1/patient/devices`, `PATCH /api/v1/patient/devices/{device_id}/status`, `POST /api/v1/patient/devices/{device_id}/revoke`
- `POST /api/v1/patient/telemetry/batch` (deduplicated via `(enrollment_id, source_adapter, measurement_type, measured_at, source_record_id)`; hardware diagnostic `hardware_test` provenance isolated locally from synthetic clinical agent triggers unless demo-configured)
- `POST /api/v1/patient/checkins`, `PUT /api/v1/patient/care-items/{item_id}/response`, `POST /api/v1/patient/contact-requests`

---

## 7. Companion Synthetic Fixtures

See [lumera_api_fixtures.json](fixtures/lumera_api_fixtures.json) for ready-to-use JSON fixtures matching every request/response above.
