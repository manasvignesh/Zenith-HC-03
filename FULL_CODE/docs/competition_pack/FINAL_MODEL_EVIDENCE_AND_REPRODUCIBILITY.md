# HC-03 — Final Model Evidence & Clean-Room Reproducibility Guide

## 1. Problem Framing & Why Supervised Binary Classification

- **Target Variable (`unplanned_30d`):** Binary indicator (`1` if `readmission_type == 'unplanned'`, `0` otherwise). Planned readmissions (e.g., scheduled chemotherapy cycles or staged procedures) are excluded from the positive target (`0`) per `evaluate.py`, because outreach calls cannot prevent scheduled clinical care.
- **No External AI Required:** Predictions, calibrations, and TreeSHAP explanations run deterministically offline (`python`, `catboost`, `scikit-learn`, `shap`) in ~`2.2s` for all `5,486` test rows.

---

## 2. Dataset & Leakage Controls

- **Training Set (`data/train.csv`):** `20,044` labeled discharge encounters (`2024-01-01` to `2025-06-01`, `74` weeks, overall unplanned rate `13.51%`; first-stay rate `~11.8%–12%`, matching the organizer README `~12%` reference).
- **Official Test Set (`data/test.csv`):** `5,486` unlabeled discharge encounters (`2025-06-02` to `2025-11-30`, `26` Monday–Sunday weeks).
- **Messiness Handled (`preprocessing.py`, `icd10.py`, `deduplication.py`):**
  - `184` WHO ICD-10 codes normalized (`100%` test coverage, mapping local descriptions cleanly).
  - Unit-error lab detection & conservative bounds (flagging e.g. unit errors + ambiguous creatinine `20–35` -> treated as missing rather than corrupting creatinine distributions).
  - Informative missingness flags preserved for all 7 labs, `days_since_last_discharge`, `followup_scheduled`, `procedures`, `secondary_dx_codes`.
  - Conservative HIGH-confidence duplicate detection (`282` test encounters harmonized by mean predicted risk across duplicate stay records without merging uncertain matches).
- **Temporal & Entity-Separated Validation (`splits.py`, `phase2_calibration.py`):** Grouped by `entity_patient_id` so the same person never leaks across train and validation folds, evaluated across unbiased `first_stay` temporal windows (matching test prevalence) alongside legacy `random_stay` closed-window checks.

---

## 3. Benchmarked Model Families (`phase1_leaderboard.json`, `phase2_calibration.json`, `phase2_final_evaluation_and_production.json`)

Seven model families were trained across the `95` strictly discharge-time engineered features (`seed=42`):
- Official Logistic Regression (`9` features baseline)
- Improved L2 Logistic Regression (`95` features)
- Histogram Gradient Boosting (`hist_gb`)
- Random Forest (`rf`)
- **CatBoost** (`cb_d4_l2_10` — selected)
- LightGBM (`lgb`)
- XGBoost (`xgb`)

**Why `CatBoostClassifier` (`depth=4`, `iterations=700`, `learning_rate=0.03`, `l2_leaf_reg=10`) with 5-Fold Patient-Disjoint `first_stay` OOF Platt Calibration (`h3_prod_v1.1.0`)?**
- Natively handles high-cardinality clinical categoricals (`primary_dx_cat3`, `department`, `payer_type`, `discharge_disposition`) and ordered missingness splits without sparse OHE explosion.
- **Calibration Upgrade (`v1.0.0 -> v1.1.0`):** An independent audit showed `v1.0.0`'s index-prior intercept shift (`mean_pred = 0.0616` on OOS / `0.063244` on test) was biased downward by closed-window random-stay terminal sampling (`stay_num == total_stays` artificially lowers observed rates). Switching to 5-fold patient-disjoint `first_stay` OOF Platt calibration uses zero hardcoded test priors and improves `ECE` from **`0.056549` -> `0.011163`** (`-80.3%`) on the `26`-week test-scale first-stay OOS cohort (`n=5,474`, `obs_prev=11.82%`).

---

## 4. Official Scoring Metric & Calibration Evidence

Verified directly from `H3_30Day_Readmission_Risk/H3_30Day_Readmission_Risk/evaluate.py`:

$$\text{Primary Score} = 0.4 \times \text{AUC-PR} + 0.4 \times \text{Recall@50} + 0.2 \times \left(1 - \min\!\left(\frac{\text{ECE}}{0.10},\, 1\right)\right)$$

*(where `Recall@50` measures the share of each week's unplanned readmissions captured by the top 50 ranked encounters/week, averaged across weeks, and `ECE` uses `10` equal-mass decile bins capped at `0.10`.)*

| Metric (`26w first_stay` OOS, `n=5,474`, prev=`11.82%`) | Official Baseline (`LogReg`, 9 feat) | Prior `h3_prod_v1.0.0` (Index-Prior Shift) | Selected **`h3_prod_v1.1.0`** (`first_stay` OOF Platt) | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **Primary Composite Score** | `0.445503` | `0.424559` | **`0.515330`** | `+0.0698` vs baseline, `+0.0908` vs `v1.0.0` (NOT "accuracy") |
| **AUC-PR** | `0.232425` | `0.311329` | **`0.311327`** | Ranking quality under `11.82%` unbiased prevalence |
| **Recall@50** | `0.467143` | `0.532815` | **`0.532815`** | Operational capture under hospital `50/week` cap |
| **10-Bin ECE** | `0.017162` | `0.056549` | **`0.011163`** | `cal_intercept=-0.0145`, `cal_slope=0.9664` |
| **ROC-AUC (informational)** | `0.704469` | `0.762869` | **`0.762869`** | Separability |
| **Brier Score** | `0.098805` | `0.097927` | **`0.093253`** | Proper scoring check |

- **Disclosure:** Hidden test metrics are genuinely unknown; `26w first_stay` OOS (`2024-12-02` to `2025-06-01`, `n=5,474`) avoids closed-window repeat-stay bias while remaining temporally prior to `test.csv`. Sensitivity analysis across lower/higher true test prevalences is documented in `reports/phase2_calibration.json`. Never generalize performance beyond Chandrapuri synthetic test data.

---

## 5. TreeSHAP Explanations & Interactive Model Laboratory

- `engine.explain_patient()` runs `shap.TreeExplainer` on raw CatBoost log-odds (`shap_log_odds_raw_model`) paired with human-readable facts across all 95 features, concept deduplication, `observed_clinical_facts`, `model_risk_drivers_non_causal`, and `causal_disclaimer` (*statistical associations only, never causal proof or diagnosis*).
- Judges can alter synthetic patient vitals, labs, medications, and follow-up flags inside **Model Intelligence** to observe live `CatBoostClassifier` inference (`max_abs_diff = 0.0` batch vs single).

---

## 6. Clean-Room Reproducibility Commands & Checksums

```powershell
# In a disposable clone, reconstruct the model and write models/production/reconstructed_predictions.csv
$env:PYTHONPATH = "FULL_CODE\src"
.\.venv\Scripts\python.exe -m h3_readmission.phase2_finalize

# Run the exact-match release check with the original frozen bundle and built frontend
.\.venv\Scripts\python.exe FULL_CODE\scripts\submission_preflight.py
```

Follow the [setup instructions](../../../README.md#run-locally) first. Reconstruction can produce slightly different scores on another machine. Leave the committed prediction file unchanged. The [release preflight](../../reports/phase6_submission_preflight.json) records the comparison with the original model. Model binaries are excluded from the ZIP.

- **Production Model (`models/production/production_model.joblib`, `h3_prod_v1.1.0`):** `305e9ceae6c50e142613f7fcacff69c810954e1bbde8e3a4f1cf920257adc986`
- **Submission File (`submission/H3_predictions.csv`, 5,486 rows, `mean=0.12431`):** Verified via `phase3_verify_gate.py` (`max_abs_diff_vs_frozen_engine = 0.0`)
- **Official Evaluator (`H3_30Day_Readmission_Risk/.../evaluate.py`):** `85aa5ffbd6c48e58c98b146f2dd62085fc8eca5f35473b1ae707a49c84ffbe63`
