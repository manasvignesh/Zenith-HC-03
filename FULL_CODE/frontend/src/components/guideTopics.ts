export const guideTopics = [
  {
    id: "worklist", to: "/call-list", question: "What do P1, P2 and P3 mean?",
    match: /\b(p[123]|priorit(?:y|ies)|tiers?|urgent|50|queue|outreach|worklist|calls?)\b/i,
    answer: "P1 means urgent outreach and P2 means scheduled follow-up. P3 falls outside weekly call capacity. Flagged P3 records still require clinician review. Choose a week in Priority Call List and check Safety.",
  },
  {
    id: "intake", to: "/registration", question: "How do I upload a PDF?",
    match: /\b(upload|import|pdfs?|csv|xlsx|excel|registration|register|intake)\b/i,
    answer: "Open Registration & PDF, choose the discharge date and upload the file. Review extracted fields or spreadsheet mappings and resolve validation issues before confirming.",
  },
  {
    id: "risk", to: "/patients", question: "What does SHAP explain?",
    match: /\b(shap|risk|scores?|drivers?|predictions?|readmissions?)\b/i,
    answer: "Open an encounter in Patients & AI Notes. SHAP shows which recorded inputs raised or lowered the estimated chance of unplanned readmission within 30 days. These associations cannot establish a cause or diagnosis.",
  },
  {
    id: "training", to: "/config", question: "When does retraining run?",
    match: /\b(retrain\w*|training|learn\w*|labels?|outcomes?)\b/i,
    answer: "After the 30-day window, the worker checks for confirmed outcomes. Missing outcomes stay unknown. Training creates a candidate for evaluation. Staff scores still use the validated production model.",
  },
  {
    id: "review", to: "/agent-activity", question: "Who approves proposals?",
    match: /\b(approv\w*|reviewer|proposals?|reject)\b/i,
    answer: "Open Clinical Proposals to inspect the suggested action. An authorized reviewer can approve or reject it. Pending proposals still need review.",
  },
  {
    id: "fairness", to: "/fairness", question: "Where can I check bias?",
    match: /\b(fairness|bias|subgroups?|payer|equity)\b/i,
    answer: "Open Fairness & Validation. Compare allocation and calibration across age, sex and payer groups. Check each sample size before interpreting a gap.",
  },
  {
    id: "connected", to: "/connected-care", question: "Where are wearable signals?",
    match: /\b(wearables?|watch|sync|android|connected)\b/i,
    answer: "Open Connected Care for the integration status. Check Recovery & Worsening for reported follow-ups. Missing reports do not confirm recovery.",
  },
  {
    id: "remarks", to: "/call-list", question: "How do I save a remark?",
    match: /\bremarks?\b/i,
    answer: "In Priority Call List, find the selected patient and choose Open & Remark. Record the outcome and follow-up details, then select Save Remark & Follow-Up.",
  },
  {
    id: "export", to: "/call-list", question: "How do I export a call list?",
    match: /\b(export|download|print|printable)\b/i,
    answer: "Open Priority Call List and choose a week with a loaded worklist. Outside the all-patients registry, select 1-Page Call List PDF or Export CSV.",
  },
];

export function findTopic(text: string) {
  const action = guideTopics.find(topic => (topic.id === "export" || topic.id === "remarks") && topic.match.test(text));
  if (action) return action;
  return guideTopics.find(topic => topic.question === text) ??
    guideTopics.find(topic => topic.match.test(text));
}
