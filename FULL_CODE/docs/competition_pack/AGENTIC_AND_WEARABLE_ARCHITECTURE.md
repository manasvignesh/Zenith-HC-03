> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](../FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# HC-03 — Agentic Care Coordination & Wearable Integration Architecture

## 1. Two Strictly Separated Intelligence Layers

1. **Layer 1 — Frozen Discharge Risk Intelligence (`h3_prod_v1.0.0`):** Computes calibrated 30-day unplanned readmission probability from `95` discharge-time features. Never mutated by wearable inputs or `priority_indicator`.
2. **Layer 2 — Longitudinal Recovery Intelligence (`wearables/recovery_engine.py`, Policy `v1.0.0`):** Evaluates post-discharge wearable trends (quiet-window vs mixed HR, SpO2, steps, movement-estimated sleep with explicit non-polysomnography caveats, missing vs zero separation, stale-sync flags, check-ins). Generates structured operational evidence and an **uncapped operational priority points score** (`base_risk * 100 + signal_boost`, labeled explicitly in **`pts`** so it never saturates at `100.0` and never masquerades as a clinical probability).

### Controlled Comparison (`IPD-6DJK3MO2`, Same Patient, Unchanged CatBoost Risk `56.3199%`)
- **`stable_recovery`:** `0` adverse signals -> `56.32 pts` -> `continue_standard_monitoring` (`care_coordinator`).
- **`cardiorespiratory_drift`:** `SIG-SPO2-LOW`, `SIG-RESTING-HR-RISE`, `SIG-ACTIVITY-DROP`, `SIG-PATIENT-CALLBACK` -> **`100.32 pts`** -> `escalate_wearable_review` (`nurse`).

---

## 2. Genuine Event-Driven Agentic Orchestrator (`wearables/agent_orchestrator.py`)

**Honest Classification:** Our current system is an **offline deterministic, event-driven orchestrator** using persistent SQLite task state, duplicate event suppression, bounded tool retries, resource/capacity preconditions, human approval gating, and dynamic replanning—**NOT** an autonomous generative LLM agent. Zero external LLM APIs are required offline.

### 13 Typed Specialist Tools + Replanning Hook
1. `get_patient_discharge_context`
2. `get_frozen_catboost_prediction`
3. `get_patient_explanations`
4. `get_recent_wearable_measurements`
5. `assess_data_coverage_and_quality`
6. `analyze_recovery_trends`
7. `get_previous_interventions`
8. `check_available_staff`
9. `check_weekly_outreach_capacity`
10. `create_proposed_care_review_task`
11. `generate_recovery_report`
12. `request_human_approval`
13. `record_action_outcome`
- Plus **`replan_for_environment_change`:** Invoked automatically on `POST /api/v1/config/update` when staff availability or capacity shifts (e.g., `pharmacist_available=False` replans pending polypharmacy tasks to `DEFERRED-PHARMACIST`, never reassigning pharmacist clinical reconciliation to nurses).

### Worklist & 50-Patient Cap Integration (`wearables/service.py`)
- Reviewers (`clinical_reviewer` RBAC) approve/defer/reject via **Recovery Monitoring** (`"Approve & Sync Call List"` or `"Approve Only"`).
- `apply_to_worklist=True` enforces `check_weekly_outreach_capacity`: adds to active operational `worklists.payload_json["selected"]` only when `< 50` slots exist (otherwise `409 Conflict` prevents silent displacement) and inserts a secondary `RULE-WRB` intervention (`is_primary=0`) without double-counting unique contacted patients.

---

## 3. Modular Wearable Stack & Physical Hardware Boundary

- **Android Kotlin App (`FULL_CODE/patient_app/`):** `MoyoungBleAdapter` (tested live on Fire-Boltt `FB BSW052`, firmware `MOY-OYX3-2.0.4`), `StandardBleSigAdapter`, `HealthConnectAdapter` (AndroidX `1.1.0`), `SyntheticTelemetryAdapter`, and `HealthKitContractStub` (iOS roadmap stub only).
- **Hard Privacy Isolation (Section 15 Enforcement):**
  - `hardware_test` batches (`FB BSW052` diagnostic tests) are stored solely for hardware verification, **blocked** from triggering clinical agent orchestration (`agent_result = None`), **excluded** from `/wearables/priority-queue` operational ranking, and strippable via `/api/v1/wearables/diagnostics/purge`.
  - No personal watch MACs, tokens, or personal vitals appear in datasets, CatBoost inference, submissions, or distributable reports.
