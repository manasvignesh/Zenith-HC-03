"""Weekly prioritization (Official vs Operational modes), explainability formatting, and staff workload assignment engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import pandas as pd

from h3_readmission.patient_intelligence import PatientIntelligenceRecord, format_actionable_driver_summary


@dataclass
class OperationalCallEntry:
    rank: int
    entity_patient_id: str
    primary_encounter_id: str
    source_encounter_ids: list[str]
    patient_ids: list[str]
    discharge_date: str
    discharge_week_start: str
    calibrated_risk_score: float
    duplicate_confidence: str
    requires_clinician_escalation: bool
    primary_intervention: str
    secondary_interventions: list[str]
    assigned_role: str
    assigned_staff_slot: str
    review_status: str
    observed_clinical_facts: str
    concise_risk_factors: str
    call_tier: str = "P2"
    call_required: bool = True
    tier_reason: str = ""
    clinical_risk_category: str = "Complex Medical / Organ Acuity"
    clinical_risk_category_code: str = "ACUTE_COMPLEX_MEDICAL"
    clinical_risk_category_rank: int = 2
    override_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def select_official_top_k_encounters(
    week_df: pd.DataFrame,
    k: int = 50,
) -> pd.DataFrame:
    """Official evaluation mode: rank encounters by calibrated risk_score (descending), top-K."""
    if len(week_df) == 0 or k <= 0:
        return week_df.iloc[0:0].copy()
    ordered = week_df.sort_values(
        by=["risk_score", "encounter_id"],
        ascending=[False, True],
        kind="mergesort",
    )
    return ordered.head(min(k, len(ordered))).copy()


def _format_observed_facts(rep: PatientIntelligenceRecord) -> str:
    cv = rep.cleaned_values
    meds = int(cv.get("n_discharge_medications", 0) or 0)
    p6 = int(cv.get("prior_admissions_6m", 0) or 0)
    fu = str(cv.get("followup_scheduled_clean", "UNKNOWN"))
    dx = str(cv.get("primary_dx_norm", "N/A"))
    return f"Dx {dx} | {meds} meds | {p6} prior admit(s) 6m | follow-up {fu}"


def build_operational_weekly_call_list(
    records: list[PatientIntelligenceRecord],
    discharge_week_start: str,
    capacity: int = 50,
    waitlist_size: int = 15,
    cfg: dict[str, Any] | None = None,
    forced_entity_ids: dict[str, str] | None = None,
    excluded_entity_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Operational care-coordination mode: select up to `capacity` unique patient entities for a week.

    - Deduplicates HIGH-confidence duplicate registrations into one outreach slot while preserving all
      source encounter_ids.
    - Enforces configurable per-nurse and per-pharmacist weekly patient limits without cross-role leakage.
    - Safely defers overflow or unavailable pharmacist/nurse tasks rather than overloading staff.
    """
    week_recs = [r for r in records if r.discharge_week_start == discharge_week_start]
    if not week_recs:
        return {
            "discharge_week_start": discharge_week_start,
            "capacity": capacity,
            "n_week_encounters": 0,
            "n_unique_entities": 0,
            "n_high_conf_duplicates_collapsed": 0,
            "selected": [],
            "waitlist": [],
            "tier_summary": {"P1": 0, "P2": 0, "P3": 0, "total_calls_required": 0, "calls_not_needed_p3": 0, "clinician_review_needed_p3": 0},
            "staff_workload": {"unique_patients_contacted": 0, "total_tasks": 0, "by_role": {}, "by_staff_slot": {}},
        }

    by_entity: dict[str, list[PatientIntelligenceRecord]] = {}
    for r in week_recs:
        ent = r.inferred_attributes["entity_patient_id"]
        by_entity.setdefault(ent, []).append(r)

    forced = forced_entity_ids or {}
    excluded = excluded_entity_ids or {}

    candidates: list[dict[str, Any]] = []
    for ent, grp in by_entity.items():
        if ent in excluded:
            continue
        grp_sorted = sorted(grp, key=lambda x: (-x.model_predictions["calibrated_risk_score"], x.encounter_id))
        rep = grp_sorted[0]
        candidates.append({
            "entity_patient_id": ent,
            "rep": rep,
            "all_encounters": [g.encounter_id for g in grp_sorted],
            "all_patients": sorted({g.patient_id for g in grp_sorted}),
            "risk": float(rep.model_predictions["calibrated_risk_score"]),
            "esc": bool(rep.safety["requires_clinician_escalation"]),
            "is_forced": ent in forced,
            "override_note": forced.get(ent),
        })

    candidates.sort(key=lambda c: (not c["is_forced"], -c["risk"], not c["esc"], c["entity_patient_id"]))

    staff_section = (cfg or {}).get("staff", {})
    enforce_limits = bool(staff_section.get("enforce_staff_workload_limits", True))
    roles_cfg = staff_section.get("roles", {})

    nurse_avail = bool(roles_cfg.get("nurse", {}).get("available", True))
    n_nurses = max(0, int(roles_cfg.get("nurse", {}).get("count", 2))) if nurse_avail else 0
    nurse_cap = max(1, int(roles_cfg.get("nurse", {}).get("max_weekly_patients", 22)))

    pharm_avail = bool(roles_cfg.get("pharmacist", {}).get("available", True))
    n_pharms = max(0, int(roles_cfg.get("pharmacist", {}).get("count", 1))) if pharm_avail else 0
    pharm_cap = max(1, int(roles_cfg.get("pharmacist", {}).get("max_weekly_patients", 15)))

    nurse_loads = {f"Nurse-{i}": 0 for i in range(1, n_nurses + 1)}
    pharm_loads = {f"Pharmacist-{i}": 0 for i in range(1, n_pharms + 1)}

    tier_cfg = (cfg or {}).get("prioritization", {}).get("priority_tiers", {})
    p1_share = float(tier_cfg.get("p1_share_of_capacity", 0.40))
    p1_min_prob = float(tier_cfg.get("p1_min_probability", 0.25))
    p1_include_esc = bool(tier_cfg.get("p1_include_escalations", True))

    selected_items = candidates[: max(0, capacity)]
    waitlist_items = candidates[max(0, capacity) : max(0, capacity) + max(0, waitlist_size)]
    p3_total_count = max(0, len(candidates) - len(selected_items))
    p3_review_count = sum(1 for item in candidates[len(selected_items) :] if item["esc"])
    p1_rank_cutoff = max(1, int(round(len(selected_items) * p1_share))) if selected_items else 0

    def _assign_entry(item: dict[str, Any], rank: int, track_load: bool) -> OperationalCallEntry:
        rep: PatientIntelligenceRecord = item["rep"]
        recs = rep.interventions
        prim = recs[0]
        secs = [x["category"] for x in recs[1:]]
        role = prim["responsible_role"]

        if track_load:
            is_p1 = (
                (rank <= p1_rank_cutoff)
                or (item["risk"] >= p1_min_prob)
                or (p1_include_esc and item["esc"])
            )
            call_tier = "P1" if is_p1 else "P2"
            call_required = True
            tier_reason = (
                "P1 Immediate Follow-Up Call (highest probability / clinical escalation trigger)"
                if is_p1
                else "P2 Scheduled Follow-Up Call (inside 50-call weekly operational budget)"
            )
        else:
            call_tier = "P3"
            call_required = False
            tier_reason = (
                "P3 Clinician Review Needed (safety flag present; outside weekly call capacity)"
                if item["esc"]
                else "P3 Standard Care (ranked outside weekly call capacity)"
            )

        if not call_required:
            slot = "P3-CLINICIAN-REVIEW" if item["esc"] else "P3-NO-CALL-STANDARD-CARE"
        elif role == "pharmacist":
            if not pharm_avail or n_pharms == 0:
                slot = "DEFERRED-PHARMACIST"
            else:
                best_slot = min(pharm_loads, key=lambda k: (pharm_loads[k], k))
                if track_load and enforce_limits and pharm_loads[best_slot] >= pharm_cap:
                    slot = "DEFERRED-PHARMACIST-CAPACITY"
                else:
                    slot = best_slot
                    if track_load:
                        pharm_loads[best_slot] += 1
        else:
            if not nurse_avail or n_nurses == 0:
                slot = "DEFERRED-NURSE"
            else:
                best_slot = min(nurse_loads, key=lambda k: (nurse_loads[k], k))
                if track_load and enforce_limits and nurse_loads[best_slot] >= nurse_cap:
                    slot = "DEFERRED-NURSE-CAPACITY"
                else:
                    slot = best_slot
                    if track_load:
                        nurse_loads[best_slot] += 1

        pos = rep.explanations["model_associated_risk_contributors"]["risk_increasing"]
        actionable = rep.explanations.get("actionable_call_list_summary")
        if actionable:
            driver_txt = str(actionable)
        else:
            feat_proxy = pd.Series(rep.cleaned_values)
            driver_txt = format_actionable_driver_summary(feat_proxy, pos)

        cat_meta = rep.explanations.get("clinical_risk_category") or rep.inferred_attributes.get("clinical_risk_category") or {}
        return OperationalCallEntry(
            rank=rank,
            entity_patient_id=item["entity_patient_id"],
            primary_encounter_id=rep.encounter_id,
            source_encounter_ids=item["all_encounters"],
            patient_ids=item["all_patients"],
            discharge_date=rep.discharge_date,
            discharge_week_start=rep.discharge_week_start,
            calibrated_risk_score=round(item["risk"], 4),
            duplicate_confidence=rep.inferred_attributes["duplicate_confidence"],
            requires_clinician_escalation=item["esc"],
            primary_intervention=prim["category"],
            secondary_interventions=secs,
            assigned_role=role,
            assigned_staff_slot=slot,
            review_status=(
                "Pending clinician review" if call_required or item["esc"] else "P3 Standard Care (No outreach call)"
            ),
            observed_clinical_facts=_format_observed_facts(rep),
            concise_risk_factors=driver_txt if len(driver_txt) <= 220 else (driver_txt[:217].rsplit(" ", 1)[0] + "..."),
            call_tier=call_tier,
            call_required=call_required,
            tier_reason=tier_reason,
            clinical_risk_category=str(cat_meta.get("category_label") or "Complex Medical / Organ Acuity"),
            clinical_risk_category_code=str(cat_meta.get("category_code") or "ACUTE_COMPLEX_MEDICAL"),
            clinical_risk_category_rank=int(cat_meta.get("category_rank") or 2),
            override_note=item["override_note"],
        )

    selected = [_assign_entry(it, idx + 1, track_load=True) for idx, it in enumerate(selected_items)]
    waitlist = [_assign_entry(it, idx + 1 + len(selected), track_load=False) for idx, it in enumerate(waitlist_items)]
    p1_count = sum(1 for s in selected if s.call_tier == "P1")
    p2_count = sum(1 for s in selected if s.call_tier == "P2")

    role_counts: dict[str, int] = {}
    slot_counts: dict[str, int] = {}
    total_tasks = 0
    deferred_count = 0
    for s in selected:
        role_counts[s.assigned_role] = role_counts.get(s.assigned_role, 0) + 1
        slot_counts[s.assigned_staff_slot] = slot_counts.get(s.assigned_staff_slot, 0) + 1
        total_tasks += 1 + len(s.secondary_interventions)
        if s.assigned_staff_slot.startswith("DEFERRED"):
            deferred_count += 1

    return {
        "discharge_week_start": discharge_week_start,
        "capacity": capacity,
        "n_week_encounters": len(week_recs),
        "n_unique_entities": len(by_entity),
        "n_high_conf_duplicates_collapsed": len(week_recs) - len(by_entity),
        "selected": [s.to_dict() for s in selected],
        "waitlist": [w.to_dict() for w in waitlist],
        "tier_summary": {
            "P1": p1_count,
            "P2": p2_count,
            "P3": p3_total_count,
            "total_calls_required": p1_count + p2_count,
            "calls_not_needed_p3": p3_total_count - p3_review_count,
            "clinician_review_needed_p3": p3_review_count,
            "p1_rule": f"Top {int(round(p1_share * 100))}% of weekly call budget, risk >= {p1_min_prob:.0%}, or clinical escalation",
            "p2_rule": "Remaining selected patients inside weekly outreach capacity",
            "p3_rule": "Lower relative risk outside weekly outreach capacity; safety-flagged patients still need clinician review",
        },
        "staff_workload": {
            "selected_for_outreach": len(selected),
            "patients_contacted_simulated": 0,
            "total_tasks_including_secondary": total_tasks,
            "by_role": role_counts,
            "by_staff_slot": slot_counts,
            "deferred_count": deferred_count,
            "pharmacist_available": pharm_avail,
            "nurse_available": nurse_avail,
            "per_staff_limits": {
                "enforce_staff_workload_limits": enforce_limits,
                "nurse_max_weekly_patients": nurse_cap,
                "pharmacist_max_weekly_patients": pharm_cap,
            },
        },
    }
