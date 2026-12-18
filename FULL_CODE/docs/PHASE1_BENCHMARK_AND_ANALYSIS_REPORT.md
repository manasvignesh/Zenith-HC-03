# ZENITH'26 HC-03 — Phase 1 Benchmark, Calibration, Ablation, Fairness & Explainability Report

All results below are computed from our reproducible Phase 1 pipeline ([modeling.py](../src/h3_readmission/modeling.py), [analysis.py](../src/h3_readmission/analysis.py)) using the unchanged official `evaluate.py`. The **Protected Final Holdout** (`2025-03-03` to `2025-06-01`, 2,848 encounters) remained **100% sealed** throughout Phase 1.

---

## 1. Candidate Model Leaderboard (Identical Development Cohorts)

| Model | Features | Train (s) | Inf (ms) | Size (KB) | Entity OOF Primary | Org Val Primary | **Strict Dev Primary** | Strict AUC-PR | Strict Recall@50 | Strict ECE | Strict ROC-AUC |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `official_baseline_logreg` | 9 | 0.02 | 5.2 | 3.5 | 0.4441 | 0.3798 | 0.3069 | 0.1243 | 0.4378 | 0.0590 | 0.7075 |
| `improved_logreg` | 95 | 0.44 | 18.5 | 19.3 | **0.5345** | 0.4228 | 0.3665 | **0.1774** | 0.5417 | 0.0606 | 0.7451 |
| `hist_gb` | 95 | 2.02 | 40.2 | 1250.7 | 0.5185 | 0.4205 | 0.3595 | 0.1446 | 0.5302 | 0.0552 | 0.7200 |
| `random_forest` | 95 | 0.76 | 83.9 | 9469.3 | 0.5022 | 0.4404 | 0.3738 | 0.1683 | 0.5617 | 0.0591 | 0.7463 |
| **`catboost`** | 95 | 38.33 | 28.8 | 882.2 | 0.5329 | **0.4433** | **0.3839** | 0.1695 | 0.5628 | 0.0545 | **0.7468** |
| **`lightgbm`** | 95 | 1.25 | 52.5 | 1385.2 | 0.5025 | 0.4029 | 0.3824 | 0.1468 | **0.5674** | **0.0516** | 0.7287 |
| `xgboost` | 95 | 1.97 | 43.4 | 1034.7 | 0.5149 | 0.4277 | 0.3575 | 0.1516 | 0.5496 | 0.0615 | 0.7216 |

- **Why plain accuracy is insufficient:** With ~5.6%–13.5% unplanned readmission prevalence, a trivial all-zero classifier achieves 86.5%–94.4% accuracy while catching **0%** of readmissions. The official metric rewards ranking (`AUC-PR`), weekly top-50 operational utility (`Recall@50`), and probability honesty (`ECE`).
- **Rolling Temporal Stability (3 prospective windows before holdout):**
  - `rolling_w1_sep24` (n=2,193): CatBoost **0.4815** vs Baseline 0.4031 (+0.0784)
  - `rolling_w2_nov24` (n=2,043): CatBoost **0.4974** vs Baseline 0.4118 (+0.0856)
  - `rolling_w3_jan25` (n=1,942): CatBoost **0.3756** vs Baseline 0.3462 (+0.0294)

---

## 2. Calibration & Class-Weighting Findings

- **Class weighting (`balanced`) hurts severely:** `lightgbm` drops from `0.3824` → `0.2640` (`ECE = 0.2085`); `improved_logreg` drops from `0.3665` → `0.2872` (`ECE = 0.3540`).
- **Base-rate shift insight:** Fitting Platt (`sigmoid`) or Isotonic calibration on `strict_fit` OOF (`prevalence = 11.10%`) slightly *worsens* or leaves unchanged ECE on `strict_dev_val` (`prevalence = 5.60%`, index-stay sampled). In Phase 2, prior-shift recalibration should be fitted on an **index-stay-sampled** temporal calibration cohort matching test prevalence (~7.4%).

---

## 3. Feature Ablation & Duplicate Harmonization (LightGBM on `strict_dev_val`)

- **Single-group ranking:** `adm_disch_only` (0.3237) > `dx_proc_only` (0.2937) > `baseline_num_only` (0.2900) > `labs_only` (0.2874) > `utilization_only` (0.2712) > `demographics_only` (0.2663).
- **Interactions value:** `full_feature_set` (0.3824) > `full_minus_interactions` (0.3780).
- **Protected-attribute ablation:** Removing `age` (`full_minus_age` = `0.3898`, Recall@50 `0.5794`) slightly improved LightGBM on `strict_dev_val`; removing `sex` lowered Recall@50 (`0.5674` → `0.5165`).
- **Duplicate score harmonization (`org_val`):** Averaging predicted risk across `HIGH`-confidence duplicate pairs improved `org_val_primary` from `0.402946` → `0.403720` (max score adjustment `0.1734`).

---

## 4. Preliminary Fairness Audit (LightGBM on `strict_dev_val`, n=2,624)

| Subgroup | Level | n | Observed Rate | Mean Pred | AUC-PR | ROC-AUC | Recall@50 | ECE | Call List Share | Within-Group Sel Rate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `age_band` | `<40` | 1111 | 0.0243 | 0.0446 | 0.0941 | 0.7563 | 0.4074 | 0.0252 | 0.1200 | 0.0702 |
| `age_band` | `40-59` | 663 | 0.0649 | 0.1233 | 0.1420 | 0.6402 | 0.4884 | 0.0690 | 0.3046 | 0.2986 |
| `age_band` | `60-74` | 524 | 0.0954 | 0.1681 | 0.2240 | 0.6704 | 0.6800 | 0.0826 | 0.3615 | 0.4485 |
| `age_band` | `75+` | 326 | 0.0859 | 0.1732 | 0.1616 | 0.5924 | 0.5000 | 0.1003 | 0.2138 | 0.4264 |
| `sex` | `F` | 1622 | 0.0456 | 0.0821 | 0.1614 | 0.7483 | 0.5000 | 0.0399 | 0.4723 | 0.1893 |
| `sex` | `M` | 1002 | 0.0739 | 0.1423 | 0.1490 | 0.6760 | 0.5811 | 0.0711 | 0.5277 | 0.3423 |
| `payer_type` | `PM-JAY` | 1164 | 0.0558 | 0.1111 | 0.1621 | 0.7278 | 0.5538 | 0.0582 | 0.4723 | 0.2637 |
| `payer_type` | `Self-pay` | 1146 | 0.0628 | 0.1076 | 0.1521 | 0.7113 | 0.5278 | 0.0520 | 0.4600 | 0.2609 |
| `payer_type` | `Private` | 114 | 0.0351 | 0.0845 | 0.1818 | 0.8545 | 0.5000 | 0.0645 | 0.0262 | 0.1491 |
| `payer_type` | `CGHS/ESIS` | 86 | 0.0465 | 0.0788 | 0.1604 | 0.6890 | 0.5000 | 0.0606 | 0.0200 | 0.1512 |
| `payer_type` | `Employer` | 114 | 0.0263 | 0.0591 | 0.1196 | 0.8739 | 0.6667 | 0.0410 | 0.0215 | 0.1228 |

- **Key observations:** Younger patients (`<40`, largely OB/GYN) have lower observed prevalence (`2.43%`) and receive 12.0% of call-list slots (`Recall@50 = 40.7%`), while `60-74` (`9.54%` prevalence) receive 36.2% of slots (`Recall@50 = 68.0%`). All groups are over-predicted (`mean_predicted` ~1.7× `observed_rate`) due to the `11.1%` → `5.6%` prevalence shift—affecting `75+` ECE (`0.1003`).

---

## 5. Preliminary SHAP Explainability

- **Global Top 10 Drivers (`mean |SHAP|`):** `primary_dx_cat3` (0.756), `followup_scheduled_clean` (0.215), `albumin_g_dl` (0.150), `potassium_mmol_l` (0.128), `age` (0.105), `sodium_mmol_l` (0.098), `hb_g_dl` (0.097), `wbc_10e9_l` (0.087), `creatinine_mg_dl` (0.087), `is_lama_dama` (0.083).
- **Patient-Specific Example (`IPD-7ZT99BK8`, pred = `0.7377`, observed = `1`):**
  - *Risk-increasing drivers:* `primary_dx_cat3 = E87` (electrolyte disorder, `+1.125`), `is_lama_dama = 1` (left against medical advice, `+0.680`), `followup_scheduled_clean = N` (no follow-up booked, `+0.242`), `albumin_g_dl = NaN` (`+0.222`).
  - *Protective drivers:* `n_abnormal_labs = 0` (`-0.079`), `comorbidity_count_major = 0` (`-0.066`).
  - *Note:* SHAP values reflect associative log-odds contributions in the tree model, **not** causal medical diagnoses.

---

## 6. Phase 2 Shortlist Recommendation

We shortlist **3 complementary candidates** for Phase 2 hyperparameter tuning, index-stay prior calibration, and ensemble/fairness optimization:
1. **`catboost`** — #1 overall on `strict_dev_val` (`0.3839`) and `org_val` (`0.4433`), strongest ROC-AUC (`0.7468`).
2. **`improved_logreg`** — #1 on `oof_primary` (`0.5345`) and `strict_dev_auc_pr` (`0.1774`), fast, transparent linear weights.
3. **`lightgbm`** — #2 on `strict_dev_val` (`0.3824`), best `strict_dev_recall50` (`0.5674`) and lowest uncalibrated `ECE` (`0.0516`).
