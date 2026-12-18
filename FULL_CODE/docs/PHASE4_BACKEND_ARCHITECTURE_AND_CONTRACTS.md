# ZENITH'26 HC-03 — Phase 4 Backend Architecture, Benchmarks, Security & Frontend Contracts

---

## 1. Phase 3 Corrections Applied Prior to Integration
1. **Pharmacist Unavailability Safeguard:** In [interventions.py](../src/h3_readmission/interventions.py), [prioritization.py](../src/h3_readmission/prioritization.py), and [service.py](../src/h3_readmission/api/service.py), pharmacist medication reconciliation (`RULE-INT-002`) is **never** reassigned to nurses when the pharmacist is unavailable; instead it is routed to `pharmacist` with `status = "deferred"` and `deferred_reason = "Pharmacist unavailable — deferred pending pharmacist review"`.
2. **Selected vs Contacted & Tasks vs Patients:** `staff_workload` separates `selected_for_outreach` from `patients_contacted_simulated` and `total_tasks_including_secondary`.
3. **Literature-Informed Attribution:** All intervention rules carry `evidence_source = "Literature-informed (Project RED / Coleman CTI); requires independent clinician validation"`.
4. **Manifest Checksum Fix:** [engine.py](../src/h3_readmission/engine.py) `load()` preserves `artifact_sha256` from `manifest.json`.

---

## 2. Backend Architecture & Persistence
- **Framework:** FastAPI (`0.168.0`) + Uvicorn (`0.56.0`) + Pydantic v2 (`2.14.4`), running 100% offline on `127.0.0.1:8000`.
- **Layers:**
  - `api/auth.py`: Environment-configured staff roles + HMAC-SHA256 bearer tokens + RBAC (`care_coordinator`, `nurse`, `pharmacist`, `clinical_reviewer`, `admin`).
  - `api/storage.py`: SQLite WAL-mode database (`FULL_CODE/data/h3_app.db`) with indexed `encounters_index`, `shap_cache`, `worklists`, `interventions` (optimistic locking via `version`), `care_cases`, `config_snapshots`, and SHA-256 hash-chained `audit_log`.
  - `api/service.py`: `H3ApplicationService` orchestrating startup validation, model loading, cache invalidation (`model_sha256:config_version`), lazy TreeSHAP computation, and CDS workflows.
  - `api/app.py`: 26 versioned `/api/v1/*` endpoints ([openapi_v1.json](../reports/openapi_v1.json)).

---

## 3. Complete Endpoint Inventory (26 Routes)
- **Health & Auth:** `GET /api/v1/health`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me`
- **Dashboard & Weeks:** `GET /api/v1/dashboard`, `GET /api/v1/weeks`
- **Patients & Explanations:** `GET /api/v1/patients`, `GET /api/v1/patients/{encounter_id}`, `GET /api/v1/patients/{encounter_id}/explanation`
- **Predictions:** `POST /api/v1/predictions/single`, `POST /api/v1/predictions/upload` (2 MB / 2,000-row limit)
- **Worklists & Exports:** `POST /api/v1/worklists/generate`, `GET /api/v1/worklists/{worklist_id}`, `POST /api/v1/worklists/{worklist_id}/approve`, `GET /api/v1/exports/{worklist_id}/csv`, `GET /api/v1/exports/{worklist_id}/pdf`
- **Interventions & Staff:** `GET /api/v1/interventions`, `POST /api/v1/interventions/{recommendation_id}/action`, `GET /api/v1/staff`
- **Governance & Config:** `GET /api/v1/fairness`, `POST /api/v1/impact/simulate`, `GET /api/v1/audit`, `GET /api/v1/audit/verify`, `GET /api/v1/model/verify`, `GET /api/v1/config`, `POST /api/v1/config/update`, `POST /api/v1/demo/reset`

---

## 4. Performance Benchmarks ([phase4_api_benchmark.json](../reports/phase4_api_benchmark.json))

| Operation | Measured Latency |
|---|---:|
| Cold startup (index 5,486 encounters) | `12,306.99 ms` |
| Warm startup (SQLite cache hit) | `2,152.89 ms` |
| `GET /api/v1/dashboard` | `50.00 ms` |
| `GET /api/v1/patients?page=1&page_size=25` | `9.69 ms` |
| `GET /api/v1/patients/{id}/explanation` (first lazy SHAP) | `389.40 ms` |
| `GET /api/v1/patients/{id}/explanation` (cached) | `17.49 ms` |
| `POST /api/v1/predictions/single` (with SHAP) | `343.31 ms` |
| `POST /api/v1/worklists/generate` (50 patients) | `22.43 ms` |
| `GET /api/v1/exports/{id}/pdf` (1-page A4 PDF) | `1,982.75 ms` |

---

## 5. Security, Privacy & Prototype Limitations
- **Implemented:** Parameterized SQLite queries, Pydantic input validation, Bounded tabular uploads, environment-configured staff credentials, HMAC-SHA256 bearer tokens, RBAC permission checks, same-origin by default with explicit CORS allowlist, safe error responses, no shell/arbitrary file execution.
- **Limitations before real hospital deployment:** Prototype demo auth is not SSO/OIDC/HIPAA-certified; SQLite is single-node (replace with PostgreSQL + TLS + KMS + immutable WORM audit storage for clinical production); all records are synthetic.

---

## 6. Frontend Integration Contracts (Phase 5)
- **OpenAPI spec:** [openapi_v1.json](../reports/openapi_v1.json)
- **Auth header:** `Authorization: Bearer <access_token>` from `POST /api/v1/auth/login`.
- **Operational Risk Bands (display only):** `high >= 0.20`, `moderate [0.10, 0.20)`, `low < 0.10` (documented as non-clinical operational display tiers).
