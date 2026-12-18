# ZENITH'26 HC-03 — Leakage Risk Register, Official Scoring & Validation Strategy

---

## 1. Leakage Risk Register

| ID | Leakage Vector | Risk Description | Implemented Mitigation (Phase 0) |
|---|---|---|---|
| **L1** | Direct target leakage | Including `unplanned_30d`, `readmitted_30d`, or `readmission_type` in features. | `FORBIDDEN_LEAKAGE_COLUMNS` denylist enforced in `ExperimentSpec.__post_init__()` + unit test `test_feature_availability_guard`. |
| **L2** | `readmitted_30d` / `readmission_type` confusion | Training on `readmitted_30d` instead of `unplanned_30d` inflates scores for scheduled chemo/dialysis (`planned` = 393 stays). | Target is strictly `unplanned_30d`; `planned` stays count as `0`. |
| **L3** | Identifier leakage | Using `encounter_id` or `patient_id` as model features. | Explicitly blocked by `FORBIDDEN_LEAKAGE_COLUMNS`. |
| **L4** | Future patient information | Aggregating future stays of a patient in `train.csv` (e.g., counting total stays across 2024–2025). | Prohibited; only discharge-time columns (`prior_admissions_*`, `days_since_last_discharge`) are permitted. |
| **L5** | Duplicate registration leakage | Same person registered under two `patient_id`s split across train and validation (14 entities leaked in naive organizer split!). | Conservative deduplication assigns `entity_patient_id`; all splits group/exclude by `entity_patient_id`. |
| **L6** | Patient overlap train vs val | Standard random K-fold splits multiple stays of one patient across train and val. | Grouped K-fold (`make_grouped_oof_folds`) and strict temporal exclusion by `entity_patient_id`. |
| **L7** | Preprocessing fitted on val | Fitting median/mean/scaler/encoders on full dataset before splitting. | Imputation, scaling, and any target encoding must fit **only** inside training folds (`sklearn.pipeline.Pipeline`). |
| **L8** | Target encoding leakage | Computing out-of-sample category target means using validation labels. | Any Phase 1 target encoding will use nested out-of-fold smoothing strictly inside training folds. |
| **L9** | Calibration fitted on evaluation data | Fitting Platt/isotonic calibrator on the same validation set used to report ECE. | Calibration must be fit on out-of-fold predictions or a dedicated calibration fold, never on the reported holdout. |
| **L10** | Temporal outcome availability leakage | Training on discharges within 30 days of validation start `T` (whose 30-day outcome wouldn't be known at `T`). | `make_strict_temporal_holdout_split` enforces `fit <= val_start - 30 days` (`2024-11-02` for `2024-12-02` val start). |
| **L11** | Repeated tuning on final holdout | Overfitting hyperparameters to a single validation set. | Protected Final Holdout (`2025-03-03` to `2025-06-01`, 2,848 encounters) is locked from tuning. |

---

## 2. Official Scoring Mechanism (`evaluate.py`)

```
primary_score = 0.4 * AUC_PR + 0.4 * Recall@50_weekly_mean + 0.2 * (1 - min(ECE_10bin / 0.10, 1))
```

- **AUC-PR (40%):** Step-wise average precision over all scored encounters (`unplanned_30d == 1`).
- **Recall@50 (40%):** Within each Monday–Sunday `discharge_week_start`, top 50 scores are selected (expected value under uniform random tie-breaking if tied at rank 50); averaged over weeks with `>= 1` unplanned readmission.
- **Calibration (20%):** 10 equal-mass (decile) bins; `ECE = sum_b (n_b / N) * |mean(p_b) - mean(y_b)|`. Capped at `0.10` (`ECE >= 0.10` earns 0 calibration points).
- **Subgroup audit:** `evaluate.py` reports `observed_rate`, `mean_predicted`, `auc_pr`, `auc_roc`, `recall_at_50_pooled`, `share_of_call_list`, and `ece` across `age_band`, `sex`, and `payer_type`.
- **Format & edge cases:** Missing `encounter_id`s are scored as worst-case (`1.0 - y`); duplicate `encounter_id`s, NaNs, or values outside `[0, 1]` exit with code 2 (`SUBMISSION FORMAT ERROR`).

---

## 3. Baseline Reproduction Results

Reproduced independently via [baseline_repro.py](../src/h3_readmission/baseline_repro.py) using unchanged `baseline/baseline.py` and `evaluate.py`:

| Metric | Grouped 5-Fold OOF (n=20,044) | Organizer Test-Like Val (n=5,610) |
|---|---:|---:|
| **Primary Score** | **0.444042** | **0.380277** |
| AUC-PR | 0.288035 | 0.158945 |
| Recall@50 (weekly mean) | 0.400736 | 0.467554 |
| ECE (10 equal-mass bins) | 0.015733 | 0.035161 |
| ROC-AUC (info) | 0.724907 | 0.702272 |
| Unplanned Prevalence | 0.135103 (74 weeks) | 0.074153 (26 weeks) |

**Why OOF and Test-Like Val differ:**
1. Full train OOF includes multiple stays per patient (repeat acute stays inflate prevalence to 13.51%), raising AUC-PR (which is prevalence-dependent).
2. Test-like Val samples 1 stay per patient (`prevalence = 7.42%`) and has smaller weekly cohorts (~215.8 vs ~270.9), so 50 calls/week cover a larger share of each week's discharges, raising Recall@50 (`0.4007` → `0.4676`) while lower prevalence lowers AUC-PR (`0.2880` → `0.1589`) and shifts calibration (`ECE 0.0157` → `0.0352`).

---

## 4. Validation Strategy Summary

Computed in [validation_splits_summary.json](../reports/validation_splits_summary.json):

| Validation Split | Encounters | Unique Entities | Weeks | Weekly Mean Size | Unplanned Rate | Entity Overlap |
|---|---:|---:|---:|---:|---:|---|
| 1. Entity-Grouped 5-Fold OOF | 20,044 | 13,578 | 74 | 270.9 | 13.51% | 0 across folds |
| 2. Organizer Temporal 6m (`fit` / `val`) | 10,529 / 5,610 | 8,120 / 5,472 | 48 / 26 | 219.4 / 215.8 | 10.54% / 7.42% | **14** (due to dup IDs) |
| 3a. Strict Temporal `fit` (`<= 2024-11-02`) | 9,674 | 7,524 | 44 | 219.9 | 11.10% | 0 with Dev/Holdout |
| 3b. Strict `dev_val` (`2024-12-02`..`2025-03-02`) | 2,624 | 2,624 | 13 | 201.8 | 5.60% | 0 with Fit/Holdout |
| 3c. **Protected Holdout** (`2025-03-03`..`2025-06-01`) | 2,848 | 2,848 | 13 | 219.1 | 7.55% | 0 with Fit/Dev |

---

## 5. Phase 1 ML Experimentation Framework

Implemented in [experiment_framework.py](../src/h3_readmission/experiment_framework.py):
- **Supported families:** Logistic Regression (L2, interpretable linear benchmark), HistGradientBoosting, LightGBM, CatBoost, XGBoost, and calibrated ensembles.
- **Pipeline guarantees:** All imputers/scalers inside `Pipeline`; `ExperimentSpec` enforces `FORBIDDEN_LEAKAGE_COLUMNS`; deterministic seeds; post-hoc calibration (`sigmoid` / `isotonic`) evaluated on `dev_val` and verified on `protected_holdout`.
- **Phase 1 evaluation axes:** Primary score (`evaluate.py`), feature ablation, SHAP/permutation explanations for nurse-actionable drivers, and subgroup bias audit (`age_band`, `sex`, `payer_type`).
