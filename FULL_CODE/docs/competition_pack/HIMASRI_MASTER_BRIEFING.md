> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](../FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# Teammate Master Briefing — Himasri (ML Engineer, CSE)

> **How to use this document:** Upload this file into an AI study chat and say: *"Walk me through every ML concept, metric, calibration step, leakage check, and jury question interactively from fundamentals up."*  
> **Ownership:** Dataset Audit, Feature Engineering (`95` features), Model Benchmarking (`7` families), CatBoost, Calibration, Evaluation Metrics, TreeSHAP, Reproducibility & Verification.

---

## 1. Your Exact Responsibility in Plain English
While the app and mobile layers turn scores into action, **your pipeline generates the actual `submission/H3_predictions.csv` judged on the hidden test set (20% of the score)** and powers the Model Laboratory + patient explanations. Never claim you built the Android Bluetooth stack; own the ML pipeline end-to-end with complete confidence.

---

## 2. ML Foundations & Why Each Design Choice Was Made
1. **Why Binary Classification on `unplanned_30d` (Not `readmitted_30d`)?**  
   `readmitted_30d` includes *planned* returns (scheduled chemo/staged surgery). Outreach calls cannot prevent planned admissions, and `evaluate.py` explicitly sets planned readmissions to `0`! So training directly on `unplanned_30d` aligns with what the hospital actually tries to prevent.
2. **Data Messiness Cleaned (`clean.py` / `preprocessing.py` / `icd10.py` / `deduplication.py`):**
   - **ICD-10 (`184` codes):** Normalizes inconsistent casing/dots/descriptions to 100% test coverage.
   - **Lab unit errors & missingness:** ~15% labs missing. Crucially, missingness itself is informative (a doctor ordering or omitting HbA1c/Albumin signals clinical suspicion), so we keep explicit `*_is_missing` binary indicators + flag extreme unit-errors (e.g., ambiguous creatinine `20–35` -> treated as missing).
   - **Duplicate Stays:** Some patients have two encounter rows for the same stay. `HIGH`-confidence duplicates (`282` rows in test) are harmonized by averaging predicted probabilities (`harmonization_delta`) so the same patient isn't scored inconsistently or waste two outreach slots.
3. **Zero Data Leakage (`splits.py`):** Validation groups by `entity_patient_id` AND uses strict temporal boundaries (`2024-01-01` to `2025-06-01` train -> `2025-06-02` to `2025-11-30` test) so future admissions or same-patient encounters never leak into validation.
4. **Why CatBoost Won Over 6 Other Families (`phase1_leaderboard.json` & `phase2_optimization.json`):**  
   We benchmarked Official LogReg (`9` feat), Improved LogReg (`95` feat), HistGB, Random Forest, LightGBM, XGBoost, and **CatBoost (`depth=4`, `iterations=700`, `lr=0.03`, `l2_leaf_reg=10`)**. CatBoost handles native categorical columns (`primary_dx_cat3`, `department`, `payer_type`, `discharge_disposition`) and ordered missing values cleanly, winning strict calibrated dev score (**`0.481044`**) and locked holdout (**`0.492326`**).
5. **Understanding the Official Formula (`evaluate.py`):**
   $$\text{Primary Score} = 0.4 \times \text{AUC-PR} + 0.4 \times \text{Recall@50} + 0.2 \times \left(1 - \min\!\left(\frac{\text{ECE}}{0.10},\, 1\right)\right)$$
   - **Why AUC-PR instead of Accuracy?** Readmissions are imbalanced (~`6.3%` in test index prior). Predicting `"0"` for everyone gets ~93.7% accuracy and `0.0` clinical value! AUC-PR measures precision vs recall on rare positives.
   - **What is Recall@50?** Out of all unplanned readmissions occurring each week, what fraction sit in our top `50` highest-risk ranked encounters (averaged over `26` weeks)?
   - **What is ECE (Expected Calibration Error)?** Splits predictions into `10` equal-count decile bins and checks if predicted `"20%"` matches actual `20%` observed unplanned readmissions.
6. **Why Index-Prior Intercept Calibration Cut ECE by ~64.8% (`0.041620 -> 0.014651`)?**  
   In `train.csv` (`2024–2025`), patients with repeat stays over 18 months raise the encounter-level base rate to `13.51%`. In the `26`-week test period, the target index prior is lower (`~6.31%`). Because tree leaves predict training-prior odds, shifting the **log-odds intercept** aligns calibrated probabilities without altering ranking order (`AUC-PR` & `Recall@50` stay unchanged, while ECE drops from `0.0375` -> `0.0147`!).
7. **TreeSHAP Explanations (`engine.py`):**  
   TreeSHAP computes exact additive contributions on raw CatBoost log-odds (`shap_log_odds_raw_model`). **Crucial rule:** SHAP explains statistical model behavior, NEVER medical causality!

---

## 3. Exact Files & Verified Numbers You Own
- Code: `FULL_CODE/src/h3_readmission/` (`preprocessing.py`, `icd10.py`, `deduplication.py`, `features.py`, `splits.py`, `modeling.py`, `phase2_finalize.py`, `engine.py`, `patient_intelligence.py`, `impact_and_fairness.py`)
- Scripts: `FULL_CODE/scripts/submission_preflight.py`, `FULL_CODE/scripts/verify_model.py`
- Locked Holdout (`n=2,850`, **semi-independent**—always disclose this!):
  - Baseline LogReg: Primary `0.404629`, AUC-PR `0.190385`, Recall@50 `0.529289`, ECE `0.041620`, ROC-AUC `0.723291`, Brier `0.068887`
  - Calibrated CatBoost (`h3_prod_v1.0.0`): Primary **`0.492326`**, AUC-PR **`0.228145`**, Recall@50 **`0.575924`**, ECE **`0.014651`**, ROC-AUC **`0.778105`**, Brier **`0.064579`** (~`21.67%` relative primary gain, ~`64.8%` ECE cut). Hidden test score is unknown!
- Clean-room reproducibility: `python -m h3_readmission.phase2_finalize` reproduces all `5,486` test predictions (`max_abs_diff = 0.0`, SHA-256 `e13f8606...`).

---

## 4. Tough Jury Questions & Follow-ups for Himasri
- *Q: If your model is already good, why not feed wearable heart rate directly into CatBoost?* -> Training set (`train.csv`) has ZERO wearable columns. Feeding uncalibrated external features breaks feature parity and violates synthetic dataset assumptions; instead wearables feed a separate longitudinal priority indicator while CatBoost stays frozen.
- *Q: Did your fairness `<40` allocation floor fix under-40 under-detection?* -> Honest answer: No. Increasing `<40` list share from `7.08% -> 10.62%` left `<40` Recall@50 unchanged at `26.83%`. Quote parity does not equal clinical recall when base risk (`~3.3%`) is low.
- *Surprise Challenge Readiness:* If judges supply modified lab ranges, new features, or altered `evaluate.py` metric weights `K`, inspect `features.py`, `phase2_finalize.py`, and re-run `pytest` + `submission_preflight.py` before generating new `H3_predictions.csv`.
