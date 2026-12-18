# Lumera · ZENITH’26 HC-03

**Team ZE26H08** · Healthcare · [Prediction file](submission/H3_predictions.csv) · [Requirements and evidence](FULL_CODE/docs/REQUIREMENTS_TRACEABILITY_AND_COMPLIANCE.md)

Lumera estimates **30-day unplanned readmission risk** at discharge and helps a district hospital decide whom to contact when it has **50 weekly outreach slots, two nurses, and one pharmacist**. Staff can inspect the factors behind a score, export the Monday call list, and review proposed actions. The prototype uses the organizers’ synthetic data and requires clinician review.

[Results](#results-and-evidence) · [Monday call list](FULL_CODE/reports/monday_morning_call_list_2025-11-24.pdf) · [Predictions](submission/H3_predictions.csv) · [Run locally](#run-locally) · [Demo](#demo) · [Tests](#tests) · [AI use and licenses](FULL_CODE/docs/AI_USAGE_AND_ORIGINALITY.md)

## From discharge to a nurse’s worklist

Open the [ranked CSV for the week of 24 November 2025](FULL_CODE/reports/monday_morning_call_list_2025-11-24.csv). The first row shows what the score means in practice.

| Decision | Evidence for synthetic encounter `IPD-6DJK3MO2` |
| --- | --- |
| Why contact this patient? | Estimated risk **74.53%**. The record shows discharge against medical advice, six prior admissions in 12 months and seven medications. Follow-up status is unknown. |
| What happens next? | Nurse-1 receives a clinician escalation marked **Pending clinician review**. The CSV separates recorded facts from model contributions so staff can check the explanation. |
| What happens when capacity runs out? | Of 210 encounters, 206 unique patients remained after deduplication. The team selected 50. Nurses received 29 assignments and the pharmacist received 15. **Six pharmacy cases were deferred** when the pharmacist reached capacity. |

The [weekly report](FULL_CODE/reports/phase3_cds_summary.json) records these counts under `sample_week_call_list_summary`. Selection does not establish that a call took place.

## Results and evidence

| Measure on 5,474 held-out first stays across 26 weeks | Organizer baseline | Lumera v1.1.0 |
| --- | ---: | ---: |
| Competition score | 0.4455 | **0.5153** |
| Average precision | 0.2324 | **0.3113** |
| Weekly Recall@50 | 0.4671 | **0.5328** |
| Expected calibration error, lower is better | 0.0172 | **0.0112** |

At the same 50-slot limit, weekly Recall@50 improved by **6.57 percentage points** on historical validation. In the [validation report](FULL_CODE/reports/phase2_final_evaluation_and_production.json), compare `baseline_logreg` and `selected_v1_1_0_first_stay_oof_platt` under `primary_26w_first_stay_evaluation`. Hidden-test performance is unknown.

The [official CSV](submission/H3_predictions.csv) contains 5,486 predictions, one per organizer test stay. The [release preflight](FULL_CODE/reports/phase6_submission_preflight.json) reproduced all 5,486 scores exactly using the frozen model.

| HC-03 requirement | Evidence |
| --- | --- |
| Calibrated score for every discharge | [Official CSV](submission/H3_predictions.csv) · [Model card](FULL_CODE/docs/FINAL_MODEL_CARD.md) · [Scoring engine](FULL_CODE/src/h3_readmission/engine.py) |
| Patient-specific explanations | [TreeSHAP and recorded discharge facts](FULL_CODE/src/h3_readmission/patient_intelligence.py) |
| 50-slot weekly worklist with staff limits | [Allocation rules](FULL_CODE/src/h3_readmission/prioritization.py) · [One-page export implementation](FULL_CODE/src/h3_readmission/call_list.py) |
| Bias audit and mitigation | [Age, sex and payer results and allocation comparison](FULL_CODE/reports/phase3_cds_summary.json) · [Fairness and safety report](FULL_CODE/docs/competition_pack/CLINICAL_SAFETY_FAIRNESS_AND_IMPACT.md) |
| Estimated readmissions averted | [Scenario assumptions and calculation](FULL_CODE/src/h3_readmission/impact_and_fairness.py) · [Scenario results](FULL_CODE/reports/phase3_cds_summary.json) |
| Recommended interventions and clinician review | [Intervention rules](FULL_CODE/src/h3_readmission/interventions.py) · [Role permissions](FULL_CODE/src/h3_readmission/api/auth.py) |

## Run locally

The verified Windows setup uses **Python 3.14, Node.js 22, and Git**. Pre-stage the organizer pack and dependencies before going offline. The **staff demo runs on localhost** and needs no AWS account, Groq key, Android device, or watch.

1. Place the official organizer pack in `H3_30Day_Readmission_Risk/H3_30Day_Readmission_Risk/` at the repository root. That folder should contain `evaluate.py`, `README.md`, `baseline/`, and `data/`. The required data files are `train.csv`, `train_labels.csv`, `test.csv`, and `icd10_reference.csv`. The submission zip excludes this pack. [Configured paths](FULL_CODE/configs/phase0_config.yaml)

2. From the repository root, install dependencies and build the staff frontend.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r FULL_CODE\requirements-lock.txt
   npm --prefix FULL_CODE/frontend ci
   npm --prefix FULL_CODE/frontend run build
   ```

3. Use the trusted frozen bundle if it was supplied separately. Put `production_model.joblib` and `manifest.json` under `models/production/`. If you only have the source zip, reconstruct the model in a disposable clone using the organizer pack.

   ```powershell
   $env:PYTHONPATH = 'FULL_CODE/src'
   .\.venv\Scripts\python.exe -m h3_readmission.phase2_finalize
   ```

   Reconstruction writes `models/production/reconstructed_predictions.csv`. Its scores can vary across environments. The release always uses the committed [`submission/H3_predictions.csv`](submission/H3_predictions.csv).

4. In the same PowerShell session, set distinct passwords of **16 or more characters** for the roles you plan to use. Unconfigured accounts remain disabled. The database path below is suitable for the demo.

   ```powershell
   $env:H3_STAFF_PASSWORD_COORDINATOR = Read-Host -MaskInput 'Coordinator password'
   $env:H3_STAFF_PASSWORD_REVIEWER = Read-Host -MaskInput 'Reviewer password'
   $env:H3_STAFF_PASSWORD_ADMIN = Read-Host -MaskInput 'Admin password'
   $env:H3_AUTH_SECRET = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   $env:H3_DB_PATH = "FULL_CODE/data/demo-$([guid]::NewGuid().ToString('N')).sqlite"
   $env:PYTHONPATH = 'FULL_CODE/src'
   Remove-Item Env:GROQ_API_KEY, Env:H3_DATABASE_URL -ErrorAction SilentlyContinue
   .\.venv\Scripts\python.exe -m uvicorn h3_readmission.api.app:app --host 127.0.0.1 --port 8011
   ```

5. Check [API readiness](http://127.0.0.1:8011/api/v1/health/ready), then open [staff sign-in](http://127.0.0.1:8011/signin). Use `coordinator`, `reviewer`, or `admin` with the corresponding password. [Environment settings](FULL_CODE/.env.example) · [Troubleshooting](FULL_CODE/docs/TROUBLESHOOTING_GUIDE.md)

<details>
<summary>Offline staging and other environments</summary>

- On the demo laptop, install the locked dependencies and build once before disconnecting. For a fresh offline install, stage the full Python wheelhouse for that laptop’s platform and Python version, plus the npm cache. Use `pip install --no-index --find-links <wheelhouse> -r FULL_CODE/requirements-lock.txt` and `npm --prefix FULL_CODE/frontend ci --offline`. Install Playwright Chromium while online if you will run the automated browser rehearsal.
- On Linux or macOS, use `.venv/bin/python`, set the same variables with `export`, and run the same Python modules from the repository root. Verify the locked wheels on the target system before the demo.
- Android is optional. Build instructions, ADB reverse, enrollment, and hardware requirements are in the [patient app handoff](FULL_CODE/docs/LUMERA_PATIENT_DELIVERY.md). Use a labeled synthetic scenario when physical hardware is unavailable.

</details>

## Demo

1. **Intake and risk.** Sign in as coordinator and open **Registration & PDF**. Import a synthetic CSV/XLSX or preview a sample PDF. Check extracted fields, correct validation issues, confirm a record, and open its explanation in **Patients & AI Analysis**. [Sample PDFs](FULL_CODE/demo_pdfs/demo/)
2. **Weekly allocation.** In **Priority Call List**, select week `2025-11-24` and generate the list. Show the 50-call cap, staff assignments, and CSV/PDF exports. A safety-flagged patient outside the call budget still appears for clinician review. Switch to the reviewer account to approve a worklist.
3. **Model evidence.** Use the reviewer account for **Fairness & Validation**, the coordinator account for **Risk Analytics**, or the admin account for **Model Information**. State that scenario impact depends on assumptions about contact and intervention effectiveness.
4. **Optional recovery story.** Issue a synthetic patient invitation, replay a check-in, and compare the stable and worsening scenarios. Show how a proposal can change while the discharge score stays fixed. [Extended walkthrough](FULL_CODE/docs/JURY_10_STEP_DEMO_SCRIPT.md)

## Model, fairness, and limits

CatBoost scores discharge-time features such as ICD-10 groups, prior use, treatment, and available labs. The selected version uses patient-disjoint folds, out-of-fold Platt calibration on first stays, and same-stay duplicate harmonization. TreeSHAP shows how recorded features contributed to the estimate. The contributions are associations.

The organizer score combines average precision (40%), weekly Recall@50 (40%), and calibration (20%). [Scoring and leakage controls](FULL_CODE/docs/competition_pack/FINAL_MODEL_EVIDENCE_AND_REPRODUCIBILITY.md)

The age audit found the lowest allocation recall among patients under 40. In a **retrospective simulation**, reserving 8 of the 50 weekly slots for this group raised its recall from **25.4% to 40.7%**, while total readmissions reached rose from **338 to 342**. The live list uses the standard allocation policy. [Subgroup data and policy comparison](FULL_CODE/reports/phase3_cds_summary.json)

Lumera is a synthetic-data decision-support prototype. It is unsuitable for diagnosis, prescribing, and emergency triage. The background trainer uses confirmed outcomes after the 30-day window and saves a candidate model for evaluation. Staff predictions use the frozen production model. [Model card and limits](FULL_CODE/docs/FINAL_MODEL_CARD.md)

**How many readmissions might outreach avert?** The [26-week moderate scenario](FULL_CODE/reports/phase3_cds_summary.json) sums predicted risk across the selected patients to 388.426 expected events. Assuming 75% successful contact and an 18% relative reduction among those reached gives `388.426 × 0.75 × 0.18 ≈ 52.4` potentially averted readmissions. The estimate depends on both assumptions. The synthetic data cannot establish a treatment effect.

## Architecture and disclosures

| Component | Where to inspect |
| --- | --- |
| React and TypeScript staff workspace | [Frontend](FULL_CODE/frontend/) |
| FastAPI, role permissions, and SQLite persistence | [Backend](FULL_CODE/src/h3_readmission/api/) · [API contracts](FULL_CODE/docs/LUMERA_BACKEND_API_CONTRACTS.md) |
| Inference, call allocation, explanation, and audit logic | [Core Python package](FULL_CODE/src/h3_readmission/) |
| Optional Android patient app and recovery scenarios | [Patient app](FULL_CODE/patient_app/) · [Recovery service](FULL_CODE/src/h3_readmission/wearables/) |

The server checks staff permissions and scopes each patient token to a single enrollment. The local guide answers from curated [Lumera documentation](FULL_CODE/docs/README.md).

OpenAI Codex and Anthropic Claude assisted development and review. CatBoost computes risk locally. Optional Groq text generation is disabled without a key and cannot change a score, rank or approval. See the [AI disclosure and third-party notices](FULL_CODE/docs/AI_USAGE_AND_ORIGINALITY.md) for the roles of each tool, external data flows and attribution.

## Tests

Run these commands from the repository root after steps 1–3 of [local setup](#run-locally). The full Python suite uses the organizer pack and production model. For a quick check with only the installed dependencies, run the first three commands.

```powershell
$env:PYTHONPATH = 'FULL_CODE/src'
.\.venv\Scripts\python.exe -m pytest -q FULL_CODE/tests/test_call_list_print.py
npm --prefix FULL_CODE/frontend test
.\.venv\Scripts\python.exe -m pytest -q FULL_CODE/tests
```

| What to verify | Where to read the assertions |
| --- | --- |
| Time separation, patient overlap, calibration and model reload | [Model validation tests](FULL_CODE/tests/test_phase2.py) |
| Staff limits, SHAP explanations, approved worklist protection, permissions and subgroup recall | [Workflow regression tests](FULL_CODE/tests/test_phase6.py) |
| Printable risk explanations and the staff interface | [Call-list formatting](FULL_CODE/tests/test_call_list_print.py) · [Frontend tests](FULL_CODE/frontend/src/App.test.tsx) |
| Guide answers, role-aware navigation and offline fallback | [Retrieval tests](FULL_CODE/tests/test_workspace_help.py) · [Guide interactions](FULL_CODE/frontend/src/components/WorkspaceHelp.test.tsx) |

## Verification and submission

The Windows release checks covered the production build, 11 frontend tests and a frozen CSV preflight. The [browser and API rehearsal](FULL_CODE/frontend/e2e_evaluation.mjs) uses a separate synthetic database and blocks external browser requests. It checks permissions, scoring, SHAP, spreadsheet intake, a 50-slot worklist, approval, PDF and CSV exports, recovery and navigation from the guide. A second physical laptop with Wi-Fi off and physical Android/watch behavior remain separate checks.

To reproduce the automated rehearsal, start the API with a fresh SQLite file, configure the coordinator, reviewer, and admin accounts, and run the following from a second terminal with those same role passwords set in its environment.

```powershell
$env:H3_E2E_URL = 'http://127.0.0.1:8011'
node FULL_CODE/frontend/e2e_evaluation.mjs
```

The rehearsal writes synthetic records and changes staff availability in its evaluation database. Use the [test suite](FULL_CODE/tests/) and [submission preflight](FULL_CODE/scripts/submission_preflight.py) for additional checks.

The source archive contains this README, `.gitignore`, `FULL_CODE/`, and the [committed prediction CSV](submission/H3_predictions.csv). It excludes the organizer pack, trained model files, runtime databases, build output, and secrets.
