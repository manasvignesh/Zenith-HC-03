> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# HC-03 Wearable Care Ecosystem — Integration, Verification & Pre-Hackathon Report

## 1. Architecture Summary
- **Frozen ML Discharge Engine (`h3_prod_v1.0.0`):** Preserved completely unchanged (`FULL_CODE/src/h3_readmission/engine.py`, `models/production/`, `submission/H3_predictions.csv`).
- **Modular Core Resilience:** Wearable/agent routes are isolated behind `H3_ENABLE_WEARABLES` (`1` by default; `0` disables extensions cleanly) and guarded with fallback exception handling so core HC-03 operates independently.
- **Longitudinal Recovery Database (`wearables/storage_ext.py`):** 10 separate SQLite tables (`monitoring_enrollments`, `registered_devices`, `telemetry_measurements`, `sync_history`, `patient_checkins`, `recovery_summaries`, `monitoring_events`, `agent_tasks`, `proposed_care_changes`, `review_decisions`).
- **Recovery Intelligence (`wearables/recovery_engine.py`):** Versioned demonstration policy (`1.0.0`) distinguishing missing vs zero values, quiet-window HR vs mixed ambulatory HR, movement-estimated sleep caveats, unit normalization, stale-sync detection, and strict out-of-scope blocking (`calories_kcal` and `sleep_stage` rejected with `422`).
- **Agentic Care Coordination (`wearables/agent_orchestrator.py`):** Single event-driven orchestrator with 13 typed specialist tools, duplicate event prevention, bounded retries, offline deterministic planning, human approval gates, and automatic safe replanning (`DEFERRED-PHARMACIST` when pharmacist becomes unavailable).
- **Android Patient App (`FULL_CODE/patient_app/`):** Native Kotlin + Jetpack Compose APK (`com.hc03.patient`, `1.0.0-hc03`) with `MoyoungBleAdapter`, `StandardBleSigAdapter`, `HealthConnectAdapter`, `SyntheticTelemetryAdapter`, `HealthKitContractStub`, offline SQLite buffer, and WorkManager periodic sync.

---

## 2. Live Verification Evidence (Observed & Captured)

### 2.1 Physical Hardware & Android App Verification (`SM_S721B` Android 16 + Fire-Boltt `FB BSW052`)
- **Phone & Tunnel:** Android phone via local USB tunnel `adb reverse tcp:8011 tcp:8011`.
- **Diagnostic Isolation:** Verified in `hardware_test` diagnostic mode (`MoyoungBleAdapter` dynamically discovered `FB BSW052`, read firmware `MOY-OYX3-2.0.4`, synchronized 32 historical records with incremental deduplication, and disconnected cleanly). Personal Bluetooth MAC identifiers, enrollment tokens, and personal watch readings are excluded from synthetic clinical prioritization, clinical agent inputs, official submission files, and distributable screenshots/reports.
- **Health Connect Permission Status:** Android system Health Connect (`com.google.android.healthconnect.controller`) detected with `5` read permissions granted on device (`mobile_03_scan_result.png`).
- **Sanitized Mobile Screenshots:**
  - `FULL_CODE/reports/wearable_screenshots/mobile_scan_debug.png` (Adapter selection & BLE scan UI)
  - `FULL_CODE/reports/wearable_screenshots/mobile_03_scan_result.png` (`Found 1 compatible device(s).`)

### 2.2 Hospital Workflow, Dual-Stream Contrast, Replanning & Approval Verification (`http://127.0.0.1:8011`)
- **Contrasting Synthetic Recovery Streams on Identical Discharge Risk:**
  - Encounter `IPD-6DJK3MO2` maintained identical frozen CatBoost risk `0.563199` (`h3_prod_v1.0.0`) across both runs:
    - `stable_recovery` -> `recovery_status: stable_observed`, priority indicator `56.32`, proposal `continue_standard_monitoring` (`care_coordinator`).
    - `cardiorespiratory_drift` -> `recovery_status: review_recommended_urgent`, 4 signals (`SIG-SPO2-LOW`, `SIG-RESTING-HR-RISE`, `SIG-ACTIVITY-DROP`, `SIG-PATIENT-CALLBACK`), priority indicator `100.0`, proposal `escalate_wearable_review` (`nurse`).
- **RBAC Enforcement & Pharmacist Unavailability Replanning:**
  - Confirmed `coordinator` sees read-only `/config` (`System Administrator role required to save changes`).
  - Logged in as `admin`, disabled `Pharmacist Available` (`config` `1.0.0 -> 1.0.1`), which automatically triggered agent task `agt-a137c093d6` replanning (`status: replanned (attempts: 2)`, tool #14 `replan_for_environment_change`) annotating polypharmacy encounter `IPD-CQI01G92` with `DEFERRED-PHARMACIST`.
- **Human Reviewer Approval & Audit Integrity:**
  - Logged in as `reviewer` (`Dr. Rao — Clinical reviewer`), approved `prop-e28d6b1389` (`pending_review -> approved`, `Pending agent proposals: 6 -> 5`), and verified **Audit History** SHA-256 chain validity (`VALID`, 30 events including `CONFIG_UPDATED`, `AGENT_REPLANNED`, `CARE_PROPOSAL_REVIEWED`).
- **Hospital Screenshots:**
  - `FULL_CODE/reports/wearable_screenshots/hospital_01_config_pharmacist_off.png`
  - `FULL_CODE/reports/wearable_screenshots/hospital_02_agent_replan.png`
  - `FULL_CODE/reports/wearable_screenshots/hospital_03_recovery_detail.png`
  - `FULL_CODE/reports/wearable_screenshots/hospital_04_priority_queue.png`
  - `FULL_CODE/reports/wearable_screenshots/hospital_05_reviewer_approved.png`
  - `FULL_CODE/reports/wearable_screenshots/hospital_06_audit_history.png`

---

## 3. Verified Regression Test & Integrity Checksums (Post-Final-Edit)

| Check | Result | Command |
| :--- | :--- | :--- |
| **Backend pytest** | **40 passed, 0 failed** (35 core HC-03 + 5 wearable/agent/scope tests) | `.\.venv\Scripts\python.exe -m pytest FULL_CODE\tests -v` |
| **Frontend Vitest & Vite Build** | **4 passed (4)**; TypeScript & Vite production bundle built (`2.69s`) | `cd FULL_CODE\frontend ; npm run test ; npm run build` |
| **Android JUnit & Debug APK** | **4 passed, 0 skipped, 0 failed** (`MoyoungProtocolTest`); APK assembled cleanly | `cd FULL_CODE\patient_app ; .\gradlew.bat testDebugUnitTest assembleDebug` |
| **Submission Preflight & Clean-Room Reproducibility** | **Passed** (`rows_predicted: 5486`, `max_abs_diff: 0.0`, `root_structure_compliant: true`) | `$env:PYTHONPATH="FULL_CODE\src"; .\.venv\Scripts\python.exe FULL_CODE\scripts\submission_preflight.py` |

- **Official `submission/H3_predictions.csv` SHA-256:** `e13f86062118b378ede48b06370467cd79d1393cebbe30471bd951e9dfdeefae`
- **Frozen Model SHA-256 (`phase6_submission_preflight.json`):** `0684f7f5f38fd3198e32f718fb006c382f9a0fbd4adaffce90659c4bf219ea7d`
- **Evaluator SHA-256 (`phase6_submission_preflight.json`):** `85aa5ffbd6c48e58c98b146f2dd62085fc8eca5f35473b1ae707a49c84ffbe63`

---

## 4. Demonstration Commands & Pre-Hackathon Freeze Notes

1. Start Backend & Hospital Frontend:
   ```powershell
   $env:PYTHONPATH = "FULL_CODE\src"
   $env:H3_PORT = "8011"
   .\.venv\Scripts\python.exe -m uvicorn h3_readmission.api.app:create_app --factory --host 127.0.0.1 --port 8011
   ```
2. Tunnel & Install Android APK (`app-debug.apk`):
   ```powershell
   adb reverse tcp:8011 tcp:8011
   adb install -r FULL_CODE\patient_app\app\build\outputs\apk\debug\app-debug.apk
   ```
3. See [REQUIREMENTS_TRACEABILITY_AND_COMPLIANCE.md](REQUIREMENTS_TRACEABILITY_AND_COMPLIANCE.md) for the full compliance review and traceability matrix, and [DEVICE_COMPATIBILITY_AND_LICENSING.md](DEVICE_COMPATIBILITY_AND_LICENSING.md) for adapter compatibility and OSS licensing.
