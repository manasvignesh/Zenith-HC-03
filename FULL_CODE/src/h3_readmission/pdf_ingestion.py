"""Adaptive, security-hardened medical PDF ingestion, table extraction, and 1-to-N batch grouping.

Uses pdfplumber (MIT, backed by pdfminer.six MIT) for layout-aware text and structured
table extraction, with pypdf (BSD-3-Clause) fallback and optional system Tesseract OCR.
Uploaded PDFs are treated strictly as untrusted data: embedded scripts/actions/directives
are detected and never executed, missing values are never fabricated, and multi-patient
documents are flagged before clinical linkage.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pdfplumber
from pypdf import PdfReader

from h3_readmission.icd10 import ABBREVIATION_TO_ICD10, ICD10Normalizer
from h3_readmission.onboarding import (
    ALL_TARGET_COLUMNS,
    MANDATORY_BULK_FIELDS,
    _normalize_followup,
    _normalize_sex,
    format_and_validate_upload,
)
from h3_readmission.pdf_categorizer import build_categorized_document_view

logger = logging.getLogger(__name__)

MAX_PDF_FILE_BYTES = 10 * 1024 * 1024
MAX_PDF_BATCH_BYTES = 25 * 1024 * 1024
MAX_MULTI_PATIENT_BATCH_BYTES = 50 * 1024 * 1024
MAX_PDF_FILES = 10
MAX_MULTI_PATIENT_FILES = 25
MAX_PDF_PAGES = 50

ALLOWED_DOCUMENT_TYPES = {
    "discharge_summary",
    "lab_report",
    "medication_record",
    "admission_discharge",
    "surgery_report",
    "diagnostic_report",
    "auto",
}

_DIRECTIVE_PATTERN = re.compile(
    r"(?:ignore\s+(?:all\s+)?previous\s+instructions|<script|javascript:|os\.system\(|subprocess\.|__import__\(|curl\s+http|;\s*drop\s+table)",
    re.IGNORECASE,
)
_ICD10_TOKEN_RE = re.compile(r"\b([A-TV-Z][0-9]{2}(?:\.[0-9A-TV-Z]{1,4})?)\b", re.IGNORECASE)
_ICD10_PAIR_RE = re.compile(
    r"\b([A-TV-Z][0-9]{2}(?:\.[0-9A-TV-Z]{1,4})?)\b\s*(?:[-–:\]]\s*([^\n\r;|]+))?",
    re.IGNORECASE,
)

# Canonical HC-03 department, payer, admission-type, and disposition normalizers
_DEPT_SYNONYMS: list[tuple[str, str]] = [
    (r"\b(?:cardiology|cardiac|coronary\s*care|ccu)\b", "Cardiology"),
    (r"\b(?:orthopaedics|orthopedics|ortho|bone\s*(?:&|and)\s*joint|trauma\s*ortho)\b", "Orthopaedics"),
    (r"\b(?:pulmonary\s*medicine|pulmonology|respiratory\s*medicine|chest\s*medicine)\b", "Pulmonary Medicine"),
    (r"\b(?:nephrology|renal\s*unit|dialysis\s*unit)\b", "Nephrology"),
    (r"\b(?:obstetrics\s*(?:&|and)?\s*gynaec(?:ology)?|obstetrics\s*(?:&|and)?\s*gynec(?:ology)?|obg|ob/gyn|maternity)\b", "Obstetrics & Gynaecology"),
    (r"\b(?:oncology(?:\s*\(day\s*care\))?|medical\s*oncology|cancer\s*care)\b", "Oncology (Day Care)"),
    (r"\b(?:general\s*surgery|surgical(?:\s*unit|\s*ward)?|surgery)\b", "General Surgery"),
    (r"\b(?:general\s*medicine|internal\s*medicine|medicine)\b", "General Medicine"),
]

_PAYER_SYNONYMS: list[tuple[str, str]] = [
    (r"\b(?:pm-?jay|ayushman\s*bharat|ab-?pmjay)\b", "PM-JAY (Ayushman Bharat)"),
    (r"\b(?:cghs|esis|echs)\b", "CGHS/ESIS"),
    (r"\b(?:employer|corporate)\b", "Employer/Corporate"),
    (r"\b(?:private\s*insurance|mediclaim|tpa|health\s*insurance|insured)\b", "Private insurance"),
    (r"\b(?:self[-\s]*pay|cash|out\s*of\s*pocket|uninsured)\b", "Self-pay"),
]

_ADMISSION_TYPE_SYNONYMS: list[tuple[str, str]] = [
    (r"\b(?:emergency|emerg|casualty|er\b|urgent)\b", "Emergency"),
    (r"\b(?:elective|planned|routine|scheduled)\b", "Elective"),
]

_DISPOSITION_SYNONYMS: list[tuple[str, str]] = [
    (r"\b(?:lama|dama|left\s+against\s+medical\s+advice|against\s+medical\s+advice)\b", "LAMA / DAMA (left against medical advice)"),
    (r"\b(?:transferred|referred\s+to|transfer\s+to\s+(?:higher|other))\b", "Transferred to other facility"),
    (r"\b(?:home\s*health|home\s*nursing|visiting\s*nurse)\b", "Home health"),
    (r"\b(?:home\s+with\s+self[-\s]*care|self[-\s]*care\s+advice)\b", "Home with self-care advice"),
    (r"\b(?:home|discharged\s+home|discharged\s+in\s+stable\s+condition)\b", "Home"),
]

# Phrase fallback when documents name diagnoses in prose without ICD-10 codes
_DX_PHRASE_FALLBACK: list[tuple[str, str]] = [
    (r"\b(?:congestive\s+heart\s+failure|congestive\s+cardiac\s+failure|decompensated\s+heart\s+failure)\b", "I50.0"),
    (r"\bheart\s+failure\b", "I50.9"),
    (r"\b(?:non-?st\s+elevation\s+myocardial\s+infarction|nstemi)\b", "I21.4"),
    (r"\b(?:st\s+elevation\s+myocardial\s+infarction|acute\s+myocardial\s+infarction|stemi|heart\s+attack)\b", "I21.9"),
    (r"\b(?:ischemic\s+heart\s+disease|ischaemic\s+heart\s+disease|coronary\s+artery\s+disease)\b", "I25.1"),
    (r"\b(?:atrial\s+fibrillation)\b", "I48.9"),
    (r"\b(?:type\s*2\s+diabetes(?:\s+mellitus)?|non-?insulin\s+dependent\s+diabetes)\b", "E11.9"),
    (r"\b(?:diabetic\s+ketoacidosis)\b", "E11.1"),
    (r"\b(?:diabetic\s+foot(?:\s+ulcer)?)\b", "E11.5"),
    (r"\b(?:essential\s+hypertension|systemic\s+hypertension)\b", "I10"),
    (r"\b(?:chronic\s+obstructive\s+pulmonary\s+disease(?:\s+with\s+(?:acute\s+)?exacerbation)?)\b", "J44.1"),
    (r"\b(?:community\s+acquired\s+pneumonia|lobar\s+pneumonia|pneumonia)\b", "J18.9"),
    (r"\b(?:bronchial\s+asthma)\b", "J45.9"),
    (r"\b(?:chronic\s+kidney\s+disease\s*(?:stage\s*3|iii))\b", "N18.3"),
    (r"\b(?:chronic\s+kidney\s+disease\s*(?:stage\s*4|iv))\b", "N18.4"),
    (r"\b(?:chronic\s+kidney\s+disease(?:\s*(?:stage\s*5|v))?|end\s*stage\s+renal)\b", "N18.5"),
    (r"\b(?:acute\s+kidney\s+injury|acute\s+renal\s+failure)\b", "N17.9"),
    (r"\b(?:fracture(?:\s+of)?\s+neck\s+of\s+femur|femoral\s+neck\s+fracture)\b", "S72.0"),
    (r"\b(?:intertrochanteric\s+fracture)\b", "S72.1"),
    (r"\b(?:shaft\s+of\s+femur\s+fracture)\b", "S72.3"),
    (r"\b(?:osteoarthritis(?:\s+of)?\s+knee)\b", "M17.1"),
    (r"\b(?:acute\s+cholecystitis)\b", "K81.0"),
    (r"\b(?:gallbladder\s+calcul(?:us|i)|cholelithiasis|gallstones)\b", "K80.2"),
    (r"\b(?:acute\s+appendicitis)\b", "K35.8"),
    (r"\b(?:inguinal\s+hernia)\b", "K40.9"),
    (r"\b(?:acute\s+pancreatitis)\b", "K85.9"),
    (r"\b(?:urinary\s+tract\s+infection)\b", "N39.0"),
    (r"\b(?:postpartum\s+ha?emorrhage)\b", "O72.1"),
    (r"\b(?:emergency\s+(?:lower\s+segment\s+)?caesarean|cesarean)\b", "O82.1"),
    (r"\b(?:dengue\s+fever)\b", "A97.0"),
    (r"\b(?:cerebrovascular\s+accident|ischa?emic\s+stroke)\b", "I63.9"),
    (r"\b(?:iron\s+deficiency\s+ana?emia)\b", "D50.9"),
]

_HEADER_ANCHOR_PATTERNS: list[str] = [
    r"Encounter\s*(?:ID|No\.?|Number)",
    r"IPD\s*(?:No\.?|Number|ID)",
    r"Visit\s*ID",
    r"Admission\s*ID",
    r"Case\s*ID",
    r"Patient\s*(?:ID|Name|Details|Age)",
    r"UHID",
    r"MRN",
    r"Admit(?:ted)?\s*(?:Date|On)",
    r"Admission\s*(?:Date|Type|Category)",
    r"Date\s*of\s*Admission",
    r"DOA",
    r"(?<!Last\s)Discharge\s*(?:Date|Disposition|Status|Summary|Medications|Instructions)?",
    r"Discharged\s*(?:Date|On|To)",
    r"Date\s*of\s*Discharge",
    r"DOD",
    r"Length\s*of\s*Stay(?:\s*\(days\))?",
    r"LOS(?:\s*days)?",
    r"Age(?:\s*/\s*Sex|\s*(?:&|and)\s*Gender)?",
    r"Sex",
    r"Gender",
    r"Demographics",
    r"Payer(?:\s*(?:Type|Scheme))?",
    r"Insurance(?:\s*Scheme)?",
    r"Scheme",
    r"Entry\s*Mode",
    r"Department",
    r"Specialty",
    r"Clinical\s*Unit",
    r"Unit",
    r"Service",
    r"Ward",
    r"Primary\s*Dx(?:\s*Code)?",
    r"Primary\s*Diagnos(?:is|tic)",
    r"Principal\s*Diagnosis",
    r"Final\s*Diagnos(?:is|es)",
    r"Secondary\s*Diagnos(?:is|es)(?:\s*Codes)?",
    r"Associated\s*Conditions",
    r"Comorbidities",
    r"Procedures?(?:\s*Performed)?",
    r"Operation(?:\s*(?:Date|Performed|Note))?",
    r"Surger(?:y|ies)\s*(?:Performed)?",
    r"Post[-\s]*Operative\s*(?:Course|Observations?|Notes?)?",
    r"Prior\s*Admissions?(?:\s*\(?(?:6m|12m)\)?)?",
    r"Admissions?\s*(?:in\s*)?(?:Last|Past)\s*(?:6|12)\s*Months?",
    r"Prior\s*ED\s*Visits?(?:\s*\(?12m\)?)?",
    r"(?:Prior\s*)?ED\s*Visits?\s*(?:in\s*)?(?:Last|Past)\s*12\s*Months?",
    r"Days\s*Since\s*Last\s*Discharge",
    r"(?:Number\s*of\s*)?Discharge\s*Medications(?:\s*Count)?",
    r"Active\s*Meds\s*Listed",
    r"Follow[\s-]*up(?:\s*(?:Scheduled|Appointment|Status|Plan|Advice|Clinic|Instructions))?",
    r"Ha?emoglobin",
    r"Hgb",
    r"(?:Serum\s*|Sr\.?\s*)?Creatinine",
    r"(?:Serum\s*|Sr\.?\s*)?Sodium",
    r"(?:Serum\s*|Sr\.?\s*)?Potassium",
    r"(?:Serum\s*|Sr\.?\s*)?Albumin",
    r"HbA1c",
    r"Total\s*(?:WBC|Leukocyte\s*Count|Leucocyte\s*Count)",
    r"WBC(?:\s*Count)?",
    r"TLC",
]

_STOP_LOOKAHEAD = "|".join(_HEADER_ANCHOR_PATTERNS)

_LAB_SPECS: list[tuple[str, str, str, str]] = [
    ("hb_g_dl", "Hemoglobin", r"(?:Ha?emoglobin(?:\s*\(Hb\))?|Hb|Hgb)", "g/dL"),
    ("creatinine_mg_dl", "Serum Creatinine", r"(?:Serum\s*Creatinine|Sr\.?\s*Creatinine|Creatinine|SCr|Cr)", "mg/dL"),
    ("sodium_mmol_l", "Serum Sodium", r"(?:Serum\s*Sodium|Sr\.?\s*Sodium|Sodium|Na\+?)", "mmol/L"),
    ("potassium_mmol_l", "Serum Potassium", r"(?:Serum\s*Potassium|Sr\.?\s*Potassium|Potassium|K\+?)", "mmol/L"),
    ("albumin_g_dl", "Serum Albumin", r"(?:Serum\s*Albumin|Sr\.?\s*Albumin|Albumin|Alb)", "g/dL"),
    ("hba1c_pct", "HbA1c", r"(?:HbA1c(?:\s*\(IFCC\)|\s*\(NGSP\))?|Glycated\s*Ha?emoglobin|A1c)", "%"),
    ("wbc_10e9_l", "Total WBC", r"(?:Total\s*(?:Leukocyte|Leucocyte)\s*Count|Total\s*WBC(?:\s*Count)?|WBC\s*Count|WBC|White\s*Blood\s*Cells|TLC)", "10^9/L"),
]


@dataclass(frozen=True)
class FieldCandidate:
    field: str
    value: Any
    unit: str | None
    raw_value: str
    raw_unit: str | None
    document_id: str
    filename: str
    page_number: int
    snippet: str
    method: str = "key_value"
    status: str = "EXTRACTED"

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "unit": self.unit,
            "raw_value": self.raw_value,
            "raw_unit": self.raw_unit,
            "document_id": self.document_id,
            "filename": self.filename,
            "page_number": self.page_number,
            "snippet": self.snippet,
            "method": self.method,
            "status": self.status,
        }


def _sanitize_pdf_text(text: str) -> tuple[str, bool]:
    """Remove control characters and detect directive-like payloads without executing them."""
    has_directive = bool(_DIRECTIVE_PATTERN.search(text))
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    return cleaned, has_directive


def _inspect_pdf_active_content(reader: PdfReader) -> list[str]:
    """Detect active/executable PDF objects (JavaScript/Launch/SubmitForm) without executing them."""
    warnings: list[str] = []
    try:
        root = reader.trailer.get("/Root", {})
        if hasattr(root, "get_object"):
            root = root.get_object()
        if isinstance(root, dict):
            if "/OpenAction" in root or "/AA" in root:
                warnings.append("Document contains OpenAction/Additional-Actions metadata; disabled safely.")
            names = root.get("/Names", {})
            if hasattr(names, "get_object"):
                names = names.get_object()
            if isinstance(names, dict) and "/JavaScript" in names:
                warnings.append("Document contains embedded JavaScript names dictionary; stripped safely.")
    except Exception:
        pass
    return warnings


def _parse_clinical_date(raw: Any) -> tuple[str | None, bool]:
    """Parse common hospital date formats into ISO YYYY-MM-DD; returns (iso_date, is_ambiguous_slash)."""
    if raw is None:
        return None, False
    s = re.sub(r"\s+", " ", str(raw)).strip()
    if not s:
        return None, False
    # Strip trailing time component if attached (e.g. "14/11/2025 10:30 AM" or "2025-11-14T08:00")
    s = re.sub(r"(?:T|\s+)\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?(?:\s*(?:IST|UTC|Z))?$", "", s, flags=re.IGNORECASE).strip()
    # Remove ordinal suffixes ("14th Nov 2025" -> "14 Nov 2025")
    s = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", s, flags=re.IGNORECASE)
    s = s.rstrip(".,;")

    iso_m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s)
    if iso_m:
        try:
            return date(int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3))).isoformat(), False
        except ValueError:
            return None, False

    slash_m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})$", s)
    if slash_m:
        a, b, y = int(slash_m.group(1)), int(slash_m.group(2)), int(slash_m.group(3))
        if y < 100:
            y += 2000
        # Prefer DD/MM/YYYY (Indian hospital standard); fall back to MM/DD/YYYY only if b > 12
        if a > 12:
            try:
                return date(y, b, a).isoformat(), False
            except ValueError:
                return None, False
        if b > 12:
            try:
                return date(y, a, b).isoformat(), False
            except ValueError:
                return None, False
        try:
            return date(y, b, a).isoformat(), False
        except ValueError:
            return None, False

    for fmt in ("%d %b %Y", "%d-%b-%Y", "%d %B %Y", "%d-%B-%Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat(), False
        except ValueError:
            continue
    return None, False


def _match_synonym(raw: str, rules: list[tuple[str, str]]) -> str:
    txt = re.sub(r"\s+", " ", raw).strip()
    for pat, canon in rules:
        if re.search(pat, txt, re.IGNORECASE):
            return canon
    return txt


def _map_diagnosis_text(
    raw_text: str,
    normalizer: ICD10Normalizer | None,
) -> tuple[str | None, str | None, str]:
    """Return (icd10_code, description, status) where status is EXTRACTED or MAPPED_REVIEW."""
    cleaned = re.sub(r"\s+", " ", raw_text).strip(" .;-")
    if not cleaned:
        return None, None, "MISSING"

    pair = _ICD10_PAIR_RE.search(cleaned)
    if pair:
        code = pair.group(1).upper()
        desc = pair.group(2).strip(" .;-") if pair.group(2) else None
        if not desc:
            prefix_part = cleaned[: pair.start()].strip(" (-:;,")
            desc = prefix_part or None
        return code, desc, "EXTRACTED"

    # Match against clinical phrase table or official icd10_reference descriptions
    for pat, canon in _DX_PHRASE_FALLBACK:
        if re.search(pat, cleaned, re.IGNORECASE):
            return canon, cleaned, "MAPPED_REVIEW"

    upper = cleaned.upper()
    if upper in ABBREVIATION_TO_ICD10:
        return ABBREVIATION_TO_ICD10[upper], cleaned, "MAPPED_REVIEW"

    if normalizer is not None:
        low = cleaned.lower()
        if low in normalizer.desc_to_code:
            return normalizer.desc_to_code[low], cleaned, "MAPPED_REVIEW"
        # Token overlap against official ICD-10 reference descriptions (>=3 significant tokens match)
        tokens = {t for t in re.findall(r"[a-z0-9]{3,}", low) if t not in {"with", "without", "acute", "unspecified", "other"}}
        if len(tokens) >= 2:
            best_code: str | None = None
            best_score = 0.0
            for desc_str, code in normalizer.desc_to_code.items():
                dtoks = {t for t in re.findall(r"[a-z0-9]{3,}", desc_str) if t not in {"with", "without", "acute", "unspecified", "other"}}
                if not dtoks:
                    continue
                inter = len(tokens & dtoks)
                score = inter / max(len(tokens), len(dtoks))
                if inter >= 2 and score > best_score and score >= 0.6:
                    best_score = score
                    best_code = code
            if best_code:
                return best_code, cleaned, "MAPPED_REVIEW"

    return None, cleaned, "MISSING"


def _convert_lab_value(field: str, num: float, unit_raw: str | None) -> tuple[float | None, str, str | None]:
    """Normalize supported clinical lab units cleanly; return (value, target_unit, warning_or_none)."""
    if num < 0:
        return None, "", f"Negative value {num} ignored for {field}."
    u = (unit_raw or "").strip().lower().replace("µ", "u").replace("μ", "u").replace(" ", "")

    if field == "hb_g_dl":
        if u in ("g/l", "gm/l"):
            return round(num / 10.0, 2), "g/dL", None
        if u in ("mmol/l",):
            return round(num * 1.611, 2), "g/dL", None
        if not u and num > 30.0:
            return round(num / 10.0, 2), "g/dL", "Hb >30 without unit normalized as g/L -> g/dL."
        if u and u not in ("g/dl", "gm/dl", "g%", "grams/dl"):
            return None, "g/dL", f"Unsupported Hemoglobin unit '{unit_raw}' rejected."
        return round(num, 2), "g/dL", None

    if field == "creatinine_mg_dl":
        if u in ("umol/l", "mcmol/l", "micromol/l"):
            return round(num / 88.4, 2), "mg/dL", None
        if not u and num > 35.0:
            return round(num / 88.4, 2), "mg/dL", "Creatinine >35 without unit normalized as umol/L -> mg/dL."
        if not u and 20.0 < num <= 35.0:
            return None, "mg/dL", f"Ambiguous unlabelled creatinine {num}; specify mg/dL or umol/L."
        if u and u not in ("mg/dl", "mg%"):
            return None, "mg/dL", f"Unsupported Creatinine unit '{unit_raw}' rejected."
        return round(num, 2), "mg/dL", None

    if field == "sodium_mmol_l":
        if u and u not in ("mmol/l", "meq/l", "meq"):
            return None, "mmol/L", f"Unsupported Sodium unit '{unit_raw}' rejected."
        val = num * 10.0 if (not u and num < 25.0) else num
        return round(val, 1), "mmol/L", None

    if field == "potassium_mmol_l":
        if u and u not in ("mmol/l", "meq/l", "meq"):
            return None, "mmol/L", f"Unsupported Potassium unit '{unit_raw}' rejected."
        val = num / 10.0 if (not u and num > 15.0) else num
        return round(val, 2), "mmol/L", None

    if field == "albumin_g_dl":
        if u in ("g/l", "gm/l"):
            return round(num / 10.0, 2), "g/dL", None
        if not u and num > 15.0:
            return round(num / 10.0, 2), "g/dL", None
        if u and u not in ("g/dl", "gm/dl"):
            return None, "g/dL", f"Unsupported Albumin unit '{unit_raw}' rejected."
        return round(num, 2), "g/dL", None

    if field == "hba1c_pct":
        if u in ("mmol/mol", "ifcc"):
            return round((num / 10.929) + 2.15, 2), "%", None
        if not u and num > 25.0:
            return round((num / 10.929) + 2.15, 2), "%", "HbA1c >25 normalized from IFCC mmol/mol to NGSP %."
        if u and u not in ("%", "pct", "percent", "ngsp", "ngsp%"):
            return None, "%", f"Unsupported HbA1c unit '{unit_raw}' rejected."
        return round(num, 2), "%", None

    if field == "wbc_10e9_l":
        if u in ("/ul", "cells/ul", "/mm3", "cmm", "/cumm", "cells/cumm", "cells/mm3"):
            return round(num / 1000.0, 2), "10^9/L", None
        if not u and num > 200.0:
            return round(num / 1000.0, 2), "10^9/L", None
        if u and u not in ("10^9/l", "x10^9/l", "10*9/l", "10^3/ul", "x10^3/ul", "k/ul", "10^3/mm3", "thous/ul"):
            return None, "10^9/L", f"Unsupported WBC unit '{unit_raw}' rejected."
        return round(num, 2), "10^9/L", None

    return num, unit_raw or "", None


def _split_inline_segments(line: str) -> list[str]:
    """Split multi-column header lines at 3+ spaces, pipes, or known clinical field boundaries."""
    parts: list[str] = []
    # Split on pipes or wide whitespace columns first
    for chunk in re.split(r"\s*\|\s*|\s{3,}", line):
        c = chunk.strip()
        if not c:
            continue
        # Further split when another Header: boundary occurs mid-line (require ':', never '-')
        subparts = re.split(rf"\s+(?=(?:{_STOP_LOOKAHEAD})\s*:)", c, flags=re.IGNORECASE)
        for sp in subparts:
            if sp.strip():
                parts.append(sp.strip())
    return parts


def _try_ocr_page(page: Any) -> str:
    """Optional OCR fallback if system tesseract binary + pytesseract are available."""
    if not shutil.which("tesseract"):
        return ""
    try:
        import pytesseract  # type: ignore[import-not-found]
    except ImportError:
        return ""
    try:
        img = page.to_image(resolution=200).original
        return pytesseract.image_to_string(img) or ""
    except Exception:
        return ""


def _read_pdf_pages(raw_bytes: bytes, filename: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Extract per-page text, tables, active-content security warnings, and text-layer metrics."""
    warnings: list[str] = []
    try:
        pypdf_reader = PdfReader(io.BytesIO(raw_bytes))
        if pypdf_reader.is_encrypted:
            raise ValueError(f"'{filename}' is password-encrypted; supply an unencrypted synthetic PDF.")
        n_pages = len(pypdf_reader.pages)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Unable to parse PDF '{filename}': {exc}") from exc

    if n_pages == 0 or n_pages > MAX_PDF_PAGES:
        raise ValueError(f"'{filename}' must contain between 1 and {MAX_PDF_PAGES} pages.")

    warnings.extend(_inspect_pdf_active_content(pypdf_reader))
    pages_out: list[dict[str, Any]] = []

    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as plum:
            for idx, ppage in enumerate(plum.pages, start=1):
                txt_layout = ppage.extract_text(layout=True) or ""
                txt_plain = ppage.extract_text(layout=False) or ""
                raw_txt = txt_layout if len(txt_layout.strip()) >= len(txt_plain.strip()) else txt_plain
                if not raw_txt.strip():
                    raw_txt = (pypdf_reader.pages[idx - 1].extract_text() or "")

                ocr_used = False
                if len(raw_txt.strip()) < 20:
                    ocr_txt = _try_ocr_page(ppage)
                    if len(ocr_txt.strip()) >= 20:
                        raw_txt = ocr_txt
                        ocr_used = True

                san_layout, dir_a = _sanitize_pdf_text(raw_txt)
                san_plain, dir_b = _sanitize_pdf_text(txt_plain or raw_txt)
                if dir_a or dir_b:
                    warnings.append(f"Page {idx}: Ignored directive-like text safely during factual extraction.")

                raw_tables = ppage.extract_tables() or []
                clean_tables: list[list[list[str]]] = []
                for tbl in raw_tables:
                    rows_cleaned: list[list[str]] = []
                    for row in tbl:
                        if not row:
                            continue
                        cells = [re.sub(r"\s+", " ", str(cell or "")).strip() for cell in row]
                        if any(cells):
                            rows_cleaned.append(cells)
                    if rows_cleaned:
                        clean_tables.append(rows_cleaned)

                pages_out.append(
                    {
                        "page_number": idx,
                        "text_layout": san_layout,
                        "text_plain": san_plain,
                        "tables": clean_tables,
                        "ocr_used": ocr_used,
                    }
                )
    except Exception:
        # Clean fallback to pypdf page-by-page text if pdfplumber encounters an unusual stream
        pages_out = []
        for idx, page in enumerate(pypdf_reader.pages, start=1):
            raw_txt = page.extract_text() or ""
            sanitized, has_dir = _sanitize_pdf_text(raw_txt)
            if has_dir:
                warnings.append(f"Page {idx}: Ignored directive-like text safely during factual extraction.")
            pages_out.append(
                {
                    "page_number": idx,
                    "text_layout": sanitized,
                    "text_plain": sanitized,
                    "tables": [],
                    "ocr_used": False,
                }
            )

    return pages_out, list(dict.fromkeys(warnings))


def _guess_document_type(filename: str, text: str) -> str:
    combo = f"{filename} {text[:1500]}".lower()
    if any(k in combo for k in ("operative note", "operation report", "surgical report", "post-op", "postoperative", "orthopaedic", "arthroplasty", "cholecystectomy")):
        return "surgery_report"
    if any(k in combo for k in ("laboratory report", "pathology", "haematology", "hematology", "biochemistry", "lab report", "lab sheet")):
        return "lab_report"
    if any(k in combo for k in ("medication", "prescription", "rx ", "pharmacy")):
        return "medication_record"
    if any(k in combo for k in ("diagnostic report", "echocardiography", "radiology", "imaging")):
        return "diagnostic_report"
    if any(k in combo for k in ("admission", "discharge summary", "inpatient summary")):
        return "discharge_summary"
    return "discharge_summary"


def _extract_from_tables(
    *,
    tables: list[list[list[str]]],
    document_id: str,
    filename: str,
    page_number: int,
    normalizer: ICD10Normalizer | None,
    add_fn: Any,
    details: dict[str, Any],
    warnings: list[str],
) -> None:
    """Extract clinical parameters, labs, dates, and medications from pdfplumber tables."""
    for tbl in tables:
        header_row = [c.lower() for c in tbl[0]] if tbl else []
        # Identify multi-column medication table headers
        is_med_table = any("drug" in h or "medication" in h or "medicine" in h for h in header_row)
        med_rows = 0
        for r_idx, row in enumerate(tbl):
            joined_row = " | ".join(c for c in row if c)
            if is_med_table and r_idx > 0 and row[0] and not re.match(r"^(?:total|notes|signature)\b", row[0], re.IGNORECASE):
                med_rows += 1
                details["medications_extracted"].append(
                    {
                        "name": row[0],
                        "instructions": " · ".join(c for c in row[1:] if c),
                        "source_filename": filename,
                        "page_number": page_number,
                    }
                )
                continue

            # Lab row check: [Test Name, Numeric Value, Optional Unit, Optional Ref Range / Date]
            if len(row) >= 2:
                col0 = row[0]
                for field_name, test_label, pat, _ in _LAB_SPECS:
                    if re.search(rf"\b{pat}\b", col0, re.IGNORECASE):
                        # Inspect remaining columns for numeric result + unit + measurement date
                        val_match = None
                        unit_cand: str | None = None
                        date_cand: str | None = None
                        for cell in row[1:]:
                            if not cell:
                                continue
                            if date_cand is None:
                                dt, _ = _parse_clinical_date(cell)
                                if dt:
                                    date_cand = dt
                                    continue
                            if val_match is None:
                                m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z0-9%/^*µμ]+)?", cell)
                                if m and not re.match(r"^[0-9.]+\s*[-–]\s*[0-9.]+$", cell.strip()):
                                    val_match = m
                                    unit_cand = m.group(2)
                                    continue
                            elif unit_cand is None and re.match(r"^[A-Za-z0-9%/^*µμ]+$", cell.strip()):
                                unit_cand = cell.strip()
                        if val_match:
                            raw_num = float(val_match.group(1))
                            norm_v, norm_u, u_warn = _convert_lab_value(field_name, raw_num, unit_cand)
                            if u_warn:
                                warnings.append(f"{filename} p.{page_number}: {u_warn}")
                            if norm_v is not None:
                                add_fn(field_name, norm_v, norm_u, val_match.group(1), unit_cand, joined_row, method="table_cell")
                                details["lab_observations"].append(
                                    {
                                        "test": test_label,
                                        "field": field_name,
                                        "value": norm_v,
                                        "unit": norm_u,
                                        "raw_value": val_match.group(1),
                                        "raw_unit": unit_cand,
                                        "measurement_date": date_cand,
                                        "source_filename": filename,
                                        "page_number": page_number,
                                    }
                                )
                        break

            # 2-column or 4-column key-value pairs inside table cells
            if len(row) >= 2:
                pairs: list[tuple[str, str]] = []
                if len(row) == 2:
                    pairs.append((row[0], row[1]))
                elif len(row) >= 4 and len(row) % 2 == 0:
                    for i in range(0, len(row), 2):
                        if row[i] and row[i + 1]:
                            pairs.append((row[i], row[i + 1]))
                for k_txt, v_txt in pairs:
                    if not k_txt or not v_txt:
                        continue
                    _extract_line_kv(
                        f"{k_txt}: {v_txt}",
                        document_id=document_id,
                        filename=filename,
                        page_number=page_number,
                        normalizer=normalizer,
                        add_fn=add_fn,
                        details=details,
                        warnings=warnings,
                        method="table_cell",
                    )
        if med_rows > 0:
            add_fn(
                "n_discharge_medications",
                med_rows,
                "count",
                f"{med_rows} table rows",
                "count",
                f"Counted {med_rows} rows in medication table",
                method="table_cell",
            )


def _extract_line_kv(
    segment: str,
    *,
    document_id: str,
    filename: str,
    page_number: int,
    normalizer: ICD10Normalizer | None,
    add_fn: Any,
    details: dict[str, Any],
    warnings: list[str],
    method: str = "key_value",
) -> None:
    """Match a single key-value or clinical metric segment into typed candidates."""
    m = re.match(
        r"^(?:Encounter\s*(?:ID|No\.?|Number)|IPD\s*(?:No\.?|Number|ID)|Visit\s*ID|Admission\s*ID|Case\s*ID)\s*[:=#]\s*([A-Za-z0-9._-]+)",
        segment,
        re.IGNORECASE,
    )
    if m:
        add_fn("encounter_id", m.group(1).strip(), None, m.group(1), None, segment, method=method)
        return

    m = re.match(
        r"^(?:Patient\s*ID|UHID|MRN|Medical\s*Record\s*(?:No\.?|Number))\s*[:=#]\s*([A-Za-z0-9._-]+)",
        segment,
        re.IGNORECASE,
    )
    if m:
        add_fn("patient_id", m.group(1).strip(), None, m.group(1), None, segment, method=method)
        return

    m = re.match(
        r"^(?:Admit(?:ted)?\s*(?:Date|On)|Admission\s*Date|Date\s*of\s*Admission|DOA)\s*[:#-]\s*(.+)$",
        segment,
        re.IGNORECASE,
    )
    if m:
        norm, amb = _parse_clinical_date(m.group(1).strip())
        if norm:
            add_fn("admit_date", norm, "ISO-8601", m.group(1).strip(), None, segment, method=method)
        elif amb:
            warnings.append(f"{filename} p.{page_number}: Ambiguous admit date '{m.group(1).strip()}'.")
        return

    m = re.match(
        r"^(?:Discharge\s*Date|Discharged\s*(?:Date|On)|Date\s*of\s*Discharge|DOD)\s*[:#-]\s*(.+)$",
        segment,
        re.IGNORECASE,
    )
    if m:
        norm, _ = _parse_clinical_date(m.group(1).strip())
        if norm:
            add_fn("discharge_date", norm, "ISO-8601", m.group(1).strip(), None, segment, method=method)
        return

    # Combined Age / Sex line ("Age / Sex: 68 Yrs / Male" or "Age/Sex: 54F")
    m = re.match(r"^(?:Age\s*/\s*Sex|Age\s*(?:&|and)\s*Gender|Demographics)\s*[:#-]\s*(\d{1,3})\s*(?:y|yr|yrs|years)?\s*[/,\s]+\s*([A-Za-z-]+)", segment, re.IGNORECASE)
    if m:
        age_n = int(m.group(1))
        if 18 <= age_n <= 120:
            add_fn("age", age_n, "years", m.group(1), "years", segment, method=method)
        sx = _normalize_sex(m.group(2))
        if sx in ("M", "F", "Other"):
            add_fn("sex", sx, None, m.group(2), None, segment, method=method)
        return

    m = re.match(r"^(?:Patient\s*Details\s*[:=#-]?\s*)?Age\s*(?:[:=#-]\s*|\s+)(\d{1,3})\b", segment, re.IGNORECASE)
    if m:
        age_n = int(m.group(1))
        if 18 <= age_n <= 120:
            add_fn("age", age_n, "years", m.group(1), "years", segment, method=method)
        return

    m = re.match(r"^(?:Sex|Gender)\s*[:=#-]\s*([A-Za-z-]+)", segment, re.IGNORECASE)
    if m:
        sx = _normalize_sex(m.group(1))
        if sx in ("M", "F", "Other"):
            add_fn("sex", sx, None, m.group(1), None, segment, method=method)
        return

    m = re.match(r"^(?:Payer(?:\s*(?:Type|Scheme))?|Insurance(?:\s*Scheme)?|Scheme|Payment\s*Mode)\s*[:=#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        raw_p = m.group(1).strip()
        add_fn("payer_type", _match_synonym(raw_p, _PAYER_SYNONYMS), None, raw_p, None, segment, method=method)
        return

    m = re.match(r"^(?:Admission\s*(?:Type|Category)|Entry\s*Mode)\s*[:=#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        raw_a = m.group(1).strip()
        add_fn("admission_type", _match_synonym(raw_a, _ADMISSION_TYPE_SYNONYMS), None, raw_a, None, segment, method=method)
        return

    m = re.match(r"^(?:Department|Specialty|Clinical\s*Unit|Unit|Service|Ward)\s*[:=#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        raw_d = m.group(1).strip()
        if raw_d.lower() not in {"date", "sample date", "measurement date", "reference interval", "reference range", "units", "unit", "result", "value", "status"}:
            add_fn("department", _match_synonym(raw_d, _DEPT_SYNONYMS), None, raw_d, None, segment, method=method)
        return

    m = re.match(r"^(?:Length\s*of\s*Stay(?:\s*\(days\))?|LOS(?:\s*days)?|Stay\s*Duration)\s*[:#-]\s*(\d+)\b", segment, re.IGNORECASE)
    if m:
        add_fn("length_of_stay_days", max(1, int(m.group(1))), "days", m.group(1), "days", segment, method=method)
        return

    m = re.match(r"^(?:Discharge\s*(?:Disposition|Status)|Disposition|Discharged\s*To)\s*[:#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        raw_disp = m.group(1).strip()
        add_fn("discharge_disposition", _match_synonym(raw_disp, _DISPOSITION_SYNONYMS), None, raw_disp, None, segment, method=method)
        return

    m = re.match(r"^(?:Primary\s*(?:Diagnosis|Dx)(?:\s*Code)?|Final\s*Diagnosis|Principal\s*Diagnosis)\s*[:#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        code, desc, dx_status = _map_diagnosis_text(m.group(1), normalizer)
        if code:
            add_fn("primary_dx_code", code, "ICD-10", m.group(1).strip(), None, segment, method=method, status=dx_status)
        if desc:
            add_fn("primary_dx_desc", desc, None, desc, None, segment, method=method)
        return

    m = re.match(r"^(?:Secondary\s*Diagnos(?:is|es)(?:\s*Codes)?|Secondary\s*Dx(?:\s*Codes)?|Comorbidities|Associated\s*Conditions)\s*[:#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        raw_sec = m.group(1).strip()
        if not re.match(r"^(?:none|nil|no\s+comorbidities|n/?a)$", raw_sec, re.IGNORECASE):
            codes = [c.upper() for c in _ICD10_TOKEN_RE.findall(raw_sec)]
            for chunk in re.split(r"[;,]+", raw_sec):
                c_part = chunk.strip()
                if not c_part:
                    continue
                if c_part not in details["secondary_dx_descriptions"]:
                    details["secondary_dx_descriptions"].append(c_part)
                if not _ICD10_TOKEN_RE.search(c_part):
                    mapped_c, _, _ = _map_diagnosis_text(c_part, normalizer)
                    if mapped_c and mapped_c not in codes:
                        codes.append(mapped_c)
            if codes:
                dedup = list(dict.fromkeys(codes))
                add_fn("secondary_dx_codes", ",".join(dedup), "ICD-10", raw_sec, None, segment, method=method)
                add_fn("n_secondary_dx", len(dedup), "count", str(len(dedup)), "count", segment, method=method)
        return

    m = re.match(r"^(?:Procedures?(?:\s*Performed)?|Inpatient\s*Procedures?|Operation(?:\s*Performed)?|Surger(?:y|ies)\s*(?:Performed)?|Procedure\s*Details?)\s*[:#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        proc = m.group(1).strip()
        if not re.match(r"^(?:none|nil|n/?a)$", proc, re.IGNORECASE):
            add_fn("procedures", proc, None, proc, None, segment, method=method)
            details["procedure_details"] = proc
        return

    m = re.match(r"^(?:Operation\s*Date|Date\s*of\s*Surgery|Surgery\s*Date)\s*[:#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        op_dt, _ = _parse_clinical_date(m.group(1).strip())
        details["operation_date"] = op_dt or m.group(1).strip()
        return

    m = re.match(r"^(?:Prior\s*Admissions?\s*\(?6m\)?|Admissions?\s*(?:in\s*)?(?:Last|Past)\s*6\s*Months?)\s*[:#-]\s*(\d+)\b", segment, re.IGNORECASE)
    if m:
        add_fn("prior_admissions_6m", int(m.group(1)), "count", m.group(1), "count", segment, method=method)
        return

    m = re.match(r"^(?:Prior\s*Admissions?\s*\(?12m\)?|Admissions?\s*(?:in\s*)?(?:Last|Past)\s*12\s*Months?)\s*[:#-]\s*(\d+)\b", segment, re.IGNORECASE)
    if m:
        add_fn("prior_admissions_12m", int(m.group(1)), "count", m.group(1), "count", segment, method=method)
        return

    m = re.match(r"^(?:Prior\s*ED\s*Visits?\s*\(?12m\)?|(?:Prior\s*)?ED\s*Visits?\s*(?:in\s*)?(?:Last|Past)\s*12\s*Months?|Emergency\s*Visits?\s*\(?12m\)?)\s*[:=#-]\s*(\d+)\b", segment, re.IGNORECASE)
    if m:
        add_fn("prior_ed_visits_12m", int(m.group(1)), "count", m.group(1), "count", segment, method=method)
        return

    m = re.match(r"^(?:Days\s*Since\s*Last\s*Discharge)\s*[:=#-]\s*(\d+)\b", segment, re.IGNORECASE)
    if m:
        add_fn("days_since_last_discharge", float(m.group(1)), "days", m.group(1), "days", segment, method=method)
        return

    m = re.match(r"^(?:(?:Number\s*of\s*)?Discharge\s*Medications(?:\s*Count)?|Medications?\s*Count|Active\s*Meds\s*Listed|Total\s*Medications?)\s*[:=#-]\s*(\d+)\b", segment, re.IGNORECASE)
    if m:
        add_fn("n_discharge_medications", int(m.group(1)), "count", m.group(1), "count", segment, method=method)
        return

    m = re.match(r"^(?:Follow[\s-]*up\s*(?:Scheduled|Appointment|Status|Plan|Advice|Clinic)?)\s*[:=#-]\s*(.+)$", segment, re.IGNORECASE)
    if m:
        raw_f = m.group(1).strip()
        fup = _normalize_followup(raw_f)
        if not (isinstance(fup, str) and fup in ("Y", "N")):
            if re.search(r"\b(?:no\s+follow[\s-]*up|not\s+scheduled|none\s+booked)\b", raw_f, re.IGNORECASE):
                fup = "N"
            elif re.search(r"\b(?:scheduled|booked|opd|clinic|after\s+\d+\s+days?|in\s+\d+\s+weeks?)\b", raw_f, re.IGNORECASE):
                fup = "Y"
        if isinstance(fup, str) and fup in ("Y", "N"):
            add_fn("followup_scheduled", fup, None, raw_f, None, segment, method=method)
        details["followup_instructions"].append(f"{raw_f} ({filename} p.{page_number})")
        return

    # Lab analytes in key-value / spaced / equals form
    for field_name, test_label, label_pat, _ in _LAB_SPECS:
        lm = re.match(
            rf"^(?:{label_pat})\s*(?:\([^)]*\))?\s*[:=-]?\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z0-9%/^*µμ]+)?(?:\s*\(?([0-9]{{4}}[-/]\d{{1,2}}[-/]\d{{1,2}}|\d{{1,2}}[-/]\d{{1,2}}[-/]\d{{2,4}})\)?)?\b",
            segment,
            re.IGNORECASE,
        )
        if lm:
            raw_num = float(lm.group(1))
            raw_unit = lm.group(2)
            norm_val, norm_unit, u_warn = _convert_lab_value(field_name, raw_num, raw_unit)
            if u_warn:
                warnings.append(f"{filename} p.{page_number}: {u_warn}")
            if norm_val is not None:
                add_fn(field_name, norm_val, norm_unit, lm.group(1), raw_unit, segment, method=method)
                mdate = None
                if lm.group(3):
                    mdate, _ = _parse_clinical_date(lm.group(3))
                details["lab_observations"].append(
                    {
                        "test": test_label,
                        "field": field_name,
                        "value": norm_val,
                        "unit": norm_unit,
                        "raw_value": lm.group(1),
                        "raw_unit": raw_unit,
                        "measurement_date": mdate,
                        "source_filename": filename,
                        "page_number": page_number,
                    }
                )
            return


def _extract_narrative_and_sections(
    *,
    text_plain: str,
    document_id: str,
    filename: str,
    page_number: int,
    normalizer: ICD10Normalizer | None,
    add_fn: Any,
    details: dict[str, Any],
    warnings: list[str],
    already_found_fields: set[str],
) -> None:
    """Capture multiline blocks, numbered medications, post-op notes, and narrative prose."""
    lines = [ln.strip() for ln in text_plain.splitlines() if ln.strip()]

    # Multiline section state tracking
    active_section: str | None = None
    med_items: list[str] = []
    sec_dx_items: list[str] = []

    for line in lines:
        if re.match(r"^(?:Discharge\s*Medications|Medication\s*List|Current\s*Medications|Prescribed\s*Medications|Rx)\b", line, re.IGNORECASE):
            active_section = "meds"
            continue
        if re.match(r"^(?:Secondary\s*Diagnos(?:is|es)|Comorbidities|Past\s*Medical\s*History|Chronic\s*Conditions)\b", line, re.IGNORECASE):
            active_section = "sec_dx"
            # Capture inline tail if after colon
            if ":" in line:
                tail = line.split(":", 1)[1].strip()
                if tail and not re.match(r"^(?:none|nil|n/?a)$", tail, re.IGNORECASE):
                    sec_dx_items.append(tail)
            continue
        if re.match(r"^(?:Post[-\s]*Operative\s*(?:Course|Observations?|Notes?)|Operative\s*Course|Complications?)\b", line, re.IGNORECASE):
            active_section = "postop"
            if ":" in line and line.split(":", 1)[1].strip():
                details["postoperative_observations"].append(line.split(":", 1)[1].strip())
            continue
        if re.match(r"^(?:Discharge\s*Instructions|Care\s*Recommendations?|Mobility\s*Instructions?|Advice\s*on\s*Discharge)\b", line, re.IGNORECASE):
            active_section = "instructions"
            if ":" in line and line.split(":", 1)[1].strip():
                details["discharge_instructions"].append(line.split(":", 1)[1].strip())
            continue
        if re.match(r"^(?:Follow[\s-]*up|Laboratory|Primary\s*Diagnos|Vital|Hospital|Admission|Patient|Encounter)\b", line, re.IGNORECASE):
            active_section = None
            continue

        if active_section == "meds":
            if re.match(r"^(?:\d{1,2}[.)]|[-*•]|Tab\.|Cap\.|Inj\.|Syp\.)\s*[A-Za-z]", line, re.IGNORECASE):
                clean_med = re.sub(r"^(?:\d{1,2}[.)]|[-*•])\s*", "", line).strip()
                med_items.append(clean_med)
                details["medications_extracted"].append(
                    {"name": clean_med, "instructions": "", "source_filename": filename, "page_number": page_number}
                )
        elif active_section == "sec_dx":
            if re.match(r"^(?:\d{1,2}[.)]|[-*•])\s*[A-Za-z]", line):
                clean_dx = re.sub(r"^(?:\d{1,2}[.)]|[-*•])\s*", "", line).strip()
                sec_dx_items.append(clean_dx)
        elif active_section == "postop":
            if re.search(r"\bcomplication|infection|bleeding|dehiscence|hematoma\b", line, re.IGNORECASE) and not re.search(r"\bno\s+complication", line, re.IGNORECASE):
                details["documented_complications"].append(line)
            else:
                details["postoperative_observations"].append(line)
        elif active_section == "instructions":
            details["discharge_instructions"].append(line)

    if med_items and "n_discharge_medications" not in already_found_fields:
        add_fn(
            "n_discharge_medications",
            len(med_items),
            "count",
            f"{len(med_items)} listed medications",
            "count",
            f"Counted {len(med_items)} medication lines in {filename} p.{page_number}",
            method="multiline_section",
        )

    if sec_dx_items:
        codes: list[str] = []
        for item in sec_dx_items:
            if item not in details["secondary_dx_descriptions"]:
                details["secondary_dx_descriptions"].append(item)
            if item not in details["chronic_conditions"]:
                details["chronic_conditions"].append(item)
            found_codes = [c.upper() for c in _ICD10_TOKEN_RE.findall(item)]
            if found_codes:
                codes.extend(found_codes)
            else:
                mapped, _, _ = _map_diagnosis_text(item, normalizer)
                if mapped:
                    codes.append(mapped)
        if codes and "secondary_dx_codes" not in already_found_fields:
            dedup = list(dict.fromkeys(codes))
            add_fn("secondary_dx_codes", ",".join(dedup), "ICD-10", "; ".join(sec_dx_items), None, "; ".join(sec_dx_items)[:180], method="multiline_section")
            add_fn("n_secondary_dx", len(dedup), "count", str(len(dedup)), "count", f"Counted {len(dedup)} secondary diagnoses", method="multiline_section")

    # Narrative sentence fallbacks ONLY for fields still missing
    full_text = re.sub(r"\s+", " ", text_plain)

    if "age" not in already_found_fields or "sex" not in already_found_fields:
        dm = re.search(r"\b(\d{2,3})[-\s]*(?:year|yr|y)[-\s]*old\s+(male|female|man|woman|gentleman|lady)\b", full_text, re.IGNORECASE)
        if dm:
            age_n = int(dm.group(1))
            if 18 <= age_n <= 120 and "age" not in already_found_fields:
                add_fn("age", age_n, "years", dm.group(1), "years", dm.group(0), method="narrative")
            raw_sx = dm.group(2)
            sx = "M" if raw_sx.lower() in ("male", "man", "gentleman") else "F"
            if "sex" not in already_found_fields:
                add_fn("sex", sx, None, raw_sx, None, dm.group(0), method="narrative")

    if "admit_date" not in already_found_fields:
        am = re.search(r"\badmitted\s+(?:(?:to|under)\s+[^,.\n]+?\s+)?on\s+([A-Za-z0-9,./ -]{6,22}?)(?=\s*(?:\(|with|under|for|and|in|,|\.|$))", full_text, re.IGNORECASE)
        if am:
            norm, _ = _parse_clinical_date(am.group(1))
            if norm:
                add_fn("admit_date", norm, "ISO-8601", am.group(1).strip(), None, am.group(0), method="narrative")

    if "discharge_date" not in already_found_fields:
        dm_dt = re.search(r"\bdischarged\s+(?:home\s+|to\s+home\s+)?on\s+([A-Za-z0-9,./ -]{6,22}?)(?=\s*(?:\(|with|for|in|after|to|\.|,|$))", full_text, re.IGNORECASE)
        if dm_dt:
            norm, _ = _parse_clinical_date(dm_dt.group(1))
            if norm:
                add_fn("discharge_date", norm, "ISO-8601", dm_dt.group(1).strip(), None, dm_dt.group(0), method="narrative")

    if "payer_type" not in already_found_fields:
        pm_nar = re.search(r"\bcovered\s+under\s+([A-Za-z0-9 /()-]{3,36}?)(?=\s+(?:was|admitted|at)|\s*[,.\n]|$)", full_text, re.IGNORECASE)
        if pm_nar:
            add_fn("payer_type", _match_synonym(pm_nar.group(1), _PAYER_SYNONYMS), None, pm_nar.group(1).strip(), None, pm_nar.group(0), method="narrative")

    if "admission_type" not in already_found_fields:
        adm_nar = re.search(r"\b(emergency|elective|planned)\s+admission\b", full_text, re.IGNORECASE)
        if adm_nar:
            add_fn("admission_type", _match_synonym(adm_nar.group(1), _ADMISSION_TYPE_SYNONYMS), None, adm_nar.group(0), None, adm_nar.group(0), method="narrative")

    if "department" not in already_found_fields:
        ud = re.search(r"\badmitted\s+(?:to|under)\s+(?:the\s+)?([A-Za-z &/]{4,36}?)(?:\s+department|\s+unit|\s+on\b|,|\.)", full_text, re.IGNORECASE)
        if ud:
            canon_dept = _match_synonym(ud.group(1), _DEPT_SYNONYMS)
            if canon_dept in {c for _, c in _DEPT_SYNONYMS}:
                add_fn("department", canon_dept, None, ud.group(1).strip(), None, ud.group(0), method="narrative")
        if not ud:
            dof = re.search(r"\bDepartment\s+of\s+([A-Za-z &/]{3,36}?)(?=\s*[·|\n\r,.]|$)", full_text, re.IGNORECASE)
            if dof:
                canon_dept = _match_synonym(dof.group(1), _DEPT_SYNONYMS)
                add_fn("department", canon_dept, None, dof.group(1).strip(), None, dof.group(0), method="narrative")

    if "discharge_disposition" not in already_found_fields:
        if re.search(r"\bleft\s+against\s+medical\s+advice|\bLAMA\b|\bDAMA\b", full_text, re.IGNORECASE):
            add_fn("discharge_disposition", "LAMA / DAMA (left against medical advice)", None, "LAMA/DAMA", None, "Documented LAMA/DAMA discharge", method="narrative")
        elif re.search(r"\btransferred\s+to\s+(?:other|another|higher)\s+(?:facility|hospital|centre|center)\b", full_text, re.IGNORECASE):
            add_fn("discharge_disposition", "Transferred to other facility", None, "Transferred", None, "Documented facility transfer", method="narrative")
        elif re.search(r"\bdischarged\s+home\s+with\s+self[-\s]*care\b", full_text, re.IGNORECASE):
            add_fn("discharge_disposition", "Home with self-care advice", None, "Home with self-care", None, "Documented home with self-care discharge", method="narrative")
        elif re.search(r"\bdischarged\s+to\s+home\b|\bdischarged\s+home\b", full_text, re.IGNORECASE):
            add_fn("discharge_disposition", "Home", None, "Discharged home", None, "Documented discharge to home", method="narrative")

    if "followup_scheduled" not in already_found_fields:
        if re.search(r"\bno\s+follow[\s-]*up\s+(?:appointment\s+)?(?:scheduled|booked|arranged)\b", full_text, re.IGNORECASE):
            add_fn("followup_scheduled", "N", None, "No follow-up scheduled", None, "No follow-up appointment scheduled", method="narrative")
        elif re.search(r"\bfollow[\s-]*up\s+(?:appointment\s+)?(?:scheduled|booked|arranged)\b", full_text, re.IGNORECASE):
            add_fn("followup_scheduled", "Y", None, "Follow-up scheduled", None, "Follow-up appointment scheduled", method="narrative")


_STACKED_DISCHARGE_HEADERS = {
    "patient id", "encounter id", "age / sex", "payer scheme", "date of admission",
    "date of discharge", "department", "admission type", "discharge disposition", "discharge meds count",
}


def _extract_document(
    *,
    filename: str,
    raw_bytes: bytes,
    doc_type: str,
    normalizer: ICD10Normalizer | None,
) -> dict[str, Any]:
    """Extract all clinical fields, tables, provenance, and patient identities from a single PDF."""
    clean_name = (filename or "document.pdf").strip()
    if not clean_name.lower().endswith(".pdf"):
        raise ValueError(f"Unsupported file '{clean_name}'; only .pdf files are accepted.")
    if len(raw_bytes) == 0:
        raise ValueError(f"Uploaded file '{clean_name}' is empty.")
    if len(raw_bytes) > MAX_PDF_FILE_BYTES:
        raise ValueError(f"'{clean_name}' exceeds the 10 MB per-file limit.")
    if not raw_bytes.lstrip().startswith(b"%PDF-"):
        raise ValueError(f"'{clean_name}' is not a valid PDF header (%PDF- missing).")

    pages, warnings = _read_pdf_pages(raw_bytes, clean_name)
    doc_id = f"DOC-{uuid.uuid4().hex[:8].upper()}"

    combined_text = "\n".join(p["text_plain"] for p in pages)
    extracted_chars = len(re.sub(r"\s+", "", combined_text))
    has_text_layer = extracted_chars >= 20
    ocr_pages = [p["page_number"] for p in pages if p.get("ocr_used")]
    if not has_text_layer:
        warnings.append(
            "No extractable text layer found (scanned or image-only PDF). Complete required fields manually."
        )
    elif ocr_pages:
        warnings.append(f"OCR fallback applied on page(s) {ocr_pages}; verify extracted numbers carefully.")

    resolved_type = _guess_document_type(clean_name, combined_text) if doc_type in ("", "auto") else doc_type.strip().lower()
    if resolved_type not in ALLOWED_DOCUMENT_TYPES:
        raise ValueError(f"Unsupported document_type '{doc_type}'. Allowed: {sorted(ALLOWED_DOCUMENT_TYPES)}.")

    candidates: list[FieldCandidate] = []
    details: dict[str, Any] = {
        "secondary_dx_descriptions": [],
        "chronic_conditions": [],
        "medications_extracted": [],
        "lab_observations": [],
        "postoperative_observations": [],
        "documented_complications": [],
        "followup_instructions": [],
        "discharge_instructions": [],
        "identity_notes": [],
        "procedure_details": "",
        "operation_date": None,
    }

    for page in pages:
        pno = int(page["page_number"])

        def _add(
            field: str,
            value: Any,
            unit: str | None,
            raw_val: str,
            raw_unit: str | None,
            snippet: str,
            method: str = "key_value",
            status: str = "EXTRACTED",
        ) -> None:
            if value is None or (isinstance(value, str) and not value.strip()):
                return
            candidates.append(
                FieldCandidate(
                    field=field,
                    value=value,
                    unit=unit,
                    raw_value=raw_val,
                    raw_unit=raw_unit,
                    document_id=doc_id,
                    filename=clean_name,
                    page_number=pno,
                    snippet=re.sub(r"\s+", " ", snippet).strip()[:200],
                    method=method,
                    status=status,
                )
            )

        _extract_from_tables(
            tables=page["tables"],
            document_id=doc_id,
            filename=clean_name,
            page_number=pno,
            normalizer=normalizer,
            add_fn=_add,
            details=details,
            warnings=warnings,
        )

        # Process layout-aware lines first, then unwrapped stream only for fields missed by soft line wraps
        page_table_fields = {c.field for c in candidates if c.page_number == pno and c.method == "table_cell"}

        def _add_line_only_new_table(
            field: str,
            value: Any,
            unit: str | None,
            raw_val: str,
            raw_unit: str | None,
            snippet: str,
            method: str = "key_value",
            status: str = "EXTRACTED",
        ) -> None:
            if field in page_table_fields:
                return
            _add(field, value, unit, raw_val, raw_unit, snippet, method=method, status=status)

        seen_kv_segs: set[str] = set()
        for raw_line in page["text_layout"].splitlines():
            line_clean = raw_line.strip()
            if not line_clean:
                continue
            for seg in _split_inline_segments(line_clean):
                if seg in seen_kv_segs:
                    continue
                seen_kv_segs.add(seg)
                _extract_line_kv(
                    seg,
                    document_id=doc_id,
                    filename=clean_name,
                    page_number=pno,
                    normalizer=normalizer,
                    add_fn=_add_line_only_new_table,
                    details=details,
                    warnings=warnings,
                )

        page_found_fields = {c.field for c in candidates if c.page_number == pno}

        def _add_if_missing(
            field: str,
            value: Any,
            unit: str | None,
            raw_val: str,
            raw_unit: str | None,
            snippet: str,
            method: str = "key_value",
            status: str = "EXTRACTED",
        ) -> None:
            if field in page_found_fields:
                return
            _add(field, value, unit, raw_val, raw_unit, snippet, method=method, status=status)

        # Some text extractors emit stacked header cards as one label and one value per line.
        lines = page["text_plain"].splitlines()
        for label, value in zip(lines, lines[1:]):
            label, value = label.strip(), value.strip()
            key = label.casefold()
            if key not in _STACKED_DISCHARGE_HEADERS or not value or value.casefold() in _STACKED_DISCHARGE_HEADERS:
                continue
            if len(value) > 120:
                continue
            if key in {"patient id", "encounter id"} and not re.fullmatch(r"(?=.*\d)[A-Za-z0-9._-]+", value):
                continue
            _extract_line_kv(
                f"{label}: {value}",
                document_id=doc_id,
                filename=clean_name,
                page_number=pno,
                normalizer=normalizer,
                add_fn=_add_if_missing,
                details=details,
                warnings=warnings,
            )

        unwrapped_stream = re.sub(r"\s*\n\s*", " ", page["text_plain"]).strip()
        if unwrapped_stream:
            for seg in _split_inline_segments(unwrapped_stream):
                if seg in seen_kv_segs:
                    continue
                seen_kv_segs.add(seg)
                _extract_line_kv(
                    seg,
                    document_id=doc_id,
                    filename=clean_name,
                    page_number=pno,
                    normalizer=normalizer,
                    add_fn=_add_if_missing,
                    details=details,
                    warnings=warnings,
                )

        # Narrative / multiline blocks on page
        found_so_far = {c.field for c in candidates}
        _extract_narrative_and_sections(
            text_plain=page["text_plain"],
            document_id=doc_id,
            filename=clean_name,
            page_number=pno,
            normalizer=normalizer,
            add_fn=_add,
            details=details,
            warnings=warnings,
            already_found_fields=found_so_far,
        )

    # Detect multi-patient ambiguity inside this single PDF
    distinct_patients = list(dict.fromkeys(str(c.value).strip() for c in candidates if c.field == "patient_id"))
    distinct_encounters = list(dict.fromkeys(str(c.value).strip() for c in candidates if c.field == "encounter_id"))
    ambiguous_identities: list[dict[str, Any]] = []
    if len(distinct_patients) > 1 or len(distinct_encounters) > 1:
        warnings.append(
            f"Multi-patient ambiguity detected in '{clean_name}': found patient IDs {distinct_patients} and encounters {distinct_encounters}."
        )
        for c in candidates:
            if c.field in ("patient_id", "encounter_id"):
                ambiguous_identities.append(
                    {
                        "field": c.field,
                        "value": c.value,
                        "filename": c.filename,
                        "page_number": c.page_number,
                        "snippet": c.snippet,
                    }
                )

    return {
        "document": {
            "document_id": doc_id,
            "filename": clean_name,
            "document_type": resolved_type,
            "page_count": len(pages),
            "byte_size": len(raw_bytes),
            "content_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "has_text_layer": has_text_layer,
            "warnings": list(dict.fromkeys(warnings)),
        },
        "candidates": candidates,
        "details": details,
        "raw_bytes": raw_bytes,
        "distinct_patients": distinct_patients,
        "distinct_encounters": distinct_encounters,
        "ambiguous_identities": ambiguous_identities,
    }


def _values_conflict(field: str, a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) > 0.05
    return str(a).strip().upper() != str(b).strip().upper()


def _assemble_patient_draft(
    *,
    doc_results: list[dict[str, Any]],
    patient_id_hint: str | None = None,
    encounter_id_hint: str | None = None,
    existing_encounter_ids: set[str] | None = None,
    normalizer: ICD10Normalizer | None = None,
) -> dict[str, Any]:
    """Assemble 1..N documents belonging to one patient into a categorized, ML-ready draft."""
    draft_id = f"PDFDRAFT-{uuid.uuid4().hex[:8].upper()}"
    documents_meta = [r["document"] for r in doc_results]
    all_candidates: list[FieldCandidate] = []
    ambiguous_identities: list[dict[str, Any]] = []
    merged_details: dict[str, Any] = {
        "secondary_dx_descriptions": [],
        "chronic_conditions": [],
        "medications_extracted": [],
        "lab_observations": [],
        "postoperative_observations": [],
        "documented_complications": [],
        "followup_instructions": [],
        "discharge_instructions": [],
        "identity_notes": [],
        "procedure_details": "",
        "operation_date": None,
    }

    if patient_id_hint and patient_id_hint.strip():
        all_candidates.append(
            FieldCandidate(
                field="patient_id",
                value=patient_id_hint.strip(),
                unit=None,
                raw_value=patient_id_hint.strip(),
                raw_unit=None,
                document_id="hint",
                filename="staff_hint",
                page_number=0,
                snippet="Patient ID supplied with upload request",
                method="staff_hint",
            )
        )
    if encounter_id_hint and encounter_id_hint.strip():
        all_candidates.append(
            FieldCandidate(
                field="encounter_id",
                value=encounter_id_hint.strip(),
                unit=None,
                raw_value=encounter_id_hint.strip(),
                raw_unit=None,
                document_id="hint",
                filename="staff_hint",
                page_number=0,
                snippet="Encounter ID supplied with upload request",
                method="staff_hint",
            )
        )

    for res in doc_results:
        all_candidates.extend(res["candidates"])
        ambiguous_identities.extend(res["ambiguous_identities"])
        det = res["details"]
        for k in (
            "secondary_dx_descriptions",
            "chronic_conditions",
            "medications_extracted",
            "lab_observations",
            "postoperative_observations",
            "documented_complications",
            "followup_instructions",
            "discharge_instructions",
            "identity_notes",
        ):
            for item in det.get(k, []):
                if item not in merged_details[k]:
                    merged_details[k].append(item)
        if det.get("procedure_details") and not merged_details["procedure_details"]:
            merged_details["procedure_details"] = det["procedure_details"]
        if det.get("operation_date") and not merged_details["operation_date"]:
            merged_details["operation_date"] = det["operation_date"]

    # Check cross-document patient/encounter identity divergence
    all_pids = list(dict.fromkeys(str(c.value).strip() for c in all_candidates if c.field == "patient_id" and c.document_id != "hint"))
    all_eids = list(dict.fromkeys(str(c.value).strip() for c in all_candidates if c.field == "encounter_id" and c.document_id != "hint"))
    if len(all_pids) > 1 or len(all_eids) > 1:
        for c in all_candidates:
            if c.field in ("patient_id", "encounter_id") and c.document_id != "hint":
                rec = {"field": c.field, "value": c.value, "filename": c.filename, "page_number": c.page_number, "snippet": c.snippet}
                if rec not in ambiguous_identities:
                    ambiguous_identities.append(rec)

    by_field: dict[str, list[FieldCandidate]] = {}
    for cand in all_candidates:
        by_field.setdefault(cand.field, []).append(cand)

    extracted_fields: dict[str, Any] = {}
    field_provenance: dict[str, Any] = {}
    field_statuses: dict[str, str] = {}
    conflicts: list[dict[str, Any]] = []

    for field, cands in by_field.items():
        # Prefer explicit extracted ICD-10 over text-mapped fallback when multiple candidates exist
        ordered = sorted(cands, key=lambda x: (0 if x.status == "EXTRACTED" else 1, x.page_number))
        first = ordered[0]
        extracted_fields[field] = first.value
        field_provenance[field] = first.to_dict()
        field_statuses[field] = first.status

        distinct: list[FieldCandidate] = []
        for c in cands:
            if not any(not _values_conflict(field, c.value, d.value) for d in distinct):
                distinct.append(c)
        if len(distinct) > 1:
            field_statuses[field] = "CONFLICT"
            conflicts.append(
                {
                    "field": field,
                    "reason": f"Conflicting values extracted across {len(distinct)} sources/pages.",
                    "candidates": [d.to_dict() for d in distinct],
                }
            )

    # Derive ONLY mathematically deterministic fields strictly from extracted inputs (never fabricate 0s!)
    if "length_of_stay_days" not in extracted_fields and "admit_date" in extracted_fields and "discharge_date" in extracted_fields:
        try:
            adm = date.fromisoformat(str(extracted_fields["admit_date"]))
            dis = date.fromisoformat(str(extracted_fields["discharge_date"]))
            if dis >= adm:
                extracted_fields["length_of_stay_days"] = max(1, (dis - adm).days)
                field_statuses["length_of_stay_days"] = "DERIVED"
                field_provenance["length_of_stay_days"] = {
                    "value": extracted_fields["length_of_stay_days"],
                    "unit": "days",
                    "raw_value": f"{extracted_fields['admit_date']} to {extracted_fields['discharge_date']}",
                    "raw_unit": None,
                    "document_id": "derived",
                    "filename": "Derived from extracted dates",
                    "page_number": 0,
                    "snippet": "Computed deterministically from extracted admit_date & discharge_date",
                    "method": "derived",
                    "status": "DERIVED",
                }
        except ValueError:
            pass

    missing_mandatory = [f for f in MANDATORY_BULK_FIELDS if f not in extracted_fields]
    missing_important = [
        f
        for f in ("payer_type", "admission_type", "n_discharge_medications", "prior_admissions_6m", "prior_admissions_12m", "prior_ed_visits_12m")
        if f not in extracted_fields
    ]
    missing_optional = [f for f in ALL_TARGET_COLUMNS if f not in MANDATORY_BULK_FIELDS and f not in extracted_fields]

    validation_errors: list[dict[str, str]] = []
    validation_warnings: list[str] = []
    for doc in documents_meta:
        validation_warnings.extend(doc["warnings"])
    for mf_imp in missing_important:
        validation_warnings.append(f"Field '{mf_imp}' was not documented in uploaded PDFs; verify or enter before scoring (not assumed as 0).")

    enc_id_val = str(extracted_fields.get("encounter_id") or "").strip()
    is_duplicate = bool(enc_id_val and existing_encounter_ids and enc_id_val in existing_encounter_ids)

    if not missing_mandatory:
        # Validate extracted values strictly via format_and_validate_upload
        # Do NOT write invented fallback values back into extracted_fields
        val_row = {col: extracted_fields.get(col) for col in ALL_TARGET_COLUMNS}
        if not val_row.get("payer_type"):
            val_row["payer_type"] = "Self-pay"
        if not val_row.get("admission_type"):
            val_row["admission_type"] = "Emergency"
        if val_row.get("n_secondary_dx") is None:
            val_row["n_secondary_dx"] = 0
        if val_row.get("n_discharge_medications") is None:
            val_row["n_discharge_medications"] = 0
        for pcol in ("prior_admissions_6m", "prior_admissions_12m", "prior_ed_visits_12m"):
            if val_row.get(pcol) is None:
                val_row[pcol] = 0
        fmt = format_and_validate_upload(
            pd.DataFrame([val_row]),
            existing_encounter_ids=existing_encounter_ids,
            normalizer=normalizer,
        )
        validation_errors = list(fmt["error_rows"])
    else:
        for mf in missing_mandatory:
            validation_errors.append(
                {"column": mf, "reason": f"Mandatory field '{mf}' not found in uploaded PDF(s).", "raw_value": ""}
            )

    requires_identity_resolution = len(ambiguous_identities) > 0
    if requires_identity_resolution:
        validation_errors.append(
            {
                "column": "patient_id",
                "reason": "Multiple patient or encounter identifiers detected; staff confirmation required before linking records.",
                "raw_value": ", ".join(all_pids or all_eids),
            }
        )

    categorized_sections, adaptive_profile = build_categorized_document_view(
        extracted_fields=extracted_fields,
        field_provenance=field_provenance,
        conflicts=conflicts,
        field_statuses=field_statuses,
        clinical_details=merged_details,
    )

    valid_for_confirmation = (
        len(validation_errors) == 0
        and len(conflicts) == 0
        and not requires_identity_resolution
        and not is_duplicate
    )

    logger.info(
        "Parsed PDF draft %s: docs=%d extracted_fields=%d missing_mandatory=%d conflicts=%d",
        draft_id,
        len(documents_meta),
        len(extracted_fields),
        len(missing_mandatory),
        len(conflicts),
    )

    return {
        "draft_id": draft_id,
        "status": "pending_confirmation",
        "documents": documents_meta,
        "extracted_fields": extracted_fields,
        "field_provenance": field_provenance,
        "field_statuses": field_statuses,
        "conflicts": conflicts,
        "ambiguous_identities": ambiguous_identities,
        "requires_identity_resolution": requires_identity_resolution,
        "is_duplicate_encounter": is_duplicate,
        "missing_mandatory_fields": missing_mandatory,
        "missing_important_fields": missing_important,
        "missing_optional_fields": missing_optional,
        "categorized_sections": categorized_sections,
        "adaptive_profile": adaptive_profile,
        "clinical_details": merged_details,
        "validation": {
            "valid_for_confirmation": valid_for_confirmation,
            "errors": validation_errors,
            "warnings": list(dict.fromkeys(validation_warnings)),
        },
        "library_attribution": [
            {"name": "pdfplumber", "license": "MIT"},
            {"name": "pdfminer.six", "license": "MIT"},
            {"name": "pypdf", "license": "BSD-3-Clause"},
        ],
        "non_fabrication_notice": (
            "All values are extracted strictly from uploaded text layers. "
            "Missing fields are flagged rather than invented, and directive text inside PDFs is ignored."
        ),
        "_raw_blobs": {r["document"]["document_id"]: r["raw_bytes"] for r in doc_results},
    }


def parse_pdf_documents_to_draft(
    files: list[tuple[str, bytes, str]],
    *,
    patient_id_hint: str | None = None,
    encounter_id_hint: str | None = None,
    existing_encounter_ids: set[str] | None = None,
    normalizer: ICD10Normalizer | None = None,
) -> dict[str, Any]:
    """Parse 1..10 text-based PDFs into one editable clinical draft with provenance & conflicts."""
    if not files:
        raise ValueError("Upload at least one PDF document.")
    if len(files) > MAX_PDF_FILES:
        raise ValueError(f"Too many PDF files uploaded (maximum {MAX_PDF_FILES} per draft).")

    total_bytes = sum(len(raw) for _, raw, _ in files)
    if total_bytes > MAX_PDF_BATCH_BYTES:
        raise ValueError("Total uploaded PDF payload exceeds the 25 MB draft limit.")

    doc_results = [
        _extract_document(filename=fname, raw_bytes=raw, doc_type=dtype, normalizer=normalizer)
        for fname, raw, dtype in files
    ]
    return _assemble_patient_draft(
        doc_results=doc_results,
        patient_id_hint=patient_id_hint,
        encounter_id_hint=encounter_id_hint,
        existing_encounter_ids=existing_encounter_ids,
        normalizer=normalizer,
    )


def parse_pdf_batch_to_drafts(
    files: list[tuple[str, bytes, str]],
    *,
    existing_encounter_ids: set[str] | None = None,
    normalizer: ICD10Normalizer | None = None,
) -> dict[str, Any]:
    """Parse 1..25 PDFs supporting 1-to-1, many-to-1, and 1-to-N multi-patient batches.

    Invalid, corrupted, or encrypted PDFs are isolated cleanly without failing valid files.
    Documents belonging to different patients are never merged into the same draft.
    """
    if not files:
        raise ValueError("Upload at least one PDF document.")
    if len(files) > MAX_MULTI_PATIENT_FILES:
        raise ValueError(f"Too many PDF files uploaded (maximum {MAX_MULTI_PATIENT_FILES} per batch).")

    total_bytes = sum(len(raw) for _, raw, _ in files)
    if total_bytes > MAX_MULTI_PATIENT_BATCH_BYTES:
        raise ValueError("Total uploaded PDF batch exceeds the 50 MB limit.")

    batch_id = f"PDFBATCH-{uuid.uuid4().hex[:8].upper()}"
    parsed_docs: list[dict[str, Any]] = []
    failed_docs: list[dict[str, Any]] = []

    for idx, (fname, raw, dtype) in enumerate(files, start=1):
        clean_name = (fname or f"document_{idx}.pdf").strip()
        try:
            res = _extract_document(filename=clean_name, raw_bytes=raw, doc_type=dtype, normalizer=normalizer)
            # In batch intake mode, cleanly separate multi-page multi-patient PDFs by patient/encounter boundary
            if (
                res["document"].get("page_count", 1) > 1
                and (len(res["distinct_patients"]) > 1 or len(res["distinct_encounters"]) > 1)
            ):
                try:
                    slices = split_multi_patient_pdf_to_slices(raw, clean_name, normalizer=normalizer)
                    for s_name, s_raw, s_type in slices:
                        s_res = _extract_document(
                            filename=s_name,
                            raw_bytes=s_raw,
                            doc_type=s_type,
                            normalizer=normalizer,
                        )
                        s_res["document"]["warnings"] = list(
                            dict.fromkeys(
                                s_res["document"]["warnings"]
                                + [f"Separated from multi-patient PDF '{clean_name}' by patient/encounter page boundary."]
                            )
                        )
                        parsed_docs.append(s_res)
                    continue
                except Exception:
                    pass
            parsed_docs.append(res)
        except Exception as exc:
            failed_docs.append({"filename": clean_name, "error": str(exc)})

    # Group parsed documents strictly by unambiguous patient/encounter identity
    grouped: dict[str, list[dict[str, Any]]] = {}
    for idx, doc_res in enumerate(parsed_docs, start=1):
        pids = doc_res["distinct_patients"]
        eids = doc_res["distinct_encounters"]
        # Multi-patient ambiguity inside single file -> keep isolated as its own draft
        if len(pids) > 1 or len(eids) > 1:
            group_key = f"ambiguous_{idx}_{doc_res['document']['document_id']}"
        elif len(eids) == 1:
            group_key = f"enc:{eids[0].upper()}"
        elif len(pids) == 1:
            group_key = f"pat:{pids[0].upper()}"
        elif len(parsed_docs) == 1:
            group_key = "single_unlinked"
        else:
            # Never merge unidentified PDFs across patients in a multi-patient batch
            group_key = f"unlinked_{idx}_{doc_res['document']['document_id']}"
        grouped.setdefault(group_key, []).append(doc_res)

    # Secondary merge pass: if a document had only patient_id ("pat:UHID-1") and another had
    # matching patient_id + encounter_id ("enc:IPD-1"), attach the lab/med sheet if it shares patient_id!
    final_groups: list[list[dict[str, Any]]] = []
    enc_groups_by_pid: dict[str, int] = {}
    pat_only_keys: list[str] = []
    for gkey, docs in grouped.items():
        if gkey.startswith("pat:"):
            pat_only_keys.append(gkey)
            continue
        idx_out = len(final_groups)
        final_groups.append(docs)
        if gkey.startswith("enc:"):
            for d in docs:
                for p in d["distinct_patients"]:
                    enc_groups_by_pid[p.upper()] = idx_out

    for pkey in pat_only_keys:
        pid_val = pkey.split(":", 1)[1]
        if pid_val in enc_groups_by_pid:
            final_groups[enc_groups_by_pid[pid_val]].extend(grouped[pkey])
        else:
            final_groups.append(grouped[pkey])

    drafts: list[dict[str, Any]] = []
    for docs in final_groups:
        drafts.append(
            _assemble_patient_draft(
                doc_results=docs,
                existing_encounter_ids=existing_encounter_ids,
                normalizer=normalizer,
            )
        )

    ready_count = sum(1 for d in drafts if d["validation"]["valid_for_confirmation"])
    dup_count = sum(1 for d in drafts if d["is_duplicate_encounter"])
    review_count = len(drafts) - ready_count

    return {
        "batch_id": batch_id,
        "summary": {
            "files_received": len(files),
            "documents_parsed": len(parsed_docs),
            "invalid_or_unreadable_documents": len(failed_docs),
            "patients_identified": len(drafts),
            "records_ready_for_prediction": ready_count,
            "records_requiring_review": review_count,
            "duplicate_records": dup_count,
        },
        "drafts": drafts,
        "failed_documents": failed_docs,
    }


def split_multi_patient_pdf_to_slices(
    raw_bytes: bytes,
    filename: str,
    *,
    normalizer: ICD10Normalizer | None = None,
) -> list[tuple[str, bytes, str]]:
    """Split a multi-page PDF containing multiple patients into independent per-patient PDF slices.

    Contiguous pages belonging to the same patient/encounter (or continuation pages with no
    conflicting patient/encounter ID) stay grouped into one isolated slice so records never mix.
    """
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(raw_bytes))
    n_pages = len(reader.pages)
    if n_pages <= 1:
        raise ValueError(f"'{filename}' only has {n_pages} page; cannot split by page boundaries.")

    stem = Path(filename).stem or "document"
    page_groups: list[dict[str, Any]] = []
    cur_group: dict[str, Any] | None = None

    for p_idx in range(n_pages):
        single_writer = PdfWriter()
        single_writer.add_page(reader.pages[p_idx])
        buf = io.BytesIO()
        single_writer.write(buf)
        page_bytes = buf.getvalue()

        res = _extract_document(
            filename=f"{stem}_p{p_idx + 1}.pdf",
            raw_bytes=page_bytes,
            doc_type="auto",
            normalizer=normalizer,
        )
        eids = {e.upper() for e in res["distinct_encounters"]}
        pids = {p.upper() for p in res["distinct_patients"]}

        if cur_group is None:
            cur_group = {"pages": [p_idx], "eids": set(eids), "pids": set(pids)}
            continue

        # Start a new patient slice if this page introduces a genuinely different encounter or patient ID
        eid_conflict = bool(eids and cur_group["eids"] and not (eids & cur_group["eids"]))
        pid_conflict = bool(pids and cur_group["pids"] and not (pids & cur_group["pids"]))
        if eid_conflict or pid_conflict:
            page_groups.append(cur_group)
            cur_group = {"pages": [p_idx], "eids": set(eids), "pids": set(pids)}
        else:
            cur_group["pages"].append(p_idx)
            cur_group["eids"].update(eids)
            cur_group["pids"].update(pids)

    if cur_group is not None:
        page_groups.append(cur_group)

    if len(page_groups) <= 1:
        raise ValueError(
            f"Could not detect distinct patient boundaries across the {n_pages} pages of '{filename}'."
        )

    slices: list[tuple[str, bytes, str]] = []
    for idx_g, grp in enumerate(page_groups, start=1):
        w = PdfWriter()
        for pi in grp["pages"]:
            w.add_page(reader.pages[pi])
        out_buf = io.BytesIO()
        w.write(out_buf)
        label_id = next(iter(sorted(grp["eids"])), next(iter(sorted(grp["pids"])), f"part{idx_g}"))
        safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", label_id)
        p_start, p_end = grp["pages"][0] + 1, grp["pages"][-1] + 1
        p_tag = f"p{p_start}" if p_start == p_end else f"p{p_start}-{p_end}"
        slice_name = f"{stem}__{p_tag}_{safe_id}.pdf"
        slices.append((slice_name, out_buf.getvalue(), "auto"))

    return slices

