"""Retrieval and grounded answers over staff-facing Lumera documentation only."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import httpx

from h3_readmission.ai_analysis import DEFAULT_GROQ_MODEL, GROQ_ENDPOINT


@dataclass(frozen=True)
class HelpArticle:
    id: str
    title: str
    keywords: str
    text: str


ARTICLES = (
    HelpArticle("risk", "Readmission risk and SHAP", "risk score shap drivers factors calibration prediction high explain re-admission readmission",
                "Lumera estimates the probability of an unplanned readmission within 30 days of discharge. "
                "Open an encounter in Patients & AI Notes to inspect the contributing factors. "
                "SHAP shows which recorded inputs increased or decreased the model estimate. "
                "The estimate supports staff review and is not a diagnosis."),
    HelpArticle("worklist", "Weekly call list", "worklist priority priorities tiers tier p1 p2 p3 weekly capacity fifty 50 filter nurse queue call calls list outreach safety",
                "Open Priority Call List and choose a discharge week. The prototype ranks patients within the weekly "
                "outreach capacity. P1 is urgent and P2 is scheduled follow-up. P3 falls outside weekly call "
                "capacity. Flagged P3 records still require clinician review. "
                "Use the Safety filter for flagged records and Open & Remark to log a follow-up."),
    HelpArticle("remarks", "Save a follow-up remark", "remark remarks log notes",
                "In Priority Call List, choose the week and find the selected patient. Choose Open & Remark, "
                "record the outcome and follow-up details, then select Save Remark & Follow-Up. "
                "If the action is unavailable, check the record and your role with the coordinator."),
    HelpArticle("export", "Export the weekly call list", "download export print printable",
                "Open Priority Call List and choose the discharge week. With a worklist loaded, "
                "switch out of the all-patients registry and choose 1-Page Call List PDF or Export CSV."),
    HelpArticle("intake", "Registration and PDF intake", "pdf csv excel xlsx import upload register registration intake document batch columns",
                "Open Registration & PDF, choose the discharge date and upload the discharge file. "
                "For a PDF, review extracted fields and resolve conflicts before confirming the draft. "
                "For a spreadsheet, review the field mappings and validation results before registering."),
    HelpArticle("review", "Reviewer approval", "approval approve reviewer review role permissions assigned proposals agent validate reject",
                "Clinical Proposals shows coordination suggestions for staff review. Authorized reviewers can "
                "review, approve or reject proposals. A suggested action remains pending until an authorized user approves it."),
    HelpArticle("training", "30-day outcomes and automatic retraining",
                "learn training retraining retrain shadow candidate outcomes maturity mature 30 day labels data accuracy model deployment",
                "The background worker looks for confirmed, labeled outcomes on encounters whose 30-day window has ended. "
                "A negative label requires confirmation after the window closes. Missing labels remain unknown. "
                "Training saves an evaluated shadow candidate. Staff predictions continue to use the validated production model."),
    HelpArticle("fairness", "Fairness and scenario estimates",
                "fairness subgroup equity bias payer age scenario simulation avoided brier auc performance metrics",
                "Fairness & Validation compares model metrics and allocation across groups. "
                "Risk Analytics shows scenario estimates under selected assumptions. "
                "Scenario results are projections. Review the cohort and sample sizes alongside subgroup metrics."),
    HelpArticle("connected", "Connected care and wearable signals",
                "wearable smartwatch watch sync android phone recovery reporting symptoms connected",
                "Connected Care describes planned mobile and wearable integrations. The Recovery & Worsening Tracker "
                "shows reported follow-up states in the prototype. A missing report does not establish a favorable outcome."),
)


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.casefold()))


def answer_workspace_question(question: str) -> dict:
    terms = _tokens(question)
    # A format such as PDF is ambiguous. Prefer the requested action over the file type.
    if terms & {"export", "download", "print", "printable"} and terms & {"pdf", "csv", "list", "worklist", "calls"}:
        terms = {"export"}
    elif terms & {"remark", "remarks"}:
        terms = {"remark"}
    ranked = sorted(
        ((len(terms & _tokens(article.keywords)), article) for article in ARTICLES),
        key=lambda row: row[0],
        reverse=True,
    )
    top_score = ranked[0][0]
    sources = [
        article for score, article in ranked[:2]
        if score > 0 and (article == ranked[0][1] or score >= max(2, top_score - 1))
    ]
    if not sources:
        return {
            "answer": "I couldn't find that in the Lumera workspace guide. Ask about intake, risk scores, the call list, approvals, fairness, or retraining.",
            "sources": [],
            "mode": "guide",
        }

    answer = "\n\n".join(article.text for article in sources)
    mode = "guide"
    # Opt-in generation receives published snippets only. Questions and patient records stay local.
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if key and os.environ.get("H3_HELP_GROQ_ENABLED") == "1":
        try:
            response = httpx.post(
                GROQ_ENDPOINT,
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": os.environ.get("H3_GROQ_MODEL") or DEFAULT_GROQ_MODEL,
                    "max_tokens": 420,
                    "messages": [
                        {"role": "system", "content": "Summarize these Lumera staff guide passages. "
                         "Use only the supplied facts. Give no patient-specific or clinical advice. "
                         "Preserve limitations and required staff review."},
                        {"role": "user", "content": answer},
                    ],
                },
                timeout=4.0,
            )
            response.raise_for_status()
            summary = response.json()["choices"][0]["message"]["content"].strip()
            if summary:
                answer, mode = summary, "generated"
        except (httpx.HTTPError, ValueError, KeyError, IndexError, AttributeError, TypeError):
            pass
    return {
        "answer": answer,
        "sources": [{"id": article.id, "title": article.title, "excerpt": article.text} for article in sources],
        "mode": mode,
    }
