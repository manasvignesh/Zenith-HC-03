> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# Phase 6 Independent QA Report — ZENITH'26 HC-03

## 1. Executive Summary & Recommendation
- **Status:** **GO (Conditional on `git init` before zipping submission)**
- **Frozen Model & Submission Integrity:** `h3_prod_v1.0.0` (`0684f7f5...`) and `submission/H3_predictions.csv` (`e13f8606...`) are unchanged and reproduced identically (`max_abs_diff = 0.0`). Official `evaluate.py` (`85aa5ffb...`) is untouched.

## 2. Defects Found & Resolved
1. **D1 (P1 — Input Validation, FIXED):** `preprocess_dataframe` (`preprocessing.py`), `validate_and_prepare` (`engine.py`), and `SingleEncounterInput` (`schemas.py`) now cleanly reject malformed `admit_date`/`discharge_date`, negative utilization/medication counts, and `length_of_stay_days < 1` with `ValueError` / HTTP 400 / HTTP 422.
2. **D2 (P1 — Git Initialization, OPEN ACTION):** Workspace root is not yet a Git repository (`git status` failed). Initialize Git and verify `.gitignore` exclusions before creating the final submission zip.
3. **D3 (P2 — Fairness Allocation Recall Proof, VERIFIED):** Verified `impact_and_fairness.py` recalculates `floor5_u40_recall50` from `sel_floor`; added manually verifiable regression test in `test_phase6.py`.

## 3. Verification Summary
- **Backend & ML Tests:** `test_phase0.py` through `test_phase6.py` (all verified).
- **Playwright E2E + `axe-core`:** 12/12 screens passed, 0 console/page/network errors, 0 WCAG 2A/2AA violations, live Model Lab playground verified (`23.4%` -> `13.1%`), 0 horizontal overflow on `1920x1080`, `1440x900`, `1366x768`, `768x1024` (minor `71px` mobile table overflow at `390x844`).
- **Disaster Recovery & Surprise Scenarios:** Missing model, corrupted checksum, missing dataset, `H3_PORT`, capacity changes (`0/35/75/500`), pharmacist-unavailable deferral (`27/27`), unseen dept/dx + all-missing labs (`0.016609`), and clean-room isolation (`0.0` diff) all passed.
