> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](../FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# HC-03 — On-Site Surprise Challenge Playbook, File Map, Disaster Recovery & Submission Checklist

## 1. Module & File Location Quick-Map

| Need to Modify | Exact Files | Owner |
| :--- | :--- | :--- |
| Weekly cap (`K`), waitlist size, staff availability defaults | `FULL_CODE/config/policy.json` (or `cds_config.py`) + live `/config` | Manas / Manaswi |
| Official / operational call-list ranking & fairness floor | `FULL_CODE/src/h3_readmission/prioritization.py`, `api/service.py` | Manas / Himasri |
| New feature engineering, ICD-10 rules, lab thresholds | `FULL_CODE/src/h3_readmission/features.py`, `preprocessing.py`, `clean.py` | Himasri |
| Production training & `submission/H3_predictions.csv` rebuild | `FULL_CODE/src/h3_readmission/phase2_finalize.py`, `engine.py` | Himasri |
| Intervention categories & clinical safety rules | `FULL_CODE/src/h3_readmission/patient_intelligence.py`, `safety.py` | Laasya / Manas |
| Wearable thresholds, alerts, daily/weekly reports | `FULL_CODE/src/h3_readmission/wearables/recovery_engine.py` | Laasya / Manas |
| Agent tool routing, replanning, worklist sync | `FULL_CODE/src/h3_readmission/wearables/agent_orchestrator.py`, `wearables/service.py` | Manas |
| Hospital React UI pages | `FULL_CODE/frontend/src/pages/` (`PriorityPatientsPage`, `RecoveryMonitoringPage`, `AgentActivityPage`, etc.) | Manas |
| Android patient UI, BLE & Health Connect | `FULL_CODE/patient_app/app/src/main/java/com/hc03/patient/` (`MainActivity.kt`, `MoyoungBleAdapter.kt`) | Manaswi / Laasya |

---

## 2. Surprise Challenge Playbook (Rapid Impact Map)

1. **Weekly capacity changed (`50 -> 30` or `75`):** Update `default_weekly_capacity` in `/config` (no code rebuild needed!), re-check `prioritization.py` & agent `check_weekly_outreach_capacity`, verify `pytest test_phase6.py` & `test_wearables_and_agent.py`. *Rollback:* Revert `/config` or `git checkout`.
2. **Staff unavailable / reduced (nurse or pharmacist count drops):** Update `Config` (`pharmacist_available=false` or `nurse_count`) -> `replan_for_environment_change` runs automatically. *Risk:* Never reassign pharmacist tasks to nurses.
3. **New fairness constraint (e.g., mandatory payer or department floor):** Implement deterministic quota/tie-breaker inside `prioritization.py` (`build_operational_weekly_call_list`), keeping `select_official_top_k_encounters` aligned if requested, and verify fairness report + unit tests.
4. **Additional intervention type / rule:** Add rule inside `patient_intelligence.py` + role mapping in `agent_orchestrator.py` + `INTERVENTION_TRANSITIONS` check.
5. **New eligibility / exclusion rule (e.g., exclude hospice / LAMA):** Filter or bucket inside `prioritization.py` with explicit audit note rather than mutating model scores.
6. **Modified test dataset or new columns (`new_test.csv`):** Re-run `preprocessing.py` -> `features.py` -> verify whether `h3_prod_v1.0.0` needs retraining (`phase2_finalize.py`) OR schema adapter; NEVER edit `submission/H3_predictions.csv` manually!
7. **Additional reporting / call-list CSV/PDF column:** Edit `FULL_CODE/src/h3_readmission/call_list.py` and re-test `test_impact_arithmetic_no_double_counting_and_call_list_export`.
8. **New `evaluate.py` weights or metric:** Update evaluation script / verification reports (check whether official submission optimization changes before altering frozen CatBoost!).
9. **Venue BLE congestion / wearable change:** Use **Health Connect** or **Synthetic Demo Stream** on phone, or set `$env:H3_ENABLE_WEARABLES="0"` for Core Fallback Demo.
10. **Additional workflow approval / two-person signoff rule:** Extend `api/auth.py` permissions + `api/storage.py` state transitions + `wearables/service.py` `review_proposal`.

---

## 3. On-Site 36-Hour Execution Cadence

1. **Opening Stage (0–2h):** Read confidential surprise brief completely -> classify blocking vs stretch changes -> tag current Git commit -> assign Manas (backend/agent), Himasri (ML/eval/submission), Laasya (safety/wearables/rules), Manaswi (UI/mobile/PDF/workflow).
2. **Implementation Stage (2–18h):** Knock out submission-blocking ML/prioritization changes first (`P0`) -> modular config/backend changes (`P1`) -> UI/mobile updates (`P2`). Run targeted `pytest` every 60–90 mins.
3. **Integration Stage (18–26h):** Rebuild frontend (`npm run build`), rebuild Android APK if edited, test complete 10-scene flow + `hardware_test` isolation.
4. **Final Verification Stage (26–32h):** Run ALL `49+` automated tests, `submission_preflight.py`, verify frozen/updated model SHA-256, build clean candidate zip from fresh clone, export offline backup. **Freeze code >= 2 hours before judging.**
5. **Jury Stage (32–36h):** Live demo driver on `127.0.0.1:8011` (`H3_ENABLE_WEARABLES=1`, fallback plan ready). Each member defends their own real work.

---

## 4. Disaster Recovery Matrix (15 Failure Modes)

| Failure Mode | Immediate Recovery Action |
| :--- | :--- |
| **Smartwatch disconnects / won't scan** | Disconnect watch inside **Da Fit** app, wake watch screen, tap **Scan / Find Devices** (`MoyoungBleAdapter` now includes bonded devices too). Fallback: switch phone to **Synthetic Demo Stream**. |
| **Low smartwatch battery (<15%)** | Plug magnetic USB charger; use cached/deduplicated SQLite measurements or synthetic demonstration stream on stage. |
| **Phone screen locks / ADB drops** | Re-unlock phone, run `adb devices` & `adb reverse tcp:8011 tcp:8011`; buffered SQLite telemetry syncs automatically via `WorkManager`. |
| **Bluetooth permissions revoked** | Tap **Grant Bluetooth** inside **Watch** tab (or Settings -> Apps -> HC-03 Recovery -> Permissions). |
| **Missing telemetry / delayed sync** | App continues offline buffering in `LocalTelemetryStore`; hospital displays honest `"stale >24h / missing"` notice rather than fake zero values. |
| **Duplicate sync packets** | Blocked cleanly by SQLite `UNIQUE(source_adapter, measurement_type, measured_at, source_record_id, provenance)` (`records_deduplicated` reported). |
| **Backend restart / crash** | Launch cleanly via `uvicorn h3_readmission.api.app:create_app --factory --host 127.0.0.1 --port 8011`; SQLite persists all state across restarts. |
| **Occupied server port (`8000`/`8011`)** | Change `$env:H3_PORT="8012"` + `adb reverse tcp:8011 tcp:8012` (or update URL in Privacy tab). |
| **Invalid config attempt** | Backend Pydantic validates bounds; `/config` retains last valid snapshot (`config_snapshots`) and logs versioned audit entry. |
| **Unavailable pharmacist** | Intended live behavior: triggers automatic `DEFERRED-PHARMACIST` replanning without nurse scope violation. |
| **Expired login session / 401** | Click **Sign out** and sign in with demo role button (`Open care workbench`); patient app re-enrolls with fresh coordinator code if revoked. |
| **Missing `production_model.joblib`** | Rebuild offline cleanly in ~36s via `python -m h3_readmission.phase2_finalize`. |
| **No venue internet / external AI blocked** | Zero external network dependencies at runtime; Core + Android tunnel operate 100% localhost (`127.0.0.1`). |
| **Failed PDF export / frontend issue** | Fallback CSV endpoint `/api/v1/worklists/{id}/export/csv` + clean `npm run build` / `H3_ENABLE_WEARABLES=0` core mode. |

---

## 5. Final Submission Archive Checklist (`<teamID>_H3.zip`, Do NOT Invent Team ID!)

- Required tracked root entries ONLY: `README.md`, `.gitignore`, `FULL_CODE/`, `submission/H3_predictions.csv` (and optional `LICENSE` if permitted).
- `submission/H3_predictions.csv`: exact `5,486` rows, columns `encounter_id,risk_score`, `0` NaNs, all finite in `[0, 1]`, exact ID match against `data/test.csv`.
- Strictly **EXCLUDED** via `.gitignore` / clean archive (`git archive`): `H3_30Day_Readmission_Risk/`, `data/`, `models/`, `.venv/`, `node_modules/`, `FULL_CODE/frontend/dist/`, `.gradle/`, `.kotlin/`, `*.db*`, `local.properties`, `hardware_investigation/`, secrets, personal watch telemetry/MACs/tokens.
- Always run `submission_preflight.py` after any final code/model edit and verify clean-room unzip before uploading with your official `teamID`.
