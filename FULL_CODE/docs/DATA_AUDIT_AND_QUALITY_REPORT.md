# ZENITH'26 HC-03 — Data Audit, Quality & Train-Test Distribution Report

All findings below are computed programmatically from `data/train.csv`, `data/train_labels.csv`, `data/test.csv`, and `data/icd10_reference.csv` via [data_audit.py](../src/h3_readmission/data_audit.py) and stored in [data_audit_summary.json](../reports/data_audit_summary.json).

---

## 1. Dataset Dimensions, Schema & Alignment

| Artifact | Rows | Columns | Unique `encounter_id` | Unique `patient_id` | Date Range (`discharge_date`) |
|---|---:|---:|---:|---:|---|
| `train.csv` | 20,044 | 32 | 20,044 | 13,975 | `2024-01-01` to `2025-06-01` |
| `train_labels.csv` | 20,044 | 8 | 20,044 | — | `2024-01-01` to `2025-06-01` (74 weeks) |
| `test.csv` | 5,486 | 29 | 5,486 | 5,486 | `2025-06-02` to `2025-11-30` (26 weeks) |
| `icd10_reference.csv` | 184 | 4 | — | — | WHO ICD-10 (2019) |

- **Schema alignment:** `train.csv` minus the 3 label columns (`readmitted_30d`, `readmission_type`, `unplanned_30d`) matches `test.csv` (29 columns) identically.
- **Label alignment:** 100% exact match between `train.csv` and `train_labels.csv` across all 20,044 encounters.
- **Train-test ID overlap:** 0 overlapping `encounter_id`s and 0 overlapping raw `patient_id`s.
- **Patient multiplicity:** In `train.csv`, 3,662 patients (26.2%) have multiple stays (max 13 stays). In `test.csv`, every `patient_id` appears **exactly once** (5,486 rows = 5,486 `patient_id`s).

## 2. Target & Readmission Type Distribution (Train)

| `readmission_type` | Count | Share (%) | `readmitted_30d` | `unplanned_30d` (Scoring Target) |
|---|---:|---:|---:|---:|
| `none` | 16,943 | 84.53% | 0 | 0 |
| `unplanned` | 2,708 | 13.51% | 1 | 1 |
| `planned` | 393 | 1.96% | 1 | 0 |

- **Key implication:** Planned readmissions (e.g., scheduled chemotherapy cycles `Z51.1` or staged procedures) represent 12.7% of all 30-day readmissions (393 / 3,101) but count as **negatives (`0`)** for `unplanned_30d`. Training directly on `unplanned_30d` prevents the model from wasting the 50/week call capacity on scheduled returns.

## 3. Missingness & Informative Missingness

| Column | Train Missing (%) | Test Missing (%) | Unplanned Rate (Present) | Unplanned Rate (Missing) | Diff (Miss − Pres) |
|---|---:|---:|---:|---:|---:|
| `hba1c_pct` | 64.14% | 64.51% | 14.40% | 13.01% | -1.39% |
| `days_since_last_discharge` | 47.09% | 41.56% | 18.03% | 8.43% | **-9.60%** |
| `followup_scheduled` | 30.80% | 30.24% | 13.24% | 14.12% | +0.89% |
| `procedures` | 29.74% | 31.59% | 14.66% | 10.79% | -3.88% |
| `secondary_dx_codes` | 21.98% | 23.04% | 14.32% | 10.65% | -3.67% |
| `albumin_g_dl` | 20.72% | 21.51% | 14.69% | 8.98% | **-5.72%** |
| `potassium_mmol_l` | 7.03% | 7.27% | 13.34% | 15.76% | +2.42% |
| `sodium_mmol_l` | 6.79% | 7.11% | 13.42% | 14.71% | +1.28% |
| `creatinine_mg_dl` | 5.09% | 5.60% | 13.56% | 12.54% | -1.03% |
| `hb_g_dl` | 3.13% | 3.59% | 13.48% | 14.49% | +1.01% |
| `wbc_10e9_l` | 2.98% | 3.19% | 13.47% | 14.74% | +1.27% |
| `primary_dx_desc` | 2.93% | 3.04% | 13.56% | 11.90% | -1.65% |

- **Informative missingness:** Missing `albumin_g_dl` (8.98% vs 14.69%) and missing `days_since_last_discharge` (8.43% vs 18.03%) are strongly protective signals—clinicians skip albumin in lower-acuity stays, and blank `days_since_last_discharge` indicates no prior admission on record. Missingness indicators (`*_is_missing`) must be retained before imputation.

![Informative Missingness](../reports/figures/informative_missingness.png)

## 4. Data Quality Findings & Cleaning Strategy

### 4.1 Laboratory Unit Errors & Slipped Decimals
Implemented in [preprocessing.py](../src/h3_readmission/preprocessing.py):

| Lab Feature | Plausible Range | Anomalies (Train / Test) | Observed Error Pattern | Deterministic Cleaning Rule |
|---|---|---|---|---|
| `hb_g_dl` | 3.0 – 22.0 g/dL | 34 / 6 | Entered in **g/L** (82–149) | If `> 30`: divide by `10.0` |
| `creatinine_mg_dl` | 0.2 – 20.0 mg/dL | 75 / 19 | Entered in **µmol/L** (27–629) | If `> 25`: divide by `88.4` |
| `sodium_mmol_l` | 110 – 175 mmol/L | 21 / 6 | **Slipped decimal** (12.9–14.5) | If `< 25`: multiply by `10.0` |
| `potassium_mmol_l` | 1.8 – 9.0 mmol/L | 36 / 4 | **Slipped decimal** (36–51) | If `> 15`: divide by `10.0` |
| `hba1c_pct` | 3.5 – 20.0 % | 44 / 17 | **IFCC mmol/mol** (33–101) | If `> 25`: `(val / 10.929) + 2.15` |
| `wbc_10e9_l` | 0.2 – 100.0 ×10⁹/L | 96 / 30 | Entered in **cells/µL** (3,900–15,800) | If `> 200`: divide by `1000.0` |
| `albumin_g_dl` | 1.0 – 6.0 g/dL | 0 / 0 | Clean | Keep as-is |

### 4.2 Logical Consistency & Age Rounding
- `length_of_stay_days == (discharge_date - admit_date).days`: **0 mismatches** in train and test.
- `prior_admissions_6m <= prior_admissions_12m`: **0 violations** in train and test.
- `n_secondary_dx` vs semicolon-delimited count in `secondary_dx_codes`: **0 mismatches** in train and test.
- **Age rounding:** 26.10% of train ages and 27.32% of test ages are multiples of 5 (vs ~20% expected uniformly), confirming rounded/estimated ages.

### 4.3 Diagnosis Coding Messiness & ICD-10 Normalization
Implemented in [icd10.py](../src/h3_readmission/icd10.py) using `data/icd10_reference.csv`:
- Raw `primary_dx_code` has **692 unique values** (283 not directly matching `icd10_reference.csv`).
- After case/whitespace normalization, dotless ICD-10 recovery (`I509` → `I50.9`), legacy WHO code mapping (`A90` → `A97.9`, `A91` → `A97.1`), description-assisted disambiguation (`LSCS` + `elective` → `O82.0`), and a curated 157-entry clinical abbreviation dictionary (`# NOF` → `S72.0`, `ADHF` → `I50.0`, `AECOPD` → `J44.1`, `FTND` → `O80.0`, etc.), **100.00% of all 25,530 primary diagnoses and 100.00% of all secondary diagnoses** map to official WHO ICD-10 codes and chapters.

## 5. Conservative Duplicate Detection Methodology

Implemented in [deduplication.py](../src/h3_readmission/deduplication.py):
- **Blocking:** Exact match on `(admit_date, discharge_date, sex, department, primary_dx_norm)` across distinct `patient_id`s, with `abs(age_diff) <= 5` and **zero conflicting non-null labs** (any lab differing by `> 0.15`, or `> 1.5` for sodium, immediately rejects the match).
- **Confidence Tiers:**
  - **HIGH:** `>= 2` matching non-null labs, OR `>= 1` matching lab + exact `n_discharge_medications` and `discharge_disposition`.
  - **MEDIUM:** `abs(age_diff) <= 2` + exact `n_discharge_medications`, `discharge_disposition`, and `admission_type` with 0 lab conflicts.
- **Results:**
  - **Train:** **454** suspected duplicate pairs (**438 HIGH**, **16 MEDIUM**), collapsing 13,975 raw `patient_id`s into **13,578** canonical `entity_patient_id`s.
  - **Test:** **142** suspected duplicate pairs (**139 HIGH**, **3 MEDIUM**), collapsing 5,486 raw `patient_id`s into **5,344** canonical `entity_patient_id`s.
- **Handling at inference:** Every test encounter receives a prediction; suspected duplicate pairs can be harmonized (e.g., averaged/identical score) in Phase 1.

## 6. Weekly Patterns, Clinical Risk Drivers & Train-Test Shift

![Weekly Volume and Readmission Rate](../reports/figures/weekly_volume_and_rate.png)

![Readmission by Department and Disposition](../reports/figures/readmission_by_dept_and_disposition.png)

![Train vs Test Department Shift](../reports/figures/train_test_department_shift.png)

- **Weekly capacity context:** Train averages **270.9 discharges/week** (range 225–322); test averages **211.0 discharges/week** (range 189–255). With 50 calls/week, the care team reaches ~23.7% of test discharges per week.
- **High-risk clinical segments:** `LAMA / DAMA` disposition has **34.60%** unplanned readmission rate (vs 12.71% Home); `Nephrology` (25.63%), `Cardiology` (18.83%), `Pulmonary Medicine` (18.63%), and `General Medicine` (18.43%) are highest-risk departments, whereas `Obstetrics & Gynaecology` (24.78% of stays) has only **1.95%** unplanned readmission.
- **Train-test distribution shift:** Most numeric and categorical distributions are stable (`PSI < 0.02` for labs, age, LOS, meds), **except `days_since_last_discharge`** (`PSI = 0.1852`, `KS = 0.1557`; median rises from 170 days in train to 293 days in test) because test occurs 18 months later in the hospital's longitudinal record, and `prior_admissions_6m` mean drops slightly (`0.437` → `0.331`) because test contains 1 index stay per patient rather than repeat acute readmission stays.
