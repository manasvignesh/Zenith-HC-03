> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](../FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# ZENITH'26 HC-03 — Presentation, Architecture & 10-Scene Live Demo Script

## 1. Product Architecture Diagram

```mermaid
flowchart LR
    D["Discharge Record (95 features)"] --> ML["Frozen CatBoost h3_prod_v1.0.0\nCalibrated Discharge Risk + TreeSHAP"]
    ML --> WL["50-Patient/Week Call List\n(Dups collapsed, Staff-routed)"]
    W["Fire-Boltt FB BSW052 / Health Connect\n(hardware_test isolated diagnostic mode)"] -.->|"WearableAdapter"| APP["Android Patient App\nCheck-in + Reports + Consent"]
    S["Clearly Labeled Synthetic Telemetry\n(7-day recovery streams)"] --> RE["Recovery Intelligence v1.0\nMissing/Zero + Quality + Trends"]
    ML --> AG["Deterministic 13-Tool Agent\nCapacity & Staff Preconditions + Replan"]
    RE --> AG
    AG --> UI["Hospital Workbench\nHuman Reviewer Approval + SHA-256 Audit"]
    UI -->|"apply_to_worklist (cap <= 50)"| WL
```

---

## 2. Core Pitch Variants

- **60-Second Elevator Pitch:** Chandrapuri Hospital discharges ~200 patients a week but can only call 50. Most solutions stop at a raw discharge risk score. We predict calibrated 30-day unplanned readmission risk at discharge (`CatBoost + TreeSHAP`, improving primary score `21.67%` and reducing calibration error `64.8%` over the baseline on locked holdout), then connect a patient Android app and wearable recovery intelligence (`Fire-Boltt FB BSW052` BLE + Health Connect) to a deterministic 13-tool agent orchestrator. When recovery drifts—or when a pharmacist becomes unavailable—the agent adapts operational review proposals within the exact 50-patient cap while never touching the frozen CatBoost probability and always requiring human approval.
- **3-Minute Structure:** (1) 50/week crisis & blind spot after discharge (`0:30`) -> (2) ML rigor, calibration, TreeSHAP, duplicate harmonization (`0:50`) -> (3) Wearable-connected Android app + Recovery Intelligence + Non-saturating operational priority (`0:50`) -> (4) Agentic pharmacist-replanning + approval + fairness/impact humility (`0:50`).
- **5-Minute Technical Walkthrough:** Run the 10-scene live workflow below (`~30s/scene`), showing Model Lab, Monday morning PDF call list, `FB BSW052` diagnostic connect/sync, `IPD-6DJK3MO2` dual-stream comparison, `pharmacist=False` live replanning, Reviewer sync to call list, Audit hash verification, and Impact scenarios.

---

## 3. Slide Deck Blueprint (13 Concise Slides — Use Real Screenshots Only)

1. **Title:** Proposed Identity + HC-03 Continuity Loop (*Predict before discharge. Monitor after discharge. Adapt care throughout recovery.*)
2. **Problem:** Chandrapuri District Hospital — ~200 discharges/week vs `50` outreach capacity (`2` nurses, `1` pharmacist) + post-discharge blind spot.
3. **Why Risk Score Alone Fails:** Uncalibrated `"70%"` misallocates slots; messy ICD-10/labs/duplicates waste calls; discharge risk misses post-discharge deterioration.
4. **End-to-End Architecture:** Two-tier intelligence diagram (Frozen CatBoost Layer vs Longitudinal Recovery Layer + Android App + Agent Orchestrator).
5. **ML Engineering & Data Hygiene:** `20,044` train / `5,486` test, `95` features, missingness flags, `184` ICD-10 normalization, duplicate harmonization (`282` test rows), entity/temporal leakage prevention.
6. **Locked Holdout Performance (`0.4046 -> 0.4923`):** Leaderboard chart + calibration curve (`ECE 0.0416 -> 0.0147`) + semi-independent disclosure.
7. **Explainable Patient Intelligence:** TreeSHAP screenshot + Model Laboratory live prediction + non-causal disclaimer.
8. **Patient App & Multi-Vendor Wearables:** Phone scan screenshot (`mobile_03_scan_result.png`) + `WearableAdapter` diagram + `FB BSW052` verified vs unverified matrix.
9. **Controlled Recovery Proof (`IPD-6DJK3MO2`):** Same patient (`56.32%` frozen risk), contrasting `stable_recovery` (`56.32 pts`, `continue_standard_monitoring`) vs `cardiorespiratory_drift` (`escalate_wearable_review`).
10. **Agentic Adaptation (`pharmacist=False`):** `hospital_01` + `hospital_02` screenshots showing 13 typed tools -> tool #14 `replan_for_environment_change` -> `DEFERRED-PHARMACIST`.
11. **Human Approval, 50-Cap & Audit:** `hospital_04`, `hospital_05`, `hospital_06` screenshots (`VALID` SHA-256 hash chain, `Approve & Sync Call List`).
12. **Fairness Honesty & Hypothetical Impact:** `<40` `7.08%->10.62%` selection vs `26.83%` recall insight; non-wearable protection; `16.54 / 28.62 / 45.05` scenario table.
13. **Deployment Boundary & Close:** Prototype disclaimers, offline clean-room guarantees, *"Predict before discharge. Monitor after discharge. Adapt care throughout recovery."*

---

## 4. Ten-Scene Continuous Live Demo Script

1. **Scene 1 (Problem):** Open `Home` -> show `5,486` test encounters across `26` weeks, `50` weekly outreach cap Ring, `2` nurses + `1` pharmacist.
2. **Scene 2 (ML & SHAP):** Open `Model intelligence` -> change `n_discharge_medications` (`4 -> 11`) or `creatinine` on a synthetic profile -> show real CatBoost calibrated inference + TreeSHAP risk drivers.
3. **Scene 3 (50-Patient Call List):** Open `Priority patients` -> generate Monday morning operational list (`50` unique entities, duplicates collapsed) -> preview CSV/PDF export.
4. **Scene 4 (Physical Hardware Diagnostic):** Launch `HC-03 Recovery` on Android phone (`adb reverse tcp:8011 tcp:8011`), disconnect `FB BSW052` from Da Fit, open **Watch** tab -> **MoYoung BLE** -> scan & verify `FB BSW052` firmware/sync in isolated `hardware_test` diagnostic mode (*explicitly note personal diagnostics are blocked from synthetic hospital lists*).
5. **Scene 5 (Recovery Monitoring):** Open `Recovery monitoring` -> select `IPD-6DJK3MO2` (`Synthetic Recovery Stream`), show 7-day timeline (`96% -> 90%` SpO2 dip, steps drop, callback check-in) + movement-sleep disclaimer.
6. **Scene 6 (Changing Decisions, Frozen Risk):** Click `Stable Recovery` -> notice Frozen CatBoost stays `56.32%`, indicator drops to `56.32 pts`, proposal = `continue_standard_monitoring`. Click `Cardiorespiratory Drift` -> Frozen CatBoost STILL `56.32%`, indicator rises, proposal flips to `escalate_wearable_review`.
7. **Scene 7 (Agentic Replanning):** Sign in as `admin` -> `Configuration` -> uncheck **Pharmacist Available** -> save (`1.0.1`) -> open `Agent activity` showing tool #14 `replan_for_environment_change` -> `DEFERRED-PHARMACIST` on polypharmacy patient `IPD-CQI01G92`.
8. **Scene 8 (Human Approval & Audit):** Sign in as `reviewer` (`Dr. Rao`) -> `Recovery monitoring` -> click `Approve & Sync Call List` -> inspect `Audit history` (`Hash Chain Integrity: VALID`).
9. **Scene 9 (Return to 50-Cap Problem):** Open `Recovery priority queue` tab -> show non-wearable standard care preserved + `50` cap fairness audit.
10. **Scene 10 (Impact & Close):** Open `Insights` -> run Conservative/Moderate/Optimistic scenarios (`16.54 / 28.62 / 45.05` hypothetical readmissions averted over 26 weeks) -> close cleanly.

### Fallback Demo Checklist (`H3_ENABLE_WEARABLES=0` or No Venue RF)
If Bluetooth/phone fails on stage: toggle synthetic scenario directly in `Recovery monitoring` (or start backend with `$env:H3_ENABLE_WEARABLES="0"` for pure Core HC-03 fallback demonstration). Zero Wi-Fi or internet needed.
