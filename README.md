# Lumera · ZENITH’26 HC-03

Lumera estimates 30-day unplanned readmission risk at discharge and turns that estimate into a weekly outreach plan for a fictional district hospital with **50 patient contacts a week, two nurses, and one pharmacist**. It uses the organizers’ synthetic competition data. It is a prototype for clinical decision support and is unsuitable for patient diagnosis, emergency triage, or prescribing.

[Results and evidence](#results-and-evidence) · [Run locally](#run-locally) · [Functional demonstration](#functional-demonstration) · [Model and scoring](#model-and-scoring) · [Security and originality](#security-and-originality) · [Verification and submission](#verification-and-submission)

## Results and evidence

| Measure (5,474 held-out first stays, 26 weeks) | Organizer baseline | Lumera |
| --- | ---: | ---: |
| Primary score | 0.4455 | **0.5153** |
| Average precision | 0.2324 | **0.3113** |
| Weekly Recall@50 | 0.4671 | **0.5328** |
| Calibration error (ECE, lower is better) | 0.0172 | **0.0112** |

These are validation results. The hidden-test score is unknown. Source: [evaluation report](FULL_CODE/reports/phase2_final_evaluation_and_production.json).

| HC-03 requirement | Where to find it |
| --- | --- |
| Calibrated score for every test discharge | [Predictions](submission/H3_predictions.csv), [training and calibration](FULL_CODE/src/h3_readmission/phase2_finalize.py), [inference](FULL_CODE/src/h3_readmission/engine.py) |
| Risk drivers a nurse can act on | [Patient explanations](FULL_CODE/src/h3_readmission/patient_intelligence.py) |
| Bias audit by age, sex and payer, with mitigation | [Audit code](FULL_CODE/src/h3_readmission/impact_and_fairness.py), [summary below](#bias-audit) |
| One-page Monday call list, 50 patients | [Ranking and staff limits](FULL_CODE/src/h3_readmission/prioritization.py), [PDF and CSV export](FULL_CODE/src/h3_readmission/call_list.py) |
| Estimated readmissions averted | [Scenario calculation](FULL_CODE/src/h3_readmission/impact_and_fairness.py), [results](FULL_CODE/reports/phase3_cds_summary.json) |
| Recommended intervention per patient (stretch) | [Intervention rules](FULL_CODE/src/h3_readmission/interventions.py) |
| Human review and safety escalation | [Safety rules](FULL_CODE/src/h3_readmission/safety.py), [role permissions](FULL_CODE/src/h3_readmission/api/auth.py) |
| Automated tests | [Test suite](FULL_CODE/tests) |

Core HC-03 is the model, call list, explanations and bias audit. PDF intake, the Android app, wearables, shadow retraining and the help guide are optional extensions. None of them changes the submitted predictions.

## Patient journey and features

1. Staff (including registration officers and care coordinators) register one discharge, import CSV or Excel with column-mapping preview, extract structured fields from uploaded text-based PDFs with document/page provenance and staff confirmation, or submit discharges through the authenticated hospital API. Validation issues and conflicting values are shown before records are committed.
2. CatBoost produces a calibrated discharge-time risk. The patient view shows the observed discharge facts and patient-specific TreeSHAP drivers in clinical language.
3. The coordinator builds the weekly worklist and exports the Monday call list as CSV or a one-page PDF. Staff limits and intervention role boundaries apply independently of model scores. A reviewer approves actions.
4. A patient can use the hospital invitation to enter Lumera on Android, check in, follow approved care tasks, request a callback, and review daily or weekly recovery. The outbox sends queued check-ins after reconnection.
5. Recovery signals may change an operational outreach proposal. The deterministic workflow records its rationale, staff availability and capacity constraints. A person approves or defers it. The frozen discharge score stays fixed.

## Architecture

```mermaid
flowchart LR
    Staff["Hospital staff · React workbench"] --> API["FastAPI · validation and RBAC"]
    Patient["Patient · Android / Compose"] --> API
    Watch["Fire-Boltt BLE or Health Connect"] --> Patient
    API --> Core["Onboarding, prioritization and coordinator"]
    API --> Care["Care plans, patient portal and recovery"]
    Core --> ML["Discharge features → CatBoost → calibration and TreeSHAP"]
    Core --> DB["SQLite · encounters, worklists, approvals and audit"]
    Care --> DB
    Care --> Review["Deterministic proposals → human review"]
    Review --> Core
    Dataset["Organizer data · local only"] --> ML
    ML --> Submission["Official prediction CSV"]
```

| Location | Responsibility |
| --- | --- |
| `FULL_CODE/src/h3_readmission/api/` | API, request contracts, authentication and SQLite access |
| `FULL_CODE/docs/LUMERA_BACKEND_API_CONTRACTS.md` | Published v1 API contracts & synthetic team integration fixtures |
| `FULL_CODE/src/h3_readmission/` | Standalone feature engineering, training, inference, allocation, intervention, PDF ingestion and reporting logic |
| `FULL_CODE/src/h3_readmission/wearables/` | Enrollment, telemetry isolation, summaries and human-reviewed recovery workflow |
| `FULL_CODE/frontend/` and `FULL_CODE/patient_app/` | Staff web interface and native patient app |
| `FULL_CODE/configs/`, `FULL_CODE/tests/`, `FULL_CODE/reports/` | Shared parameters, automated tests and aggregate evidence |

Python, pandas and CatBoost handle mixed discharge data and explicit missingness. FastAPI provides typed API contracts, SQLite supports local persistence, and React with TypeScript provides a browser workbench. Kotlin and Jetpack Compose give the patient app direct access to Android Bluetooth, Health Connect and WorkManager.

## Run locally

Use **Python 3.14**, **Node 22** and Git for the verified Windows workflow. Android builds also need **JDK 17+** and **Android SDK 36**. The first dependency install and Gradle cache population may need network access. After setup, the demo runs against localhost.

1. Obtain the official HC-03 pack from the organizers. Place `evaluate.py`, `README.md`, `baseline/`, and `data/` under `H3_30Day_Readmission_Risk/H3_30Day_Readmission_Risk/` at the repository root. The required data files are `train.csv`, `train_labels.csv`, `test.csv`, and `icd10_reference.csv` inside that `data/` folder. [Check configurable paths](FULL_CODE/configs/phase0_config.yaml).
2. Install the locked dependencies and build the staff bundle from the repository root.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r FULL_CODE\requirements-lock.txt
   npm --prefix FULL_CODE/frontend ci
   npm --prefix FULL_CODE/frontend run build
   ```

3. Reconstruct the model in a separate verification checkout. The command writes the ignored model bundle and `models/production/reconstructed_predictions.csv`. The release archive uses the committed `submission/H3_predictions.csv`.

   ```powershell
   $env:PYTHONPATH = 'FULL_CODE/src'
   .\.venv\Scripts\python.exe -m h3_readmission.phase2_finalize
   ```

4. Configure credentials in the same PowerShell session. Choose a distinct password of 16 or more characters for each role you activate. Other roles remain disabled. The settings example lists the exact variable names. The backend reads the process environment.

   ```powershell
   $env:H3_STAFF_PASSWORD_COORDINATOR = Read-Host -MaskInput 'Local coordinator password'
   $env:H3_STAFF_PASSWORD_REVIEWER = Read-Host -MaskInput 'Local reviewer password'
   $env:H3_STAFF_PASSWORD_ADMIN = Read-Host -MaskInput 'Local admin password'
   $env:H3_AUTH_SECRET = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   $env:H3_DB_PATH = 'FULL_CODE/data/evaluation.sqlite'
   $env:H3_PORT = '8011'
   $env:PYTHONPATH = 'FULL_CODE/src'
   .\.venv\Scripts\python.exe -m uvicorn h3_readmission.api.app:app --host 127.0.0.1 --port $env:H3_PORT
   ```

   Open [the staff workbench](http://127.0.0.1:8011) or [API documentation](http://127.0.0.1:8011/docs). The built web app is served by the API. For frontend development, the Vite proxy targets port 8000. [Environment reference](FULL_CODE/.env.example).

| Setting | Meaning |
| --- | --- |
| `H3_STAFF_PASSWORD_REGISTRAR1`, `H3_STAFF_PASSWORD_COORDINATOR`, `H3_STAFF_PASSWORD_NURSE1`, `H3_STAFF_PASSWORD_PHARMACIST1`, `H3_STAFF_PASSWORD_REVIEWER`, `H3_STAFF_PASSWORD_ADMIN` | Enables the corresponding lower-case account when its password has at least 16 characters |
| `H3_AUTH_SECRET`, `H3_REQUIRE_PROD_SECRET` | Signs staff and patient sessions. Use a private high-entropy secret. Set the second variable to `1` to require one at startup |
| `H3_DB_PATH`, `H3_PORT` | Isolated SQLite path and port used by the command above |
| `H3_CORS_ORIGINS` | Comma-separated explicit origins. Leave blank for the bundled same-origin staff workbench |
| `H3_RATE_LIMIT_ENABLED`, `H3_AUTH_RATE_LIMIT_PER_MIN`, `H3_API_RATE_LIMIT_PER_MIN` | Rate limiting enabled by default, with 30 auth and 600 API requests per minute |
| `GROQ_API_KEY`, `H3_HELP_GROQ_ENABLED` | Optional external AI text. Both are unset by default, and the app then uses built-in text. [What is sent](FULL_CODE/docs/AI_USAGE_AND_ORIGINALITY.md#optional-external-ai) |
| `H3_OUTCOME_TRAINING_INTERVAL_SECONDS` | How often the server checks for completed 30-day outcomes for shadow training. Default 30 |
| `H3_ENABLE_WEARABLES` | Enabled by default. Set to `0` to run core HC-03 without patient and wearable routes |

### Linux and macOS

Run from the repository root after placing the organizer pack as described above.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r FULL_CODE/requirements-lock.txt
npm --prefix FULL_CODE/frontend ci && npm --prefix FULL_CODE/frontend run build
export PYTHONPATH=FULL_CODE/src
.venv/bin/python -m h3_readmission.phase2_finalize
export H3_STAFF_PASSWORD_COORDINATOR='choose-16-or-more-characters'
export H3_STAFF_PASSWORD_ADMIN='choose-another-16-characters'
export H3_AUTH_SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export H3_DB_PATH=FULL_CODE/data/evaluation.sqlite
.venv/bin/python -m uvicorn h3_readmission.api.app:app --host 127.0.0.1 --port 8011
```

Retraining on another operating system or Python version can change individual scores. Use the reconstructed CSV for comparisons and the committed CSV for submission.

### Android and watch

```powershell
Push-Location FULL_CODE/patient_app
.\gradlew.bat :app:testDebugUnitTest :app:assembleDebug
Pop-Location
adb reverse tcp:8011 tcp:8011
adb install -r FULL_CODE/patient_app/app/build/outputs/apk/debug/app-debug.apk
```

Use a synthetic discharge and issue the invitation on this backend. Enroll the app at `http://127.0.0.1:8011` over ADB reverse. For a Fire-Boltt FB BSW052, grant Nearby Devices permission, open **Health → Connect a device**, select the Fire-Boltt source, and sync. Confirm the same timestamped reading in **Recovery monitoring → Live Hardware Monitor**. Pairing and Health Connect require compatible hardware and a source of real data. Keep physical diagnostic readings in a separate diagnostic enrollment. If the phone or watch is unavailable, demonstrate the synthetic scenario and label it accordingly. [Android handoff](FULL_CODE/docs/LUMERA_PATIENT_DELIVERY.md) · [Compatibility](FULL_CODE/docs/DEVICE_COMPATIBILITY_AND_LICENSING.md).

## Functional demonstration

1. **Adaptive PDF Intake & Batch Verification (Registration Officer):**
   - Generate or use the synthetic demonstration PDFs under `FULL_CODE/demo_pdfs/demo/` (`01_cardiac_discharge_summary.pdf`, `02a_diabetic_summary_rx.pdf` + `02b_diabetic_lab_sheet.pdf`, `03_orthopedic_surgery_multipage.pdf`) or re-generate via `.\.venv\Scripts\python.exe FULL_CODE\scripts\generate_synthetic_medical_pdfs.py`.
   - Open **Registration → PDF Intake**, upload 1 or multiple PDFs (`extract-batch`), visually inspect the source PDF side-by-side against the disease-aware categorized profile (Cardiac, Diabetic, Orthopedic Surgery, Multi-Condition), resolve any flagged conflicts/missing fields, and click **Confirm Verified Record & Run CatBoost h3_prod_v1.1.0**.
   - Extraction benchmark (`FULL_CODE/scripts/evaluate_pdf_extraction.py` -> `FULL_CODE/reports/pdf_extraction_benchmark.json`): `98.92%` exact-match field accuracy across 9 synthetic held-out multi-layout cases (`100%` precision, `0` incorrectly accepted values, `100%` non-fabrication rate on missing fields, `9/9` patient grouping). Limitations: scanned image PDFs require system `tesseract` + `pytesseract` (otherwise flagged as no-text-layer for manual entry), and unstructured date-with-comma phrasing inside mid-sentence prose can require manual completion.
2. Sign in as coordinator, add a synthetic discharge, preview a CSV or Excel import, review the mapping and errors, then open the patient’s risk drivers.
3. Generate the 50-slot weekly list, inspect staffing and deferred tasks, and export the call list. Sign in as reviewer to approve the list or a recovery proposal. Open fairness and scenario impact to show evidence and assumptions.
4. Issue an invitation and publish a patient care plan. Submit an Android check-in offline and reconnect. Show the sent state, staff callback status updates and recovery reports.
5. Load a named synthetic recovery scenario, adjust staff availability and rerun planning. Compare the new proposed action and the original discharge score. [Walkthrough](FULL_CODE/docs/JURY_10_STEP_DEMO_SCRIPT.md).

If localhost is unavailable, check the API log, confirm both the browser and ADB reverse point at the selected port, and use a fresh SQLite file if an older local database is locked. If the staff UI is missing, rebuild it. If the model is missing, confirm the pack layout and rerun reconstruction. [Troubleshooting](FULL_CODE/docs/TROUBLESHOOTING_GUIDE.md).

## Model and scoring

The official historical data contains 20,044 training stays and 5,486 test stays. The target is unplanned readmission within 30 days. Features use discharge-time information, including ICD-10 groups, prior use, treatment and lab availability. The model uses patient-disjoint folds, first-stay out-of-fold Platt calibration, and conservative same-stay duplicate handling. TreeSHAP drivers explain model contributions and are non-causal. [Model evidence](FULL_CODE/docs/competition_pack/FINAL_MODEL_EVIDENCE_AND_REPRODUCIBILITY.md).

The organizer score is **0.4 × average precision + 0.4 × weekly Recall@50 + 0.2 × (1 − min(ECE/0.10, 1))**. Recall uses fractional credit at the weekly cutoff for tied scores. ECE is the count-weighted calibration gap across equal-mass bins. The evaluator is supplied by the organizers.

On the 5,474-stay, patient-disjoint 26-week first-stay validation cohort, the model scored **0.515330** versus **0.445503** for the baseline. ECE was **0.011163** and Brier was **0.093253**. Hidden-test labels and performance are unknown. The fairness audit covers age, sex and payer, with group sizes, predictive gaps and allocation alternatives. Outreach impact is a scenario estimate based on assumed contact and intervention effects. [Fairness and impact](FULL_CODE/docs/competition_pack/CLINICAL_SAFETY_FAIRNESS_AND_IMPACT.md).

### Bias audit

| Group | Patients | Actual rate | Mean predicted | Readmissions reached in top 50 |
| --- | ---: | ---: | ---: | ---: |
| Age: <40 | 2,336 | 5.1% | 4.9% | 25.4% |
| Age: 40-59 | 1,323 | 14.1% | 13.7% | 50.3% |
| Age: 60-74 | 1,060 | 15.9% | 17.1% | 59.2% |
| Age: 75+ | 755 | 22.9% | 19.7% | 65.9% |
| Sex: F | 3,366 | 9.0% | 8.8% | 49.2% |
| Sex: M | 2,108 | 16.3% | 15.7% | 54.9% |
| Payer: CGHS/ESIS | 180 | 8.9% | 11.9% | 62.5% |
| Payer: Employer/Corporate | 231 | 8.2% | 7.8% | 42.1% |
| Payer: PM-JAY (Ayushman Bharat) | 2,465 | 12.6% | 11.9% | 52.6% |
| Payer: Private insurance | 256 | 7.0% | 9.2% | 50.0% |
| Payer: Self-pay | 2,342 | 12.1% | 11.5% | 52.1% |

The largest gap is by age: patients under 40 are reached least often. Reserving 8 of the 50 weekly slots for them raised their recall from 25.4% to 40.7%, and total readmissions reached went from 338 to 342. Allocating slots in proportion to age-group size reached 299, so it was rejected. The 8-slot rule is a retrospective simulation and is not applied to the live call list. [Policy results](FULL_CODE/reports/phase3_cds_summary.json).

## Security and originality

Backend permissions govern staff operations. Patient bearer tokens are enrollment-scoped, and invitation reuse, cross-scope requests and unsafe CORS configurations are rejected. Use loopback for the local demo and verified HTTPS outside it. Keep real secrets, patient information, downloaded data and model artifacts outside Git. The engine verifies the checksum before loading the locally reconstructed model and its trusted manifest.

AI coding assistance, optional external AI text, the deterministic runtime, external protocol references and dependency licenses are documented in [AI usage and third-party attribution](FULL_CODE/docs/AI_USAGE_AND_ORIGINALITY.md). Known limits include synthetic validation only, best-effort Android worker timing, and a prototype identity and audit model. AWS deployment is paused.

## Verification and submission

```powershell
$env:PYTHONPATH = 'FULL_CODE/src'
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check FULL_CODE/src FULL_CODE/tests FULL_CODE/scripts --select F,E9,I,RUF100
.\.venv\Scripts\python.exe -m pytest FULL_CODE/tests -q
npm --prefix FULL_CODE/frontend test
npm --prefix FULL_CODE/frontend run build
.\.venv\Scripts\python.exe FULL_CODE/scripts/submission_preflight.py
```

The Android test command appears above. To exercise actual browser and API workflows, start the server with a fresh synthetic database and run the following using the same role passwords. Install the cached Chromium runtime with `npx playwright install chromium` from `FULL_CODE/frontend` as needed.

```powershell
$env:H3_E2E_URL = 'http://127.0.0.1:8011'
node FULL_CODE/frontend/e2e_evaluation.mjs
```

The test creates synthetic records, generates and approves worklists, and changes staff availability in that evaluation database. For a genuine historical score, run the untouched evaluator with matching historical prediction and label files. The preflight checks the official CSV’s format, ID coverage and reproduced predictions. Use [the final audit](FULL_CODE/docs/ZENITH_EVALUATION_AUDIT.md) for current test evidence and blocked items.

The archive contains this README, `.gitignore`, `FULL_CODE/` and [the required 5,486-row CSV](submission/H3_predictions.csv). Organizer data, evaluator, trained binaries, runtime databases, build output and physical diagnostic records stay outside the archive.
