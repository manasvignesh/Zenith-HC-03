# ZENITH'26 HC-03 — Phase 0 Corrections & Phase 1 Feature Registry

---

## 1. Phase 0 Audit & Corrections Implemented in Phase 1

1. **ICD-10 Abbreviation Specificity (181 rows corrected):**
   - *Issue:* Phase 0 checked `ABBREVIATION_TO_ICD10` before `desc_to_code`. In 181 rows across `train.csv` and `test.csv`, `primary_dx_desc` matched a more specific official WHO code in `icd10_reference.csv` (e.g., `COPD` with `"Chronic obstructive pulmonary disease with acute exacerbation, unspecified"` → `J44.1` rather than generic `J44.9`; `CKD` with `"Chronic kidney disease, stage 3"` → `N18.3` rather than `N18`).
   - *Fix:* [icd10.py](../src/h3_readmission/icd10.py) now resolves exact WHO descriptions **before** generic abbreviation fallbacks. Verified by `test_phase0_regression_icd10_desc_specificity`.

2. **Original Lab Preservation & Ambiguous Creatinine Handling:**
   - *Issue:* Phase 0 overwrote cleaned lab columns in-place without preserving raw measurements, and converted `creatinine_mg_dl > 25` assuming µmol/L (one value `27.0` sits in the ambiguous `(20, 35]` zone between slipped-decimal mg/dL `2.7` and low µmol/L `27`).
   - *Fix:* [preprocessing.py](../src/h3_readmission/preprocessing.py) preserves `*_raw` for all 7 labs, raises the unambiguous µmol/L threshold to `> 35.0`, flags `(20, 35]` with `creatinine_ambiguous_flag = 1`, and sets ambiguous values to `NaN` for safe imputation. Verified by `test_phase0_regression_raw_labs_and_ambiguous_creatinine`.

3. **Conservative Duplicate Merging (Eliminated Transitive False Merges):**
   - *Issue:* Phase 0 Union-Find merged both `HIGH` and `MEDIUM` confidence duplicates into `entity_patient_id`, causing 1 three-way merge among 0-lab obstetric deliveries.
   - *Fix:* [deduplication.py](../src/h3_readmission/deduplication.py) now merges **only `HIGH` confidence** pairs into `entity_patient_id`; `MEDIUM` pairs are retained in `candidates` for audit only. Verified by `test_phase0_regression_medium_duplicates_not_merged`.

4. **Removal of Synthetic Artifact Feature (`age_is_multiple_of_5`):**
   - *Fix:* Removed `age_is_multiple_of_5` from [preprocessing.py](../src/h3_readmission/preprocessing.py) and excluded it from [features.py](../src/h3_readmission/features.py).

5. **Rolling Temporal Validation Windows:**
   - *Fix:* Added `make_rolling_temporal_splits()` in [validation.py](../src/h3_readmission/validation.py) covering 3 prospective 8-week windows (`rolling_w1_sep24`, `rolling_w2_nov24`, `rolling_w3_jan25`) strictly before `2025-03-03`, keeping `protected_holdout` completely sealed.

---

## 2. Phase 1 Feature Registry (95 Engineered Features, All Available at Discharge)

| Group | Count | Features | Source & Transformation | Clinical Interpretation |
|---|---:|---|---|---|
| **Utilization** (`util`) | 12 | `prior_admissions_6m`, `prior_admissions_12m`, `prior_ed_visits_12m`, `prior_admissions_6m_to_12m_ratio`, `prior_admissions_prev_6m_to_12m`, `total_prior_visits_12m`, `has_prior_admission`, `days_since_last_discharge_capped_365`, `days_since_last_discharge_log1p`, `recent_readmission_30d_flag`, `recent_readmission_90d_flag`, `days_since_last_discharge_bucket` | Hospital history; capped at 365d and bucketed (`NONE`, `<=30d`, `31-90d`, `91-180d`, `181-365d`, `>365d`) to handle longitudinal `PSI=0.1852` shift | Captures acute-on-chronic utilisation trajectory and recent bounce-backs |
| **Diagnosis & Procedures** (`dx_proc`) | 22 | `primary_dx_cat3`, `primary_dx_chapter`, `n_secondary_dx`, `is_planned_chemo_or_dialysis_dx`, 10 comorbidity flags (`comorb_heart_failure`, `comorb_ckd`, `comorb_copd_asthma`, `comorb_diabetes`, `comorb_liver_cirrhosis`, `comorb_sepsis`, `comorb_stroke`, `comorb_malignancy`, `comorb_anaemia`, `comorb_electrolyte_disorder`), `comorbidity_count_major`, `n_procedures`, `has_procedures`, 5 procedure flags (`proc_dialysis`, `proc_transfusion`, `proc_icu_or_ventilation`, `proc_surgery`, `proc_oxygen`) | Normalized WHO ICD-10 primary + secondary codes and semicolon-delimited procedure text | Separates planned chemo/dialysis (`Z51`/`Z49`/`Z99`) from high-risk chronic/acute conditions and ICU/dialysis interventions |
| **Admission & Discharge** (`adm_disch`) | 13 | `admission_type`, `department`, `discharge_disposition`, `followup_scheduled_clean`, `is_emergency`, `is_lama_dama`, `is_no_followup`, `length_of_stay_days`, `los_log1p`, `long_stay_flag`, `n_discharge_medications`, `polypharmacy_8plus`, `high_polypharmacy_10plus` | Index stay metadata & discharge prescription count | Captures LAMA/DAMA risk (34.6% unplanned), unscheduled follow-up, and polypharmacy burden |
| **Labs & Missingness** (`labs`) | 39 | 7 cleaned labs + `creatinine_log1p`, `wbc_log1p`, 11 `*_is_missing` flags, 7 unit-error/ambiguity flags, `n_labs_ordered`, `n_abnormal_labs`, 10 clinical threshold flags (`anaemia_hb_lt_10`, `severe_anaemia_hb_lt_8`, `renal_cr_gt_1_5`, `severe_renal_cr_gt_3_0`, `hyponatraemia_na_lt_135`, `hyperkalaemia_k_gt_5_0`, `hypokalaemia_k_lt_3_5`, `hypoalbuminaemia_alb_lt_3_0`, `leukocytosis_wbc_gt_11`, `poor_glycaemic_hba1c_ge_8`) | Deterministic unit-cleaned labs + informative missingness indicators | Captures organ dysfunction, infection, malnutrition, and clinician lab-ordering signal |
| **Demographics** (`demo`) | 3 | `age`, `sex`, `payer_type` | Admission registration | Audited separately for fairness & allocation equity |
| **Interactions** (`interactions`) | 6 | `polypharmacy_x_no_followup`, `meds_x_prior_admit`, `lama_x_prior_admit`, `chronic_x_recurrent`, `hf_or_ckd_x_electrolyte`, `elderly_x_polypharmacy` | Cross-terms of discharge complexity, follow-up gaps, and chronic vulnerability | Directly actionable care-coordination triggers (e.g., polypharmacy without follow-up → pharmacist call) |
