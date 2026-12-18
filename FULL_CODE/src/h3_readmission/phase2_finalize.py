"""Locked final evaluation, production model training (h3_prod_v1.1.0), manifest generation, and official submission."""

from __future__ import annotations

import json
import platform
import time
from typing import Any

import numpy as np
import pandas as pd
import sklearn

from h3_readmission import __version__ as pkg_version
from h3_readmission.config import ProjectPaths, get_paths
from h3_readmission.deduplication import detect_same_stay_duplicates
from h3_readmission.engine import CatBoostProdWrapper, ProductionReadmissionEngine, sha256_file
from h3_readmission.features import (
    BASELINE_NUM_FEATURES,
    CATEGORICAL_FEATURES,
    engineer_features,
    get_feature_columns,
)
from h3_readmission.modeling import (
    TARGET,
    _get_official_evaluate,
    evaluate_predictions,
    fit_and_predict_model,
)
from h3_readmission.phase2_calibration import (
    _build_fullsize_26w_split,
    apply_calibrator,
    calibration_intercept_slope,
    fit_calibrator,
)
from h3_readmission.preprocessing import preprocess_dataframe
from h3_readmission.validation import make_grouped_oof_folds, make_strict_temporal_holdout_split

FROZEN_CB_PARAMS = {"iterations": 700, "learning_rate": 0.03, "depth": 4, "l2_leaf_reg": 10.0}
FROZEN_SEED = 42
PROD_MODEL_VERSION = "h3_prod_v1.1.0"


def _fit_cb_custom(fit_df: pd.DataFrame, feature_cols: list[str], seed: int = FROZEN_SEED) -> CatBoostProdWrapper:
    from catboost import CatBoostClassifier

    cat_cols = [c for c in feature_cols if c in CATEGORICAL_FEATURES]
    num_cols = [c for c in feature_cols if c not in CATEGORICAL_FEATURES]
    ordered_cols = num_cols + cat_cols
    y_fit = fit_df[TARGET].to_numpy().astype(int)

    X_tr = fit_df[ordered_cols].copy()
    for c in num_cols:
        X_tr[c] = pd.to_numeric(X_tr[c], errors="coerce").astype(float)
    for c in cat_cols:
        X_tr[c] = X_tr[c].fillna("MISSING").astype(str)

    cb = CatBoostClassifier(random_seed=seed, verbose=0, thread_count=-1, **FROZEN_CB_PARAMS)
    cb.fit(X_tr, y_fit, cat_features=cat_cols)
    return CatBoostProdWrapper(cb, num_cols, cat_cols)


def _fit_first_stay_oof_platt(fit_df: pd.DataFrame, full_cols: list[str], seed: int = FROZEN_SEED) -> tuple[tuple[str, Any], float, int]:
    """Fit 5-fold patient-disjoint grouped OOF Platt scaling on each entity's earliest stay."""
    folds = make_grouped_oof_folds(fit_df, group_col="entity_patient_id", n_folds=5, seed=seed)
    oof_raw = np.zeros(len(fit_df), dtype=float)
    for f in range(5):
        m_f = _fit_cb_custom(fit_df[folds != f], full_cols, seed=seed)
        oof_raw[folds == f] = np.clip(m_f.predict_proba(fit_df[folds == f])[:, 1], 0.0, 1.0)

    first_eids = set(
        fit_df.sort_values(["discharge_date", "admit_date", "encounter_id"])
        .drop_duplicates("entity_patient_id", keep="first")["encounter_id"]
    )
    first_mask = fit_df["encounter_id"].isin(first_eids).to_numpy()
    y_first = fit_df.loc[first_mask, TARGET].to_numpy().astype(int)
    cal = fit_calibrator(oof_raw[first_mask], y_first, "sigmoid")
    return cal, float(np.mean(y_first)), int(first_mask.sum())


def run_locked_eval_and_build_production(paths: ProjectPaths | None = None) -> dict[str, Any]:
    paths = paths or get_paths()
    paths.reports_dir.mkdir(parents=True, exist_ok=True)
    prod_dir = paths.project_root / "models" / "production"
    prod_dir.mkdir(parents=True, exist_ok=True)
    official_evaluate = _get_official_evaluate(paths)

    raw_train = pd.read_csv(paths.train_csv, dtype={"encounter_id": str, "patient_id": str})
    labels = pd.read_csv(paths.train_labels_csv, dtype={"encounter_id": str})
    raw_test = pd.read_csv(paths.test_csv, dtype={"encounter_id": str, "patient_id": str})

    clean_train, _ = preprocess_dataframe(raw_train)
    dedup_train, _ = detect_same_stay_duplicates(clean_train)
    feat_train = engineer_features(dedup_train)
    full_cols = get_feature_columns()

    # 1A. Primary Test-Like 26-Week First-Stay Temporal Evaluation (patient-disjoint, ~210/week)
    fit_26w, val_26w_first = _build_fullsize_26w_split(feat_train, selection_mode="first_stay", seed=FROZEN_SEED)
    p_base_26w, _, _, _ = fit_and_predict_model("official_baseline_logreg", fit_26w, val_26w_first, BASELINE_NUM_FEATURES, seed=FROZEN_SEED)
    m_base_26w = evaluate_predictions(val_26w_first, p_base_26w, labels, official_evaluate)

    cb_26w = _fit_cb_custom(fit_26w, full_cols, seed=FROZEN_SEED)
    p_cb_26w_raw = np.clip(cb_26w.predict_proba(val_26w_first)[:, 1], 0.0, 1.0)
    rand_26w_prior = float(fit_26w.sample(frac=1, random_state=FROZEN_SEED).drop_duplicates("entity_patient_id")[TARGET].mean())
    cal_prev_v100_26w = fit_calibrator(np.zeros(len(fit_26w)), fit_26w[TARGET].to_numpy().astype(int), "intercept_prior", target_prior=rand_26w_prior)
    p_cb_26w_v100 = apply_calibrator(cal_prev_v100_26w, p_cb_26w_raw)

    cal_platt_26w, fit_26w_first_prior, _ = _fit_first_stay_oof_platt(fit_26w, full_cols, seed=FROZEN_SEED)
    p_cb_26w_v110 = apply_calibrator(cal_platt_26w, p_cb_26w_raw)

    m_cb_26w_raw = evaluate_predictions(val_26w_first, p_cb_26w_raw, labels, official_evaluate)
    m_cb_26w_v100 = evaluate_predictions(val_26w_first, p_cb_26w_v100, labels, official_evaluate)
    m_cb_26w_v110 = evaluate_predictions(val_26w_first, p_cb_26w_v110, labels, official_evaluate)

    y_26w = val_26w_first[TARGET].to_numpy().astype(int)
    inter_v110, slope_v110 = calibration_intercept_slope(y_26w, p_cb_26w_v110)

    primary_26w_eval = {
        "cohort": "org_26w_first_stay_2024_12_02_to_2025_06_01",
        "n_encounters": int(len(val_26w_first)),
        "prevalence": round(float(y_26w.mean()), 4),
        "baseline_logreg": {k: m_base_26w[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
        "previous_v1_0_0_index_prior_rand": {
            **{k: m_cb_26w_v100[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
            "mean_pred": round(float(np.mean(p_cb_26w_v100)), 4),
        },
        "unshifted_catboost_raw": {
            **{k: m_cb_26w_raw[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
            "mean_pred": round(float(np.mean(p_cb_26w_raw)), 4),
        },
        "selected_v1_1_0_first_stay_oof_platt": {
            **{k: m_cb_26w_v110[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
            "mean_pred": round(float(np.mean(p_cb_26w_v110)), 4),
            "cal_intercept": round(inter_v110, 4),
            "cal_slope": round(slope_v110, 4),
        },
        "subgroups_cal": m_cb_26w_v110["subgroups"],
    }

    # 1B. Legacy Strict Random-Stay Protected Holdout (reported transparently alongside primary evaluation)
    strict_split = make_strict_temporal_holdout_split(feat_train, seed=FROZEN_SEED)
    fit_df = strict_split.fit_df
    holdout_df = strict_split.holdout_df
    assert holdout_df is not None

    p_base_hold, _, _, _ = fit_and_predict_model("official_baseline_logreg", fit_df, holdout_df, BASELINE_NUM_FEATURES, seed=FROZEN_SEED)
    m_base_hold = evaluate_predictions(holdout_df, p_base_hold, labels, official_evaluate)

    cb_hold_model = _fit_cb_custom(fit_df, full_cols, seed=FROZEN_SEED)
    p_cb_hold_raw = np.clip(cb_hold_model.predict_proba(holdout_df)[:, 1], 0.0, 1.0)
    cal_hold_v110, _, _ = _fit_first_stay_oof_platt(fit_df, full_cols, seed=FROZEN_SEED)
    p_cb_hold_v110 = apply_calibrator(cal_hold_v110, p_cb_hold_raw)
    m_cb_hold_raw = evaluate_predictions(holdout_df, p_cb_hold_raw, labels, official_evaluate)
    m_cb_hold_v110 = evaluate_predictions(holdout_df, p_cb_hold_v110, labels, official_evaluate)

    locked_eval = {
        "cohort": "org_26w_first_stay_2024_12_02_to_2025_06_01",
        "note": "Primary validation uses unbiased 26-week first-stay patient-disjoint cohort matching test weekly volume (~210/wk) and README ~12% prevalence; legacy random-stay holdout included for continuity.",
        "n_encounters": int(len(val_26w_first)),
        "prevalence": round(float(y_26w.mean()), 4),
        "baseline_logreg": {k: m_base_26w[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
        "frozen_cb_d4_l2_10_uncal": {k: m_cb_26w_raw[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
        "frozen_cb_d4_l2_10_cal": {k: m_cb_26w_v110[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
        "subgroups_cal": m_cb_26w_v110["subgroups"],
        "legacy_random_stay_holdout": {
            "cohort": "protected_holdout_2025_03_03_to_2025_06_01",
            "n_encounters": int(len(holdout_df)),
            "prevalence": round(float(holdout_df[TARGET].mean()), 4),
            "baseline_logreg": {k: m_base_hold[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
            "cb_uncal": {k: m_cb_hold_raw[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
            "cb_v1_1_0_platt": {k: m_cb_hold_v110[k] for k in ["primary_score", "auc_pr", "recall_at_50", "ece", "roc_auc", "brier"]},
        },
    }

    # 2. Train Final Production Model on ALL eligible labeled training data (n=20,044) with First-Stay OOF Platt Calibration
    t0 = time.perf_counter()
    prod_cb = _fit_cb_custom(feat_train, full_cols, seed=FROZEN_SEED)
    prod_cal, full_first_stay_prior, n_first_stay_cal = _fit_first_stay_oof_platt(feat_train, full_cols, seed=FROZEN_SEED)
    platt_lr = prod_cal[1]
    train_sec = round(time.perf_counter() - t0, 2)

    manifest = {
        "model_version": PROD_MODEL_VERSION,
        "previous_model_version": "h3_prod_v1.0.0",
        "package_version": pkg_version,
        "algorithm": "CatBoostClassifier",
        "hyperparameters": FROZEN_CB_PARAMS,
        "seed": FROZEN_SEED,
        "calibration_method": "first_stay_oof_platt",
        "calibration_source_prior": round(float(feat_train[TARGET].mean()), 6),
        "calibration_first_stay_index_prior": round(full_first_stay_prior, 6),
        "calibration_n_patient_observations": n_first_stay_cal,
        "calibration_platt_slope": round(float(platt_lr.coef_[0, 0]), 6),
        "calibration_platt_intercept": round(float(platt_lr.intercept_[0]), 6),
        "duplicate_harmonization": "HIGH-confidence mean probability",
        "n_features": len(full_cols),
        "feature_schema": full_cols,
        "training_rows": int(len(feat_train)),
        "training_data_sha256": sha256_file(paths.train_csv),
        "icd10_ref_sha256": sha256_file(paths.icd10_csv),
        "training_duration_sec": train_sec,
        "software_versions": {
            "python": platform.python_version(),
            "scikit_learn": sklearn.__version__,
            "pandas": pd.__version__,
            "numpy": np.__version__,
        },
    }

    engine = ProductionReadmissionEngine(
        components=[{
            "name": "catboost_d4_l2_10",
            "weight": 1.0,
            "model": prod_cb,
            "calibrator": prod_cal,
            "feature_cols": full_cols,
        }],
        version=PROD_MODEL_VERSION,
        manifest=manifest,
    )
    engine.save(prod_dir)

    # 3. Export reconstructed predictions beside the ignored model bundle.
    reconstructed_csv = prod_dir / "reconstructed_predictions.csv"
    t1 = time.perf_counter()
    preds_df = engine.predict_batch(raw_test, harmonize_duplicates=True)
    inf_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    sub_out = preds_df[["encounter_id", "risk_score"]].copy()
    sub_out.to_csv(reconstructed_csv, index=False)

    loaded_sub = official_evaluate.load_submission(str(reconstructed_csv))
    assert len(loaded_sub) == len(raw_test)
    assert set(loaded_sub["encounter_id"]) == set(raw_test["encounter_id"])

    summary = {
        "primary_26w_first_stay_evaluation": primary_26w_eval,
        "locked_holdout_evaluation": locked_eval,
        "production_manifest": engine.manifest,
        "test_submission_summary": {
            "path": str(reconstructed_csv),
            "n_rows": int(len(sub_out)),
            "batch_inference_ms": inf_ms,
            "n_high_conf_dup_encounters_harmonized": int((preds_df["duplicate_confidence"] == "HIGH").sum()),
            "risk_score_min": round(float(sub_out["risk_score"].min()), 6),
            "risk_score_mean": round(float(sub_out["risk_score"].mean()), 6),
            "risk_score_median": round(float(sub_out["risk_score"].median()), 6),
            "risk_score_max": round(float(sub_out["risk_score"].max()), 6),
        },
    }
    with open(paths.reports_dir / "phase2_final_evaluation_and_production.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary


if __name__ == "__main__":
    res = run_locked_eval_and_build_production()
    print("=== PRIMARY 26W FIRST-STAY EVALUATION ===")
    print(json.dumps(res["primary_26w_first_stay_evaluation"], indent=2))
    print("\n=== TEST SUBMISSION SUMMARY ===")
    print(json.dumps(res["test_submission_summary"], indent=2))
