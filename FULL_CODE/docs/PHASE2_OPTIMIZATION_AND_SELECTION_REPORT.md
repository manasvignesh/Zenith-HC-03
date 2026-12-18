> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# ZENITH'26 HC-03 — Phase 2 Optimization, Calibration, Fairness & Final Selection Report

All findings below are computed from reproducible Phase 2 modules (`phase2_audit.py`, `phase2_calibration.py`, `phase2_optimization.py`, `phase2_fairness_and_stress.py`, `phase2_finalize.py`) and persisted under `FULL_CODE/reports/`.

---

## 1. Validation Integrity & Exposure Audit ([phase2_exposure_and_shift_audit.json](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/phase2_exposure_and_shift_audit.json))

- **Strict Temporal Protocol Verified:** `strict_fit` (`n=9,674`, `2024-01-01`..`2024-11-02`) and `strict_dev_val` (`n=2,624`, `2024-12-02`..`2025-03-02`) have **0 encounter overlap** and **0 entity overlap** with `protected_holdout` (`n=2,850`, `2025-03-03`..`2025-06-01`), with an exact **30-day outcome maturity buffer** between `strict_fit` and `strict_dev_val`.
- **Honest Phase 1 Exposure Disclosure:** Our audit confirmed that `protected_holdout` encounters **did** participate in Phase 1's aggregate `phase1_full_oof` (2,850/2,850 encounters) and `phase1_org_val` (2,491/2,850 encounters) comparison tables, and 207–656 holdout entities appeared in `rolling_w1/w2/w3`. Therefore, `protected_holdout` is **not** falsely claimed as 100% untouched; it is treated as a **semi-independent locked prospective evaluation cohort** (never used for training, preprocessing, feature selection, hyperparameter tuning, or calibration in Phase 2), while the **organizers' hidden test set** is the only 100% independent evaluation.

---

## 2. Population & Prevalence Shift Explanation

- **Why prevalence drops from 13.51% (`full_train`) / 11.10% (`strict_fit`) to 5.64% (`strict_dev_val`) / 7.58% (`protected_holdout`):**
  - Within `strict_fit`, single-stay patients (`n=5,979`) have **0.59%** unplanned readmission vs **28.12%** for multi-stay patients (`n=3,695` stays across 1,551 patients)—because patients readmitted within 30 days inside the fixed window automatically become multi-stay patients.
  - Sampling 1 random index stay per `entity_patient_id` in `strict_fit` (`strict_fit_index_random`, `n=7,530`) yields **5.71%** unplanned prevalence—matching `strict_dev_val` (**5.64%**) almost identically!
  - `strict_dev_val` (5.64%) is slightly lower than `protected_holdout` (7.58%) because `strict_dev_val` excludes entities that also appear in `protected_holdout`.
  - **Covariate shift:** `days_since_last_discharge` shows `PSI = 0.2055` (fit vs dev) and `0.2685` (fit vs test) because longitudinal hospital lookback grows over time; all other numeric features have `PSI <= 0.0323`.

---

## 3. Advanced Calibration Comparisons ([phase2_calibration.json](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/phase2_calibration.json))

Calibrators were fitted **strictly on `strict_fit` OOF** (never on `strict_dev_val` or `holdout` labels) and evaluated on `strict_dev_val` (`obs_rate = 0.0564`):

| Model | Calibration Method | Primary Score | AUC-PR | Recall@50 | ECE | Brier | Log Loss | `75+` ECE |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `catboost` | `uncalibrated` | 0.383893 | 0.169477 | 0.562768 | 0.054502 | 0.056634 | 0.215631 | 0.0956 |
| `catboost` | `multistay_oof_sigmoid` | 0.372258 | 0.169477 | 0.562768 | 0.060320 | 0.057251 | 0.218908 | 0.1008 |
| `catboost` | `index_oof_sigmoid` | 0.458072 | 0.169477 | 0.562768 | 0.017413 | 0.051056 | 0.196923 | 0.0414 |
| `catboost` | **`intercept_index_prior`** | **0.465827** | 0.169477 | 0.562768 | **0.013535** | **0.050735** | **0.195860** | **0.0360** |
| `improved_logreg` | `index_oof_sigmoid` | 0.455283 | 0.177446 | 0.541715 | 0.016191 | 0.050733 | 0.196291 | 0.0535 |
| `lightgbm` | `index_oof_beta` | 0.450886 | 0.146813 | 0.567385 | 0.017397 | 0.051506 | 0.200598 | 0.0453 |
| `random_forest` | `intercept_index_prior` | 0.476819 | 0.168257 | 0.561678 | 0.007578 | 0.050628 | 0.195710 | 0.0381 |

- **Key takeaway:** Index-stay prior-odds adjustment (`intercept_index_prior`, shifting from `fit` prevalence `0.1110` to `fit_index_random` prevalence `0.0571`) cuts ECE by **75%** (`0.0545` → `0.0135`) and `75+` ECE from `0.0956` → `0.0360` while preserving 100% of ranking (`AUC-PR` and `Recall@50`).

---

## 4. Hyperparameter Optimization & Ensemble Research ([phase2_optimization.json](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/phase2_optimization.json))

Evaluated across `strict_dev_val` + 3 rolling temporal windows:
- **Best CatBoost (`cb_d4_l2_10`: `depth=4, l2_leaf_reg=10.0, lr=0.03, iterations=700`):**
  - Uncalibrated: `dev_primary = 0.391356`, `rolling_mean_primary = 0.459961`, `dev_roc_auc = 0.755250`.
  - With `intercept_index_prior`: **`dev_primary = 0.481044`**, `dev_auc_pr = 0.173415`, `dev_recall50 = 0.583126`, `dev_ece = 0.010787`, `dev_brier = 0.050371`.
- **Feature refinement (`no_age` check):** Removing `age` slightly raised `rolling_mean` for CatBoost (`0.4662` vs `0.4600`) but lowered `dev_auc_pr` (`0.1684` vs `0.1734`) and `lgb` rolling stability (`0.4289` vs `0.4293`). We retain `age` for clinical interpretability and subgroup monitoring.
- **Ensemble Comparison (all post-`intercept_index_prior` calibrated):**
  - **Single `cb_d4_l2_10_cal`:** **`0.481044`** (`Recall@50 = 0.5831`, `ECE = 0.0108`, `ROC-AUC = 0.7553`)
  - `blend_60cb_40lr_cal`: `0.477623` (`AUC-PR = 0.1774`, `Recall@50 = 0.5747`, `ECE = 0.0116`)
  - `blend_40cb_30lgb_30lr_cal`: `0.476932` (`AUC-PR = 0.1772`, `Recall@50 = 0.5820`, `ECE = 0.0134`)
  - **Decision:** Select **single `cb_d4_l2_10_cal`** (beats every ensemble on primary score, Recall@50, ECE, and ROC-AUC, with simpler deployment and exact TreeSHAP). Fallback: `blend_60cb_40lr_cal`.

---

## 5. Robustness, Stress Testing & Fairness ([phase2_fairness_and_stress.json](file:///C:/Users/Manas/OneDrive/Documents/Hc-03%20MVP/FULL_CODE/reports/phase2_fairness_and_stress.json))

- **Stress Tests (`strict_dev_val`):** Under `+20%` missing labs (`0.4616`), `100%` missing follow-up (`0.4586`), unseen categories (`0.4595`), and extreme lab unit errors (`0.4574`), predictions remained 100% finite in `[0, 1]` with `ECE <= 0.0159` and `Recall@50 >= 55.3%`.
- **Fairness Audit:** `intercept_index_prior` reduced `75+` ECE on `strict_dev_val` from `0.0956` (uncal) → **`0.0360`** (95% CI `[0.018, 0.068]`). On `protected_holdout`, `75+` achieves `Recall@50 = 75.3%` and `ECE = 0.0575`, while `<40` (largely low-risk OB/GYN, `obs = 3.27%`) receives `7.38%` of call-list slots (`Recall@50 = 20.0%`).

---

## 6. Locked Final Evaluation (`protected_holdout`, `n=2,850`, `prevalence=0.0758`)

| Model | Primary Score | AUC-PR | Recall@50 | ECE | ROC-AUC | Brier |
|---|---:|---:|---:|---:|---:|---:|
| `official_baseline_logreg` | 0.404629 | 0.190385 | 0.529289 | 0.041620 | 0.723291 | 0.068887 |
| `frozen_cb_d4_l2_10_uncal` | 0.446574 | 0.228145 | 0.575924 | 0.037527 | 0.778105 | 0.067054 |
| **`frozen_cb_d4_l2_10_cal`** | **0.492326** | **0.228145** | **0.575924** | **0.014651** | **0.778105** | **0.064579** |

- **Gain over official baseline:** **+0.0877** Primary Score, **+0.0378** AUC-PR, **+0.0466** Recall@50, **-0.0270** ECE, **+0.0548** ROC-AUC.
