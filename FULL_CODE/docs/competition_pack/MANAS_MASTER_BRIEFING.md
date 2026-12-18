> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](../FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# Teammate Master Briefing — Manas (Team Lead, CSE)

> **How to use this document:** Upload this file into an AI study chat and say: *"Quiz and teach me step-by-step on every section below until I can defend it cleanly to a technical hackathon jury."*  
> **Ownership:** System Architecture, Backend Integration, Agentic Orchestration, Live Demo Driver, Surprise Challenge Integration, Final Technical Decisions.

---

## 1. Project Context & Official HC-03 Problem Statement
- **Track & Title:** ZENITH'26 Healthcare — HC-03: *Predicting the 30-Day Readmission — And Doing Something About It*.
- **Scenario:** Chandrapuri District Hospital discharges ~200 adults/week (`20,044` training stays, `5,486` test stays across `26` weeks). Only **2 nurses + 1 pharmacist** can contact **50 unique patients per week**.
- **Core Loop:** Predict calibrated 30-day **unplanned** readmission risk at discharge (`h3_prod_v1.0.0`, CatBoost, 95 features) -> rank 50 patients/week -> connect post-discharge mobile/wearable observations -> run deterministic 13-tool agent proposals -> adapt when staff availability shifts -> require human reviewer approval before updating the call list.

---

## 2. Core Concepts Explained Clearly (Beginner -> Deep)
1. **Why Two Separate Risk Layers?** CatBoost was trained strictly on 95 *discharge-time* features. Feeding live smartwatch HR into a discharge-trained tree model would cause train-serve schema shift and uncalibrated garbage probabilities. Therefore, **Layer 1** (`calibrated_risk_score`) stays frozen, while **Layer 2** (`RecoveryEngine` + `priority_indicator` in `pts`) ranks operational post-discharge reviews separately.
2. **Deterministic Orchestrator vs. Generative LLM:** What we built (`wearables/agent_orchestrator.py`) is an **offline deterministic event-driven orchestrator**: explicit SQLite task state (`agent_tasks`), deduplication (`UNIQUE(enrollment_id, trigger_event_id)`), bounded retry loop (`attempts <= max_retries+1`), 13 typed specialist tools, approval gates (`proposed_care_changes`), and automatic `replan_for_environment_change` triggered on `update_config()`. Never call it an LLM agent.
3. **Why Worklist Updates Must Never Bypass the 50-Patient Cap:** Approving a wearable proposal (`review_proposal(..., apply_to_worklist=True)`) checks `tool_check_weekly_outreach_capacity`. If the weekly list already holds 50 unique patients and the patient isn't on it, the backend returns HTTP `409 Conflict` instead of silently kicking out an already-approved patient.
4. **Hardware Diagnostic Isolation (`hardware_test` vs. `synthetic`):** `ingest_telemetry_batch` hard-blocks `hardware_test` batches from calling `orchestrator.run_for_event`, and `get_recovery_operational_queue` excludes `hardware_test`-only enrollments so personal smartwatch trials never affect hospital clinical prioritization.
5. **Resilient Core Toggle:** Setting `H3_ENABLE_WEARABLES=0` in `api/app.py` cleanly disables wearable endpoints while all core HC-03 routes (`/worklists`, `/patients`, `/fairness`, `/impact/simulate`, `/audit`) remain 100% functional.

---

## 3. Exact Source Files You Own
- Backend Core & API: `FULL_CODE/src/h3_readmission/api/` (`app.py`, `auth.py`, `service.py`, `storage.py`, `schemas.py`)
- Wearable & Agent Subsystems: `FULL_CODE/src/h3_readmission/wearables/` (`agent_orchestrator.py`, `recovery_engine.py`, `service.py`, `routes.py`, `storage_ext.py`, `auth_patient.py`, `schemas.py`)
- Config & Policies: `FULL_CODE/config/` (`.json` policy thresholds, staff counts, capacity `50`)
- Tests: `FULL_CODE/tests/test_wearables_and_agent.py`, `test_phase4.py`, `test_phase6.py`

---

## 4. Verified Metrics & Live Demo Checkpoints
- **ML (`h3_prod_v1.0.0`):** Locked holdout (`n=2,850`) Primary `0.492326` vs baseline `0.404629` (`AUC-PR 0.228145`, `Recall@50 0.575924`, `ECE 0.014651`); clean-room `submission_preflight.py` `max_abs_diff = 0.0`.
- **Tests:** Backend `40+` passed, Frontend `4` passed, Android `4` passed.
- **Controlled Dual-Stream Proof:** `IPD-6DJK3MO2` keeps frozen risk `56.3199%` while `stable_recovery` proposes `continue_standard_monitoring` (`56.32 pts`) vs `cardiorespiratory_drift` (`escalate_wearable_review`, `100.32 pts`).
- **Audit Chain:** `GET /api/v1/audit/verify` verifies tamper-evident SHA-256 hash chain across `CONFIG_UPDATED`, `AGENT_REPLANNED`, and `CARE_PROPOSAL_REVIEWED`.

---

## 5. Likely Jury Questions & Crisp Answers
- *Q: Is this just an `if/else` wrapper pretending to be an AI agent?*  
  **A:** "It is an offline deterministic orchestrator, not an LLM. What makes it genuinely agentic engineering—versus static scripts—is persistent task state in SQLite, duplicate event suppression, bounded tool retries, resource/capacity precondition checks (`check_weekly_outreach_capacity`, `check_available_staff`), human approval gating, and reactive environment replanning (`DEFERRED-PHARMACIST`) when `admin` toggles pharmacist availability in `/config`."
- *Q: What if the organizer changes `capacity` from `50` to `35` or removes a nurse during the on-site surprise round?*  
  **A:** "Both `Config` UI (`POST /api/v1/config/update`) and `policy.json` drive capacity and staff roles dynamically, and `update_config` automatically triggers `replan_for_environment_change` on pending agent tasks without losing past approved call lists."

---

## 6. On-Site Surprise Challenge Role & Short Revision Notes
- **On-Site Role:** Read the exact constraint changes, fork a Git tag/branch, map backend policy/schema edits (`config`, `prioritization.py`, `agent_orchestrator.py`), coordinate frontend/ML hooks, run `pytest` + `submission_preflight.py`.
- **1-Minute Revision Card:** Two tiers (Frozen CatBoost != Recovery Priority `pts`) | `K=50` non-displacement | `409` on overflow | `H3_ENABLE_WEARABLES=0` fallback | `hardware_test` hard isolation | Zero external API keys needed.
