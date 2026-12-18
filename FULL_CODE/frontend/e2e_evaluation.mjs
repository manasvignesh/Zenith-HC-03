import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import { resolve, sep } from "node:path";
import { chromium } from "playwright";

const base = new URL(process.env.H3_E2E_URL ?? "http://127.0.0.1:8011");
assert.equal(base.hostname, "127.0.0.1", "Use an isolated local evaluation database.");
const roles = ["coordinator", "reviewer", "admin"];
const passwords = Object.fromEntries(roles.map((role) => {
  const variable = `H3_STAFF_PASSWORD_${role.toUpperCase()}`;
  const value = process.env[variable];
  assert.ok(value, `Set ${variable} before running evaluation.`);
  return [role, value];
}));

const evidence = {};
const request = async (path, { method = "GET", payload, form, token, expected = 200 } = {}) => {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (payload) headers["Content-Type"] = "application/json";
  const response = await fetch(new URL(`/api/v1${path}`, base), {
    method, headers, body: form ?? (payload ? JSON.stringify(payload) : undefined),
  });
  assert.equal(response.status, expected, `${method} ${path}`);
  return response;
};

async function get(path, token) {
  return (await request(path, { token })).json();
}
async function post(path, payload, token) {
  return (await request(path, { method: "POST", payload, token })).json();
}

const readiness = await get("/health/ready");
assert.ok(readiness.indexed_encounters >= 5486);
await request("/dashboard", { expected: 401 });
const staff = {};
for (const role of roles) {
  staff[role] = (await post("/auth/login", { username: role, password: passwords[role] })).access_token;
}
await request("/config/update", { method: "POST", payload: { pharmacist_available: true },
  token: staff.coordinator, expected: 403 });
evidence.authentication = "Authenticated each staff role and verified a protected route and role boundary";

const encounter = `ZENITH-SYNTH-${randomUUID().slice(0, 8)}`;
const registration = await post("/onboarding/register", {
  encounter_id: encounter, patient_id: `${encounter}-PAT`, age: 68, sex: "F", department: "General Medicine",
  admit_date: "2025-11-21", discharge_date: "2025-11-25", primary_dx_code: "I50.0", discharge_disposition: "Home",
  prior_admissions_6m: 2, n_discharge_medications: 9, followup_scheduled: "N",
}, staff.coordinator);
const score = registration.patients[0].calibrated_risk_score;
assert.ok(score > 0 && score < 1);
const explanation = await get(`/patients/${encounter}/explanation`, staff.coordinator);
assert.ok(explanation.explanations.model_associated_risk_contributors.risk_increasing.length);
evidence.inference = "Registered an unseen synthetic encounter and obtained real inferred risk and SHAP drivers";

function csvForm() {
  const form = new FormData();
  const csv = [
    "ipd_no,uhid,admit_dt,discharge_dt,age_years,gender,unit_name,dx_code,disposition",
    `${encounter}-CSV,${encounter}-1,21/11/2025,25/11/2025,65,Female,General Medicine,I50.0,Home`,
    `${encounter}-BAD,${encounter}-2,21/11/2025,25/11/2025,11,Female,General Medicine,I50.0,Home`,
  ].join("\n");
  form.append("file", new Blob([csv], { type: "text/csv" }), "evaluation.csv");
  form.append("column_mapping", JSON.stringify({ unit_name: "department" }));
  form.append("skip_invalid", "true");
  return form;
}
const csvPreview = await (await request("/onboarding/preview", {
  method: "POST", form: csvForm(), token: staff.coordinator,
})).json();
assert.equal(csvPreview.valid_count, 1);
assert.equal(csvPreview.invalid_count, 1);
const csvCommit = await (await request("/onboarding/commit", {
  method: "POST", form: csvForm(), token: staff.coordinator,
})).json();
assert.equal(csvCommit.valid_rows, 1);

const xlsx = await (await request("/onboarding/template.xlsx", { token: staff.coordinator })).blob();
for (const endpoint of ["preview", "commit"]) {
  const form = new FormData();
  form.append("file", xlsx, "template.xlsx");
  const result = await (await request(`/onboarding/${endpoint}`, {
    method: "POST", form, token: staff.coordinator,
  })).json();
  assert.equal(result[endpoint === "preview" ? "valid_count" : "valid_rows"], 2);
}
evidence.imports = "Mapped and validated a mixed-quality CSV and imported a real XLSX template";

const week = "2025-11-24";
const worklist = await post("/worklists/generate", {
  discharge_week_start: week, capacity: 50, mode: "operational",
}, staff.coordinator);
assert.equal(worklist.selected.length, 50);
const id = worklist.worklist_id;
const approved = await post(`/worklists/${id}/approve`, { note: "Synthetic evaluation" }, staff.reviewer);
assert.equal(approved.status, "approved");
const csv = await (await request(`/exports/${id}/csv`, { token: staff.coordinator })).text();
const pdf = await (await request(`/exports/${id}/pdf`, { token: staff.coordinator })).text();
assert.ok(csv.trim().split("\n").length >= 51);
assert.ok(pdf.startsWith("%PDF-"));
const fairness = await get(`/fairness?week=${week}`, staff.coordinator);
assert.ok(Object.keys(fairness).length > 0);
const impact = await post("/impact/simulate", { discharge_week_start: week }, staff.coordinator);
assert.ok(Object.keys(impact).length > 0);
evidence.worklist = "Generated and approved 50 slots, downloaded CSV/PDF, and ran fairness and scenario impact";

const invitation = await post("/wearables/enrollments/generate-code", { encounter_id: encounter }, staff.coordinator);
const patient = await post("/patient/enroll", {
  enrollment_code: invitation.enrollment_code, consent_accepted: true,
});
await request("/patients", { token: patient.patient_token, expected: 403 });
const checkin = { feeling_score: 4, client_submission_id: randomUUID(), energy: "moderate" };
const sent = await post("/patient/checkins", checkin, patient.patient_token);
assert.equal((await post("/patient/checkins", checkin, patient.patient_token)).checkin_id, sent.checkin_id);
const dashboard = await get("/patient/dashboard", patient.patient_token);
assert.equal(dashboard.daily_report.window_type, "daily");
assert.equal(dashboard.weekly_report.window_type, "weekly");
const enrollment_id = patient.enrollment_id;
const stable = await post("/wearables/scenarios/load", { enrollment_id, scenario_name: "stable_recovery", days: 7 },
  staff.coordinator);
const drift = await post("/wearables/scenarios/load", { enrollment_id, scenario_name: "cardiorespiratory_drift", days: 7 },
  staff.coordinator);
assert.notEqual(drift.agent_result.proposal.proposal_type, stable.agent_result.proposal.proposal_type);
await post("/config/update", { pharmacist_available: false, reason: "Synthetic evaluation" }, staff.admin);
const activity = await get("/wearables/agent/activity", staff.coordinator);
const proposal = activity.proposals.find((entry) => entry.enrollment_id === enrollment_id && entry.status === "pending_review");
assert.ok(proposal);
const decision = await post(`/wearables/proposals/${proposal.proposal_id}/review`, {
  decision: "approved", note: "Synthetic reviewer approval",
}, staff.reviewer);
assert.equal(decision.status, "approved");
const after = await get(`/patients/${encounter}`, staff.coordinator);
assert.equal(after.model_predictions.calibrated_risk_score, score);
assert.equal((await get("/audit/verify", staff.reviewer)).chain_valid, true);
evidence.recovery = "Redeemed a patient invitation, deduplicated a check-in, read both reports, changed a proposal after a scenario change and approved it while the frozen score stayed fixed";

const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext();
  const blocked = [];
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === base.origin) {
      const bundle = process.env.H3_E2E_FRONTEND_DIST;
      if (bundle && !url.pathname.startsWith("/api/")) {
        const root = resolve(bundle);
        const file = resolve(root, url.pathname.startsWith("/assets/") ? "." + url.pathname : "index.html");
        if (!file.startsWith(root + sep) || !existsSync(file)) return route.abort();
        return route.fulfill({ path: file });
      }
      return route.continue();
    }
    if (["data:", "blob:"].includes(url.protocol)) return route.continue();
    blocked.push(url.origin);
    return route.abort();
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.name));
  await page.goto(new URL("/signin", base).href, { waitUntil: "domcontentloaded" });
  await page.locator("#login-user").fill("coordinator");
  await page.locator("#login-password").fill(passwords.coordinator);
  await page.locator('button[type="submit"]').click();
  await page.waitForURL((url) => url.pathname === "/dashboard");
  await page.getByRole("button", { name: "Lumera guide", exact: true }).click();
  const guide = page.getByRole("dialog", { name: "Lumera guide" });
  const question = guide.getByLabel("Ask a question");
  await question.fill("How do I export the call list PDF?");
  const response = page.waitForResponse(res => new URL(res.url()).pathname === "/api/v1/help/chat");
  await question.press("Enter");
  const help = await response;
  assert.equal(help.status(), 200);
  assert.equal((await help.json()).sources[0].id, "export");
  await guide.getByRole("button", { name: "Open Priority Call List" }).click();
  await page.waitForURL(url => url.pathname === "/call-list");
  await page.getByLabel("Discharge week", { exact: true }).selectOption(week);
  await page.getByRole("button", { name: "1-Page Call List PDF" }).waitFor();
  evidence.guide = "Retrieved export instructions from the authenticated guide and opened the weekly worklist";
  await page.goto(new URL("/registration", base).href);
  await page.getByRole("button", { name: "PDF Intake" }).waitFor();
  await page.getByRole("button", { name: "CSV Upload & Sync" }).click();
  await page.goto(new URL("/recovery", base).href);
  await page.getByRole("heading", { name: "Post-Discharge Recovery Monitoring" }).waitFor();
  assert.deepEqual(errors, []);
  assert.deepEqual(blocked, []);
  evidence.browser = "Signed in through the built workbench and visited onboarding and recovery with external network blocked";
} finally {
  await browser.close();
}

console.log(JSON.stringify(evidence, null, 2));
