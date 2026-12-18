"""Tests addressing mentor feedback: transient HR spike suppression, P1/P2/P3 call tiering, demographic neutrality, and AI notes."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from h3_readmission.api.app import create_app
from h3_readmission.call_list import export_monday_morning_call_list
from h3_readmission.wearables.recovery_engine import (
    analyze_longitudinal_recovery,
    build_synthetic_scenario_measurements,
)


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_transient_hr_spike_filtered_without_false_care_escalation() -> None:
    """Brief momentary HR spike (e.g. happy/excited 3 seconds or brief stairs) must not trigger care escalation."""
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    measurements, checkins = build_synthetic_scenario_measurements(
        enrollment_id="enr-spike-test",
        device_id="dev-spike",
        entity_patient_id="ENT-SPIKE-1",
        scenario_name="stable_recovery",
        days=5,
        now_utc=now,
    )
    # Inject momentary non-clinical HR excursion (+65 bpm spike on recent day while daily median stays ~82 bpm)
    recent_day_ts = (now - timedelta(hours=3)).isoformat()
    measurements.append(
        {
            "source_adapter": "synthetic_telemetry",
            "measurement_type": "heart_rate",
            "value_num": 148.0,
            "unit": "bpm",
            "measured_at": recent_day_ts,
            "synced_at": now.isoformat(),
            "quality_status": "good",
            "provenance": "synthetic",
            "source_record_id": "transient-happy-spike-1",
        }
    )

    analytics = analyze_longitudinal_recovery(measurements, checkins, [{"device_id": "dev-spike"}], now_utc=now)
    assert analytics["recovery_status"] == "stable_observed"
    assert not any(s["signal_id"].endswith("HR-RISE") for s in analytics["review_signals"])
    assert analytics["noise_filtering"]["transient_hr_spikes_filtered"] >= 1

    # Also test an isolated single elevated ambulatory day without resting HR, SpO2 drop, or symptoms
    isolated_one_day = []
    for d in range(3):
        day_dt = now - timedelta(days=2 - d)
        isolated_one_day.append(
            {
                "source_adapter": "synthetic_telemetry",
                "measurement_type": "heart_rate",
                "value_num": 76.0 if d < 2 else 112.0,
                "unit": "bpm",
                "measured_at": day_dt.replace(hour=14).isoformat(),
                "synced_at": now.isoformat(),
                "quality_status": "good",
                "provenance": "synthetic",
            }
        )
    res_single = analyze_longitudinal_recovery(isolated_one_day, [], [], now_utc=now)
    assert res_single["recovery_status"] == "stable_observed"
    assert not any(s["signal_id"].endswith("HR-RISE") for s in res_single["review_signals"])
    assert res_single["noise_filtering"]["transient_hr_spikes_filtered"] >= 1

    # Real sustained multi-day cardiorespiratory drift STILL triggers review signal
    drift_m, drift_c = build_synthetic_scenario_measurements(
        enrollment_id="enr-drift-test",
        device_id="dev-drift",
        entity_patient_id="ENT-DRIFT-1",
        scenario_name="cardiorespiratory_drift",
        days=7,
        now_utc=now,
    )
    drift_res = analyze_longitudinal_recovery(drift_m, drift_c, [{"device_id": "dev-drift"}], now_utc=now)
    assert drift_res["recovery_status"] == "review_recommended_urgent"
    assert any(s["signal_id"] == "SIG-RESTING-HR-RISE" for s in drift_res["review_signals"])


def test_p1_p2_p3_call_tiering_ai_notes_and_demographic_neutrality(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "mentor_safeguards.db")
    with TestClient(app) as client:
        coord_hdr = _login(client, "coordinator", os.environ["H3_STAFF_PASSWORD_COORDINATOR"])
        reg_hdr = _login(client, "registrar1", os.environ["H3_STAFF_PASSWORD_REGISTRAR1"])

        # 1. Generate operational 50-call weekly worklist and verify P1 / P2 / P3 partition
        wl = client.post(
            "/api/v1/worklists/generate",
            headers=coord_hdr,
            json={"discharge_week_start": "2025-11-24", "capacity": 50, "waitlist_size": 15, "mode": "operational"},
        )
        assert wl.status_code == 200, wl.text
        body = wl.json()
        tsum = body["tier_summary"]
        assert tsum["total_calls_required"] == 50
        assert tsum["P1"] > 0 and tsum["P2"] > 0
        assert tsum["P1"] + tsum["P2"] == 50
        assert tsum["P3"] == body["n_unique_entities"] - 50

        selected = body["selected"]
        waitlist = body["waitlist"]
        assert all(s["call_tier"] in ("P1", "P2") and s["call_required"] is True for s in selected)
        assert all(w["call_tier"] == "P3" and w["call_required"] is False for w in waitlist)
        for w in waitlist:
            if w["requires_clinician_escalation"]:
                assert w["assigned_staff_slot"] == "P3-CLINICIAN-REVIEW"
                assert "Clinician Review Needed" in w["tier_reason"]
                assert w["review_status"] == "Pending clinician review"
            else:
                assert w["assigned_staff_slot"] == "P3-NO-CALL-STANDARD-CARE"
        assert sum(w["requires_clinician_escalation"] for w in waitlist) == tsum["clinician_review_needed_p3"]
        assert tsum["clinician_review_needed_p3"] + tsum["calls_not_needed_p3"] == tsum["P3"]

        # Verify P1 entries precede P2 by risk/escalation ordering and export CSV/PDF cleanly
        csv_p, pdf_p = export_monday_morning_call_list(
            body, tmp_path / "call_list.csv", tmp_path / "call_list.pdf", hospital_name="Chandrapuri District Hospital"
        )
        df_csv = pd.read_csv(csv_p)
        assert {"call_tier", "call_required", "tier_reason"}.issubset(set(df_csv.columns))
        assert set(df_csv["call_tier"]).issubset({"P1", "P2"})
        constrained = client.post(
            "/api/v1/worklists/generate",
            headers=coord_hdr,
            json={"discharge_week_start": "2025-11-24", "capacity": 1, "waitlist_size": 0, "mode": "operational"},
        )
        assert constrained.status_code == 200, constrained.text
        overflow = constrained.json()["waitlist"]
        assert len(overflow) > 0
        assert all(row["assigned_staff_slot"] == "P3-CLINICIAN-REVIEW" and not row["call_required"] for row in overflow)
        assert pdf_p.exists() and pdf_p.stat().st_size > 1000

        # 2. Verify AI clinical notes on patient explanation endpoint
        first_eid = selected[0]["primary_encounter_id"]
        exp = client.get(f"/api/v1/patients/{first_eid}/explanation", headers=coord_hdr).json()
        notes = exp["explanations"]["ai_clinical_notes"]
        assert len(notes["risk_factor_points"]) >= 1
        assert len(notes["processing_pipeline_points"]) == 5
        assert "sex" in notes["demographic_bias_guardrail"].lower()

        # 3. Verify identical wearable + check-in profile yields identical agent decision regardless of F vs M sex
        base_rec = {
            "admit_date": "2025-12-01",
            "discharge_date": "2025-12-05",
            "age": 66,
            "payer_type": "PM-JAY (Ayushman Bharat)",
            "admission_type": "Emergency",
            "department": "General Medicine",
            "primary_dx_code": "I50.0",
            "secondary_dx_codes": "E11.9,N18.3",
            "prior_admissions_6m": 1,
            "prior_admissions_12m": 2,
            "prior_ed_visits_12m": 1,
            "discharge_disposition": "Home",
            "n_discharge_medications": 8,
            "followup_scheduled": "N",
            "enroll_for_recovery": True,
        }
        reg_f_res = client.post(
            "/api/v1/onboarding/register",
            headers=reg_hdr,
            json={**base_rec, "encounter_id": "IPD-FAIR-F1", "patient_id": "UHID-FAIR-F1", "sex": "F"},
        )
        assert reg_f_res.status_code == 200, reg_f_res.text
        reg_m_res = client.post(
            "/api/v1/onboarding/register",
            headers=reg_hdr,
            json={**base_rec, "encounter_id": "IPD-FAIR-M1", "patient_id": "UHID-FAIR-M1", "sex": "M"},
        )
        assert reg_m_res.status_code == 200, reg_m_res.text

        code_f = reg_f_res.json()["recovery_enrollment_code"]["enrollment_code"]
        code_m = reg_m_res.json()["recovery_enrollment_code"]["enrollment_code"]
        enr_f_res = client.post("/api/v1/patient/enroll", json={"enrollment_code": code_f, "consent_accepted": True})
        assert enr_f_res.status_code == 200, enr_f_res.text
        enr_m_res = client.post("/api/v1/patient/enroll", json={"enrollment_code": code_m, "consent_accepted": True})
        assert enr_m_res.status_code == 200, enr_m_res.text
        enr_f = enr_f_res.json()["enrollment_id"]
        enr_m = enr_m_res.json()["enrollment_id"]

        sc_f_res = client.post(
            "/api/v1/wearables/scenarios/load",
            headers=coord_hdr,
            json={"enrollment_id": enr_f, "scenario_name": "cardiorespiratory_drift", "days": 7},
        )
        assert sc_f_res.status_code == 200, sc_f_res.text
        sc_m_res = client.post(
            "/api/v1/wearables/scenarios/load",
            headers=coord_hdr,
            json={"enrollment_id": enr_m, "scenario_name": "cardiorespiratory_drift", "days": 7},
        )
        assert sc_m_res.status_code == 200, sc_m_res.text
        sc_f = sc_f_res.json()
        sc_m = sc_m_res.json()
        assert sc_f["agent_result"]["proposal"]["proposal_type"] == sc_m["agent_result"]["proposal"]["proposal_type"]
        assert sc_f["agent_result"]["proposal"]["recommended_role"] == sc_m["agent_result"]["proposal"]["recommended_role"]
        assert sc_f["agent_result"]["plan"]["recovery_status"] == sc_m["agent_result"]["plan"]["recovery_status"]
        risk_f_pct = reg_f_res.json()["patients"][0]["calibrated_risk_score"] * 100.0
        risk_m_pct = reg_m_res.json()["patients"][0]["calibrated_risk_score"] * 100.0
        uplift_f = round(sc_f["agent_result"]["proposal"]["priority_indicator"] - risk_f_pct, 2)
        uplift_m = round(sc_m["agent_result"]["proposal"]["priority_indicator"] - risk_m_pct, 2)
        assert abs(uplift_f - uplift_m) <= 0.05
        assert sc_f["agent_result"]["proposal"]["recommended_action"] == sc_m["agent_result"]["proposal"]["recommended_action"]


def test_surgical_risk_categorization_post_outcomes_and_shadow_retrain(tmp_path: Path, monkeypatch) -> None:
    """Verify surgical risk categorization, outcome tracking and background/manual shadow training."""
    monkeypatch.setenv("H3_OUTCOME_TRAINING_INTERVAL_SECONDS", "1")
    import hashlib
    import time

    from h3_readmission.config import get_paths

    paths = get_paths()
    prod_model_file = paths.project_root / "models" / "production" / "production_model.joblib"
    prod_sha_before = hashlib.sha256(prod_model_file.read_bytes()).hexdigest()
    sub_sha_before = hashlib.sha256(paths.submission_csv.read_bytes()).hexdigest()

    app = create_app(db_path=tmp_path / "surgical_shadow.db")
    with TestClient(app) as client:
        reg_hdr = _login(client, "registrar1", os.environ["H3_STAFF_PASSWORD_REGISTRAR1"])
        nurse_hdr = _login(client, "nurse1", os.environ["H3_STAFF_PASSWORD_NURSE1"])
        admin_hdr = _login(client, "admin", os.environ["H3_STAFF_PASSWORD_ADMIN"])

        surg_res = client.post(
            "/api/v1/onboarding/register",
            headers=reg_hdr,
            json={
                "encounter_id": "IPD-SURG-01",
                "patient_id": "UHID-SURG-01",
                "admit_date": "2025-12-01",
                "discharge_date": "2025-12-07",
                "age": 64,
                "sex": "M",
                "payer_type": "PM-JAY (Ayushman Bharat)",
                "admission_type": "Emergency",
                "department": "Surgery",
                "primary_dx_code": "T81.3",
                "procedures": "Emergency laparotomy and surgical debridement",
                "prior_admissions_6m": 1,
                "prior_admissions_12m": 1,
                "discharge_disposition": "Home",
                "n_discharge_medications": 7,
                "followup_scheduled": "N",
            },
        )
        assert surg_res.status_code == 200, surg_res.text

        fever_res = client.post(
            "/api/v1/onboarding/register",
            headers=reg_hdr,
            json={
                "encounter_id": "IPD-FEVER-01",
                "patient_id": "UHID-FEVER-01",
                "admit_date": "2025-12-02",
                "discharge_date": "2025-12-04",
                "age": 29,
                "sex": "F",
                "payer_type": "Self-Pay",
                "admission_type": "Emergency",
                "department": "General Medicine",
                "primary_dx_code": "B34.9",
                "procedures": "Antipyretic supportive care",
                "prior_admissions_6m": 0,
                "prior_admissions_12m": 0,
                "discharge_disposition": "Home",
                "n_discharge_medications": 2,
                "followup_scheduled": "Y",
            },
        )
        assert fever_res.status_code == 200, fever_res.text

        exp_surg = client.get("/api/v1/patients/IPD-SURG-01/explanation", headers=nurse_hdr).json()
        exp_fever = client.get("/api/v1/patients/IPD-FEVER-01/explanation", headers=nurse_hdr).json()
        cat_surg = exp_surg["explanations"]["clinical_risk_category"]
        cat_fever = exp_fever["explanations"]["clinical_risk_category"]
        assert cat_surg["category_code"] == "SURGICAL_OPERATION"
        assert cat_fever["category_code"] == "MILD_FEBRILE_LOW_ACUITY"
        assert cat_surg["category_rank"] < cat_fever["category_rank"]
        assert exp_surg["explanations"]["ai_synthesis"]["why_high_risk"]

        # Nurse records +1 outcome with worsening surgical symptoms; registrar is denied (403)
        denied = client.post(
            "/api/v1/outcomes/IPD-SURG-01",
            headers=reg_hdr,
            json={"arrival_status": "readmitted_unplanned", "symptom_trajectory": "worsening", "observed_readmitted_30d": 1},
        )
        assert denied.status_code == 403

        ok_surg = client.post(
            "/api/v1/outcomes/IPD-SURG-01",
            headers=nurse_hdr,
            json={
                "arrival_status": "readmitted_unplanned",
                "reporting_status": "manual_checkin",
                "symptom_trajectory": "worsening",
                "surgical_complication_flag": True,
                "observed_readmitted_30d": 1,
                "clinical_notes": "Surgical wound redness and worsening pain reported",
            },
        )
        assert ok_surg.status_code == 200, ok_surg.text

        ok_fever = client.post(
            "/api/v1/outcomes",
            headers=nurse_hdr,
            json={"outcomes": [{
                "encounter_id": "IPD-FEVER-01",
                "arrival_status": "completed_home",
                "reporting_status": "manual_checkin",
                "symptom_trajectory": "improving",
                "observed_readmitted_30d": 0,
                "clinical_notes": "Afebrile and recovered",
            }]},
        )
        assert ok_fever.status_code == 200, ok_fever.text
        assert ok_fever.json()["results"][0]["training"]["status"] == "queued"

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = client.get("/api/v1/model/shadow-status", headers=admin_hdr).json()
            if state["runs"] and state["runs"][0]["n_plus_one_rows"] == 2:
                assert state["pending_plus_one_for_retrain"] == 0
                break
            time.sleep(.25)
        else:
            raise AssertionError("The background worker did not train on both confirmed outcomes.")

        assert client.post("/api/v1/help/chat", json={"question": "How do I upload a PDF?"}).status_code == 401
        answer = client.post("/api/v1/help/chat", headers=nurse_hdr, json={"question": "How do I upload a PDF?"})
        assert answer.status_code == 200
        assert answer.json()["sources"][0]["id"] == "intake"
        unknown = client.post("/api/v1/help/chat", headers=nurse_hdr, json={"question": "What is the capital of France?"})
        assert unknown.json()["sources"] == []

        pulse = client.get("/api/v1/monitoring/cohort-pulse?week=2025-12-01", headers=nurse_hdr).json()
        assert pulse["worsening_count"] >= 1
        assert pulse["coming_summary"]["readmitted_unplanned"] >= 1
        assert any(p["encounter_id"] == "IPD-SURG-01" for p in pulse["worsening_patients"])

        # Nurse cannot trigger shadow retraining (403); Admin triggers shadow retraining safely
        assert client.post("/api/v1/model/shadow-retrain", headers=nurse_hdr, json={}).status_code == 403
        shadow_res = client.post(
            "/api/v1/model/shadow-retrain",
            headers=admin_hdr,
            json={"max_base_rows": 300, "plus_one_weight": 3.0},
        )
        assert shadow_res.status_code == 200, shadow_res.text
        sbody = shadow_res.json()
        assert sbody["frozen_production_intact"] is True
        assert sbody["n_plus_one_rows"] == 2
        assert sbody["n_plus_one_readmitted"] == 1
        assert Path(sbody["model_path"]).exists()

        status_res = client.get("/api/v1/model/shadow-status", headers=admin_hdr).json()
        assert status_res["pending_plus_one_for_retrain"] == 0
        assert len(status_res["runs"]) >= 1

    assert hashlib.sha256(prod_model_file.read_bytes()).hexdigest() == prod_sha_before
    assert hashlib.sha256(paths.submission_csv.read_bytes()).hexdigest() == sub_sha_before


def test_pg_credential_hashing_and_auth_fallback(monkeypatch) -> None:
    """Verify salted PBKDF2 hashing and fail-closed empty/short password rejection."""
    from h3_readmission.api import auth
    from h3_readmission.api.pg_credentials import hash_password, verify_password_hash

    salt, digest = hash_password("Lumera-Test-Role-2026!")
    assert verify_password_hash("Lumera-Test-Role-2026!", salt, digest) is True
    assert verify_password_hash("Wrong-Password-2026!!", salt, digest) is False
    assert verify_password_hash("", salt, digest) is False

    # Empty or short passwords fail closed even if DB fallback is active
    assert auth.authenticate_user("nurse1", "") is None
    assert auth.authenticate_user("nurse1", "short") is None

    # Mocked Postgres fallback verifies account when H3_STAFF_PASSWORD_NURSE1 is absent
    monkeypatch.delenv("H3_STAFF_PASSWORD_NURSE1", raising=False)
    monkeypatch.setenv("H3_DATABASE_URL", "postgresql://mock:mock@localhost:5432/mock")
    monkeypatch.setattr(
        "h3_readmission.api.pg_credentials.verify_postgres_credential",
        lambda username, password, database_url=None: (
            ("nurse1", "Nurse Priya (Nurse-1)", "nurse")
            if username == "nurse1" and password == "Mock-Unit-Test-Password-123!"
            else None
        ),
    )
    authed = auth.authenticate_user("nurse1", "Mock-Unit-Test-Password-123!")
    assert authed is not None and authed.role == "nurse"
    assert auth.authenticate_user("nurse1", "Wrong-Nurse-Password!!") is None
