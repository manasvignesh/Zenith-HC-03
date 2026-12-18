"""One-page printable Monday Morning Call List generator (PDF + CSV)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

_REASON_REWRITES = (
    (r"Discharge disposition: LAMA / DAMA.*|Left against medical advice.*", "Left against advice"),
    (r"(\d+) prior admission\(s\) and (\d+) ED visit\(s\) in 12m", r"\1 admissions + \2 ED visits in 12m"),
    (r"No follow-up appointment scheduled", "No follow-up booked"),
    (r"Follow-up appointment status not recorded", "Follow-up not recorded"),
    (r"Primary diagnosis (\S+)", r"Dx \1"),
    (r"(\d+) medications", r"\1 meds"),
)


def compact_call_reasons(drivers: str, max_chars: int = 92) -> str:
    """Shorten model drivers for print, dropping repeats and whole reasons that do not fit."""
    reasons: list[str] = []
    for raw in drivers.split("; "):
        text = raw.strip()
        for pattern, replacement in _REASON_REWRITES:
            text = re.sub(f"^(?:{pattern})$", replacement, text)
        if text and text not in reasons:
            reasons.append(text)
    line = ""
    for reason in reasons:
        candidate = f"{line}; {reason}" if line else reason
        if len(candidate) <= max_chars:
            line = candidate
    return line or drivers[:max_chars]


def _staff_label(slot: str) -> str:
    if slot.startswith("DEFERRED-PHARMACIST"):
        return "Pharmacist (deferred)"
    if slot.startswith("DEFERRED-NURSE"):
        return "Nurse (deferred)"
    return slot


def export_monday_morning_call_list(
    call_list_result: dict[str, Any],
    out_csv: Path,
    out_pdf: Path,
    hospital_name: str = "Chandrapuri District Hospital",
    generated_at: str | None = None,
) -> tuple[Path, Path]:
    """Export operational Monday morning call list to CSV and a compact 1-page printable PDF."""
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    ts = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    wk = call_list_result["discharge_week_start"]
    cap = call_list_result["capacity"]
    selected = call_list_result["selected"]

    # 1. CSV export distinguishing observed recorded facts vs non-causal statistical risk drivers
    rows = []
    for s in selected:
        rows.append({
            "rank": s["rank"],
            "call_tier": s.get("call_tier", "P2"),
            "call_required": "YES" if s.get("call_required", True) else "NO",
            "encounter_id": s["primary_encounter_id"],
            "patient_id": ",".join(s["patient_ids"]),
            "entity_patient_id": s["entity_patient_id"],
            "discharge_date": s["discharge_date"],
            "calibrated_risk_score": s["calibrated_risk_score"],
            "escalation_flag": "YES" if s["requires_clinician_escalation"] else "NO",
            "primary_intervention": s["primary_intervention"],
            "assigned_staff": s["assigned_staff_slot"],
            "review_status": s["review_status"],
            "observed_clinical_facts": s.get("observed_clinical_facts", ""),
            "model_risk_drivers_non_causal": s["concise_risk_factors"],
            "concise_risk_factors": s["concise_risk_factors"],
            "tier_reason": s.get("tier_reason", ""),
            "duplicate_confidence": s["duplicate_confidence"],
        })
    df_csv = pd.DataFrame(rows)
    df_csv.to_csv(out_csv, index=False)

    # 2. Compact 1-page printable PDF (A4 landscape)
    fig = plt.figure(figsize=(11.69, 8.27), dpi=150)
    ax = fig.add_axes([0.02, 0.055, 0.96, 0.845])
    ax.axis("off")

    wl = call_list_result["staff_workload"]
    tsum = call_list_result.get("tier_summary", {})
    tier_txt = (
        f"P1={tsum.get('P1', 0)} | P2={tsum.get('P2', 0)} | Outside capacity={tsum.get('P3', 0)}"
        if tsum
        else ""
    )
    staff_counts = wl.get("by_staff_slot") or wl["by_role"]
    staff_txt = "   ".join(f"{_staff_label(slot)}: {count}" for slot, count in staff_counts.items())
    header = (
        f"{hospital_name} — Monday Morning Care-Coordination Call List\n"
        f"Discharge Week: {wk}   |   Calls: {len(selected)}/{cap} ({tier_txt})   |   Generated: {ts}\n"
        f"Staff: {staff_txt}"
    )
    fig.text(0.02, 0.975, header, fontsize=9.2, fontweight="bold", va="top")
    fig.text(
        0.02,
        0.015,
        "CLINICAL DECISION SUPPORT ONLY: Synthetic data. Model drivers are non-causal. See the CSV for recorded facts and full reasons. Clinician approval required.",
        fontsize=6.8,
        style="italic",
        color="#444444",
    )

    if len(df_csv) == 0:
        ax.text(0.5, 0.5, "No eligible discharges for this week.", ha="center", va="center", fontsize=11)
    else:
        table_data = []
        for _, r in df_csv.iterrows():
            table_data.append([
                str(r["rank"]),
                str(r["call_tier"]),
                str(r["encounter_id"]),
                str(r["patient_id"])[:13],
                f"{float(r['calibrated_risk_score']):.1%}",
                str(r["escalation_flag"]),
                str(r["primary_intervention"]),
                _staff_label(str(r["assigned_staff"])),
                compact_call_reasons(str(r["model_risk_drivers_non_causal"])),
            ])
        col_labels = [
            "#",
            "Tier",
            "Encounter",
            "Patient ID",
            "Risk",
            "Esc",
            "Primary Action",
            "Staff Slot",
            "Why Prioritized (Model Drivers, Non-Causal)",
        ]
        col_widths = [0.026, 0.032, 0.085, 0.095, 0.044, 0.030, 0.190, 0.115, 0.383]
        tbl = ax.table(
            cellText=table_data,
            colLabels=col_labels,
            colWidths=col_widths,
            loc="upper center",
            cellLoc="left",
        )
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(5.1)
        tbl.scale(1.0, 0.76)
        for (row_idx, _col_idx), cell in tbl.get_celld().items():
            cell.set_linewidth(0.3)
            if row_idx == 0:
                cell.set_facecolor("#1f4e78")
                cell.set_text_props(color="white", fontweight="bold")
            elif row_idx % 2 == 0:
                cell.set_facecolor("#f4f7fa")

    fig.savefig(out_pdf, format="pdf")
    plt.close(fig)
    return out_csv, out_pdf
