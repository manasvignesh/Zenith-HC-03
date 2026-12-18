# ZENITH'26 HC-03 — Competition checkpoint audit

> **Historical record.** This audit describes the branch identified below. The [release README](../../../README.md) contains current verification instructions and the [prediction preflight](../../reports/phase6_submission_preflight.json) records checks against the frozen model.

**Track:** Healthcare · **Problem Statement:** HC-03 / H3 — *Predicting the 30-Day Readmission — And Doing Something About It*  
**Active Checkpoint Branch:** `opt/zenith26-review-fixes` (extends `feat/wearable-care-ecosystem` `dae1239`, `redesign/product-ux` `32d7e58`, `main` `d062c35`; `backup-9c38f4a` & `backup-dae1239` tagged)

---

## 1. Overall Competition Readiness Assessment

**Verdict: GO (Pending Final Automated & Live Verification Pass on Branch `opt/zenith26-review-fixes`)**

The prototype integrates an intact, reproducible tabular ML prediction engine (`h3_prod_v1.1.0`) with a resource-constrained care-coordination application, Lumera-style light-mode glassmorphism clinical UX, offline native Android companion APK (`com.hc03.patient`), physical smartwatch verification (`Fire-Boltt FB BSW052`, firmware `MOY-OYX3-2.0.4`), longitudinal recovery intelligence, configurable staff workload limits (`2` nurses, `1` pharmacist), genuine batch TreeSHAP Monday call list explanations, and deterministic agentic replanning—while strictly enforcing the 50-patient/week outreach limit and clinical safety boundaries.

---

## 2. Judging Criteria Evidence Matrix (Honest Strengths vs. Weaknesses)

*(No imaginary jury scores are assigned; strengths and gaps reflect inspected code and test evidence.)*

| Official Criterion (Weight) | Strongest Evidence in Repo | Honest Remaining Weaknesses / Gaps |
| :--- | :--- | :--- |
| **Problem Framing (20%)** | Directly targets `unplanned_30d` (excluding planned readmissions from positive labels), addresses messy labs/ICD/duplicates (`15%` missingness, 282 HIGH-confidence test duplicates harmonized), and keeps the 50-patient/week limit + 2-nurse/1-pharmacist workload limits central across official, operational, and wearable workflows. | Real Chandrapuri hospital workflow is simulated (`50/week` limit, `2` nurses, `1` pharmacist); external clinical utility is unvalidated. |
| **Technical Soundness (25%)** | Temporal/entity-separated splits avoiding leakage; 7 model families benchmarked; genuine batch TreeSHAP raw log-odds paired with observed clinical facts; FastAPI + SQLite + SHA-256 tamper-evident audit chain; password-enforced auth (`401` on empty passwords; legacy passwordless endpoint disabled in the current code); isolated `H3_ENABLE_WEARABLES=0` core fallback. | `patient_app` local SQLite buffer (`LocalTelemetryStore`) relies on ADB tunnel or private LAN demo setup (`usesCleartextTraffic=true` for local `127.0.0.1` demo); cloud TLS/SSO is out of prototype scope. |
| **Hidden-Test Performance (20%)** | `26w first_stay` test-scale OOS (`n=5,474`, `obs_prev=11.82%`): Primary score **`0.515330`** (`h3_prod_v1.1.0`, `first_stay` OOF Platt) vs official LogReg baseline **`0.445503`** (`AUC-PR 0.311327`, `Recall@50 0.532815`, `ECE 0.011163`, `ROC-AUC 0.762869`, `Brier 0.093253`); exact clean-room rebuild (`max_abs_diff = 0.0` across all `5,486` rows). | Unlabeled `test.csv` prevalence cannot be directly observed; **hidden test score is genuinely unknown.** Cross-prevalence sensitivity is documented in `phase2_calibration.json`. |
| **Real-World Usability (15%)** | Light-mode glassmorphism clinical workbench (`Home`, `Priority patients`, `Recovery monitoring`, `Care journey`, `Team workload`, `Insights`) + simple 5-tab Android patient app + 1-page Monday morning PDF/CSV export with `observed_clinical_facts` & `model_risk_drivers_non_causal` + `Model Intelligence` interactive Lab. | Manual Android phone walkthrough covered enrollment + physical `FB BSW052` BLE sync + Health Connect permission detection; Check-in & Reports UI were verified via backend API tests plus unit tests. |
| **Responsibility (15%)** | Explicit `age`/`sex`/`payer` OOS bias audit + bootstrap CIs + 5-policy mitigation comparison (`floor5_u40`, `floor8_u40`, `proportional_age_quotas` trade-off analysis); `hardware_test` hard-isolated from clinical agent/queue; `DEFERRED-PHARMACIST` & `DEFERRED-PHARMACIST-CAPACITY` boundaries; human `clinical_reviewer` approval gate. | Literature-informed intervention rules and longitudinal recovery thresholds (`Policy v1.0.0`) are unvalidated demonstration heuristics. |
| **Demonstration (5%)** + On-Site Adaptability | Single continuous 10-scene synthetic patient story, real smartwatch hardware demo, `pharmacist_available=False` & tight workload capacity live replanning, offline deterministic execution (`0` external API keys), and modular `policy.json` + `/config` live versioning. | Live physical watch demo requires disconnecting Da Fit companion link so `FB BSW052` responds reliably; core fallback mode ready if venue RF/BT is congested. |

---

## 3. Defects Discovered & Fixed During Final Audit

1. **P0 — `hardware_test` Personal Telemetry Leakage into Agent & Queue:** Previously `ingest_telemetry_batch` allowed `hardware_test` syncs to trigger clinical agent tasks and appear in `/wearables/priority-queue`. **Fixed:** Hard-blocked `hardware_test` batches from invoking `agent_orchestrator`, excluded `hardware_test`-only enrollments from clinical recovery queue promotion, added `/api/v1/wearables/diagnostics/purge`, and scrubbed personal MAC/tokens/readings from distributable docs/screenshots.
2. **P1 — Priority Indicator Saturation at `100.0`:** Previously `min(100.0, base + boost)` clamped both `56.32%` (`IPD-6DJK3MO2`) and `28.23%` (`IPD-CQI01G92`) drift patients identically at `100.0`. **Fixed:** Replaced with unclamped operational points (`base + boost`, labeled `pts`), strictly preserving baseline risk differentiation (`100.32 pts` vs `72.23 pts` under full cardiorespiratory drift).
3. **P1 — Reviewer Proposal Worklist Sync Gap (`apply_to_worklist=True`):** Previously approving with `apply_to_worklist=True` only checked capacity without updating the active operational worklist or `interventions`. **Fixed:** Now appends/updates the active `worklists.payload_json` (strictly `<= 50`, never displacing existing approved patients) and inserts a secondary `RULE-WRB` `interventions` row (`is_primary=0`, avoiding unique-patient double counting), exposed in UI via `"Approve & Sync Call List"`.
4. **P0 — Missing Android `LocalTelemetryStore.kt` in `.gitignore` & Missing Logger Import:** `.gitignore`'s `data/` matched `com/hc03/patient/data/LocalTelemetryStore.kt`, and `api/service.py` used `logger.warning` without defining `logger`. **Fixed** via explicit `.gitignore` negation (`!FULL_CODE/patient_app/.../data/*.kt`) and `logging.getLogger(__name__)`.
5. **P1 — Out-of-Scope Telemetry Types (`calories_kcal`, `sleep_stage`, `WORKOUT_SUMMARIES`):** Removed general-fitness calories/workouts and unverified sleep stages cleanly; verified HTTP `422` rejection in `test_wearables_and_agent.py`.
6. **P1 — Branded/Bonded BLE Watch Discovery & GATT MTU Fallback (`SM_S721B`):** Live testing caught that `FB BSW052` stopped BLE advertising while bonded to `Da Fit`, and missing `onMtuChanged` callbacks could skip `discoverServices()`. **Fixed** in `MoyoungBleAdapter.kt` + live status UI in `MainActivity.kt`.

---

## 4. Strongest Competitive Differentiators

1. **Complete Continuity Loop (`Predict -> Monitor -> Adapt -> Approve`):** Goes beyond static ML scoring by integrating post-discharge observations and operational staff constraints while leaving the frozen CatBoost score untouched.
2. **Genuine Non-Mocked Engineering Across 3 Tiers:** Independently benchmarked CatBoost + TreeSHAP (`max_abs_diff = 0.0`), real Android BLE GATT integration verified against physical hardware (`FB BSW052`), and event-driven replanning (`DEFERRED-PHARMACIST`) rather than hardcoded LLM theater.
3. **Honesty Under Scrutiny:** Explicitly discloses semi-independent holdout limits, calibration vs. discrimination tradeoffs, `<40` floor null recall gain, unvalidated demonstration recovery indicators, and wearable equality guarantees.
