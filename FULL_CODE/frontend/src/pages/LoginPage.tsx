import { useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Activity,
  ArrowDown,
  ArrowRight,
  Bell,
  FileCheck2,
  HeartPulse,
  ShieldCheck,
  Watch,
} from "lucide-react";
import { roleHomePath, useAuth } from "../context/AuthContext";
import { BrandLogo } from "../components/VisualWidgets";
import "../styles/landing-editorial.css";

const QUEUE_PREVIEW = [
  { id: "IPD-DEMO200-150", dx: "Heart Failure · I50.0", detail: "5 prior admits · 10 meds · AMA", role: "Pharmacist-1", risk: 90.3, tone: "#b43e2e" },
  { id: "IPD-MULTI-04", dx: "COPD Exacerbation · J44.1", detail: "2 prior admits · 8 meds · No FU", role: "Nurse-1", risk: 54.6, tone: "#9a6012" },
  { id: "IPD-MULTI-03", dx: "Femur Fracture · S72.0", detail: "Post-op Day 6 · Mild anemia", role: "Outside call capacity", risk: 28.4, tone: "#2f5f82" },
];

const SHAP_PREVIEW = [
  { label: "5 prior admissions in 12m", delta: "+0.71", pct: 46, dir: "pos" as const },
  { label: "Discharged AMA (unplanned)", delta: "+0.52", pct: 34, dir: "pos" as const },
  { label: "10+ discharge medications", delta: "+0.34", pct: 24, dir: "pos" as const },
  { label: "Follow-up clinic scheduled", delta: "-0.29", pct: 21, dir: "neg" as const },
];

const PATHWAY_STEPS = [
  {
    num: "01",
    title: "Intake & PDF Split",
    short: "CSV, Excel, or multi-patient discharge PDFs",
    detail: "Extracts diagnoses, labs, medications and history from text PDFs. Check the page references and patient boundaries before confirming a multi-patient batch.",
    badge: "pdfplumber + pypdf",
  },
  {
    num: "02",
    title: "Calibrated Risk Scoring",
    short: "Frozen CatBoost h3_prod_v1.1.0",
    detail: "Scores 95 engineered discharge-time features offline with Platt calibration and duplicate-stay harmonization. Every probability is backed by non-causal TreeSHAP risk contributors.",
    badge: "Offline · Zero API dependency",
  },
  {
    num: "03",
    title: "Top-50 P1 / P2 / P3 List",
    short: "Capacity-aware Monday morning calls",
    detail: "Converts ranked risks into a resource-constrained 50-call weekly worklist across two ward nurses and one pharmacist — keeping P1 urgent calls and safety escalations front and center.",
    badge: "50-call weekly cap",
  },
  {
    num: "04",
    title: "+1 Outcome Feedback",
    short: "Post-discharge outcomes retrain shadow ML",
    detail: "After 30 days, confirmed outcomes can train a candidate model. A zero requires confirmation that no unplanned readmission occurred during that window. Unknown outcomes stay unlabeled. The deployed model stays fixed.",
    badge: "Human-in-the-loop audit",
  },
] as const;

const HISTOGRAM_BINS = [
  { label: "0–5%", count: 26, color: "#2f5f82" },
  { label: "5–10%", count: 56, color: "#1d6f62" },
  { label: "10–20%", count: 20, color: "#0f5247" },
  { label: "20–35%", count: 27, color: "#9a6012" },
  { label: "35%+", count: 72, color: "#b43e2e" },
];

const MAX_BIN_COUNT = Math.max(...HISTOGRAM_BINS.map(bin => bin.count));

const CONNECTED_ITEMS = [
  { title: "Heart rate trends", detail: "Periodic background resting trends and recovery drift — isolated from discharge risk probabilities.", icon: HeartPulse },
  { title: "SpO₂ & activity", detail: "Supported blood oxygen and daily step history synced from compatible BLE wearables or Health Connect.", icon: Watch },
  { title: "Patient check-ins", detail: "Simple daily mobile symptom check-ins and care-plan reminders designed for non-technical patients.", icon: Activity },
  { title: "Human-approved proposals", detail: "Agentic workflow proposes priority changes respecting staff capacity — never autonomous diagnosis.", icon: Bell },
];

export function LoginPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [consoleTab, setConsoleTab] = useState<"queue" | "drivers" | "rigor">("queue");
  const [activeStep, setActiveStep] = useState(0);

  function enterWorkspace() {
    navigate(user ? roleHomePath(user.role) : "/signin");
  }

  const currentStep = PATHWAY_STEPS[activeStep];

  return (
    <div id="top" className="ed-landing">
      <header className="ed-nav">
        <div className="ed-wrap ed-nav-inner">
          <a href="#top" className="ed-brand">
            <BrandLogo size={28} />
            <span>Lumera</span>
            <small>Chandrapuri District Hospital</small>
          </a>
          <nav className="ed-nav-links" aria-label="Landing navigation">
            <a href="#intelligence">Intelligence</a>
            <a href="#platform">Care Pathway</a>
            <a href="#connected-care">Connected Care</a>
          </nav>
          <button type="button" className="ed-btn ed-btn-sm ed-btn-primary" onClick={enterWorkspace}>
            Open Workspace <ArrowRight size={15} />
          </button>
        </div>
      </header>

      <main>
        {/* HERO */}
        <section className="ed-hero">
          <div className="ed-wrap ed-hero-grid">
            <div>
              <div className="ed-eyebrow">
                <span className="ed-dot" aria-hidden="true" />
                ZENITH’26 · HC-03 · Readmission Prevention
              </div>
              <h1>
                Predict readmission risk. <span>Focus every call.</span>
              </h1>
              <p className="ed-lead">
                Calibrated 30-day unplanned readmission intelligence built on CatBoost and TreeSHAP — allocating 50 weekly follow-up calls across two nurses and one pharmacist with full clinical transparency.
              </p>
              <div className="ed-actions">
                <button type="button" className="ed-btn ed-btn-primary" onClick={enterWorkspace}>
                  Enter Clinical Workspace <ArrowRight size={16} />
                </button>
                <a href="#platform" className="ed-btn ed-btn-secondary">
                  Explore Workflow <ArrowDown size={15} />
                </a>
              </div>
              <div className="ed-stat-strip">
                <div className="ed-stat">
                  <strong>30 days</strong>
                  <span>Outcome window</span>
                </div>
                <div className="ed-stat">
                  <strong>95</strong>
                  <span>Discharge features</span>
                </div>
                <div className="ed-stat">
                  <strong>50 / wk</strong>
                  <span>Outreach capacity</span>
                </div>
                <div className="ed-stat">
                  <strong>0.5153</strong>
                  <span>26-week validation score</span>
                </div>
              </div>
            </div>

            {/* Interactive Clinical Snapshot Console */}
            <div className="ed-console" aria-label="Interactive workspace snapshot">
              <div className="ed-console-head">
                <div>
                  <div className="ed-console-title">Monday Morning Call Snapshot</div>
                  <div className="ed-console-sub">Synthetic queue and example drivers · 26-week validation metrics</div>
                </div>
                <span className="ed-pill ed-pill-ok">
                  <ShieldCheck size={12} /> Example
                </span>
              </div>

              <div className="ed-console-body">
                <div className="ed-mini-kpis">
                  <div className="ed-mini-kpi">
                    <span>Weekly Cap</span>
                    <strong>50 / 50</strong>
                  </div>
                  <div className="ed-mini-kpi">
                    <span>Recall@50</span>
                    <strong>53.3%</strong>
                  </div>
                  <div className="ed-mini-kpi">
                    <span>Calibration error</span>
                    <strong>0.0112</strong>
                  </div>
                </div>

                {consoleTab === "queue" && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 9 }}>
                    {QUEUE_PREVIEW.map((row, idx) => (
                      <div className="ed-queue-row" key={row.id}>
                        <span className={`ed-pill ${idx === 0 ? "ed-pill-risk" : idx === 1 ? "ed-pill-warn" : "ed-pill-slate"}`}>
                          P{idx + 1}
                        </span>
                        <div>
                          <strong>{row.dx}</strong>
                          <small>{row.id} · {row.detail} · {row.role}</small>
                        </div>
                        <div className="ed-bar-wrap">
                          <b style={{ color: row.tone }}>{row.risk.toFixed(1)}%</b>
                          <div className="ed-bar-track">
                            <div className="ed-bar-fill" style={{ width: `${row.risk}%`, background: row.tone }} />
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {consoleTab === "drivers" && (
                  <div className="ed-shap-list">
                    {SHAP_PREVIEW.map((s) => (
                      <div className="ed-shap-item" key={s.label}>
                        <div className="ed-shap-top">
                          <span>{s.label}</span>
                          <strong className="mono" style={{ color: s.dir === "pos" ? "#b43e2e" : "#0f5247" }}>
                            {s.delta} log-odds
                          </strong>
                        </div>
                        <div className="ed-shap-track">
                          <span className="ed-shap-mid" />
                          <div
                            className="ed-shap-bar"
                            style={{
                              width: `${s.pct}%`,
                              left: s.dir === "pos" ? "50%" : `${50 - s.pct}%`,
                              background: s.dir === "pos" ? "#b43e2e" : "#0f5247",
                            }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {consoleTab === "rigor" && (
                  <table className="ed-bench">
                    <thead>
                      <tr>
                        <th>Metric (26-wk holdout)</th>
                        <th>Baseline</th>
                        <th>CatBoost</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>Composite Score</td>
                        <td>0.4455</td>
                        <td>0.5153</td>
                      </tr>
                      <tr>
                        <td>AUC-PR</td>
                        <td>0.2324</td>
                        <td>0.3113</td>
                      </tr>
                      <tr>
                        <td>Recall@50</td>
                        <td>46.7%</td>
                        <td>53.3%</td>
                      </tr>
                      <tr>
                        <td>ECE (Lower is better)</td>
                        <td>0.0172</td>
                        <td>0.0112</td>
                      </tr>
                      <tr>
                        <td>ROC-AUC</td>
                        <td>0.7045</td>
                        <td>0.7629</td>
                      </tr>
                    </tbody>
                  </table>
                )}
              </div>

              <div className="ed-console-tabs" role="tablist" aria-label="Snapshot view selector">
                {[
                  { id: "queue", label: "Priority Queue" },
                  { id: "drivers", label: "Risk Drivers" },
                  { id: "rigor", label: "Model Rigor" },
                ].map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    aria-selected={consoleTab === t.id}
                    className={`ed-console-tab ${consoleTab === t.id ? "active" : ""}`}
                    onClick={() => setConsoleTab(t.id as typeof consoleTab)}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </section>

        {/* INTELLIGENCE BENTO */}
        <section id="intelligence" className="ed-section">
          <div className="ed-wrap">
            <div className="ed-section-head">
              <div className="ed-section-kicker">Model &amp; Decision Intelligence</div>
              <h2>Built for clinical credibility, not black-box guesses.</h2>
              <p>
                Evaluated on a patient-disjoint 26-week first-stay cohort (n = 5,474, prevalence 11.8%), separating frozen discharge-time probabilities from post-discharge monitoring.
              </p>
            </div>

            <div className="ed-grid-3">
              <article className="ed-card">
                <div className="ed-card-head">
                  <div>
                    <h3>Calibrated Risk Distribution</h3>
                    <p className="ed-card-sub">Weekly cohort spread across 5 probability bands</p>
                  </div>
                  <span className="ed-pill ed-pill-slate">Illustrative</span>
                </div>
                <div className="ed-hist" aria-label="Illustrative risk distribution histogram">
                  {HISTOGRAM_BINS.map((b) => (
                    <div className="ed-hist-col" key={b.label}>
                      <span className="ed-hist-val">{b.count}</span>
                      <div className="ed-hist-bar" style={{ height: `${(b.count / MAX_BIN_COUNT) * 80}%`, background: b.color }} />
                    </div>
                  ))}
                </div>
                <div className="ed-hist-labels">
                  {HISTOGRAM_BINS.map((b) => (
                    <span key={b.label}>{b.label}</span>
                  ))}
                </div>
              </article>

              <article className="ed-card">
                <div className="ed-card-head">
                  <div>
                    <h3>Holdout Validation</h3>
                    <p className="ed-card-sub">First-stay patient-disjoint cohort (n = 5,474)</p>
                  </div>
                  <span className="ed-pill ed-pill-ok">Verified</span>
                </div>
                <table className="ed-bench">
                  <thead>
                    <tr>
                      <th>Metric</th>
                      <th>Baseline</th>
                      <th>h3_prod_v1.1.0</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>Primary Composite</td>
                      <td>0.4455</td>
                      <td>0.5153</td>
                    </tr>
                    <tr>
                      <td>AUC-PR</td>
                      <td>0.2324</td>
                      <td>0.3113</td>
                    </tr>
                    <tr>
                      <td>Recall@50</td>
                      <td>46.7%</td>
                      <td>53.3%</td>
                    </tr>
                    <tr>
                      <td>ECE Calibration</td>
                      <td>0.0172</td>
                      <td>0.0112</td>
                    </tr>
                    <tr>
                      <td>ROC-AUC</td>
                      <td>0.7045</td>
                      <td>0.7629</td>
                    </tr>
                  </tbody>
                </table>
              </article>

              <article className="ed-card">
                <div className="ed-card-head">
                  <div>
                    <h3>TreeSHAP Contributors</h3>
                    <p className="ed-card-sub">Illustrative model contributions, shown in log-odds</p>
                  </div>
                  <span className="ed-pill ed-pill-warn">Non-Causal</span>
                </div>
                <div className="ed-shap-list">
                  {SHAP_PREVIEW.map((s) => (
                    <div className="ed-shap-item" key={s.label}>
                      <div className="ed-shap-top">
                        <span>{s.label}</span>
                        <strong className="mono" style={{ color: s.dir === "pos" ? "#b43e2e" : "#0f5247" }}>
                          {s.delta}
                        </strong>
                      </div>
                      <div className="ed-shap-track">
                        <span className="ed-shap-mid" />
                        <div
                          className="ed-shap-bar"
                          style={{
                            width: `${s.pct}%`,
                            left: s.dir === "pos" ? "50%" : `${50 - s.pct}%`,
                            background: s.dir === "pos" ? "#b43e2e" : "#0f5247",
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
                <p className="ed-card-sub" style={{ marginTop: "auto" }}>
                  Every risk card distinguishes recorded clinical values from model log-odds contributions.
                </p>
              </article>
            </div>
          </div>
        </section>

        {/* CARE PATHWAY */}
        <section id="platform" className="ed-section">
          <div className="ed-wrap">
            <div className="ed-section-head">
              <div className="ed-section-kicker">Operational Workflow</div>
              <h2>From raw discharge PDF to focused weekly action.</h2>
              <p>Four connected stages uniting registration officers, nurses, pharmacists, and clinical reviewers inside one role-scoped workspace.</p>
            </div>

            <div className="ed-steps" role="group" aria-label="Operational pathway steps">
              {PATHWAY_STEPS.map((s, idx) => (
                <button
                  key={s.num}
                  type="button"
                  className={`ed-step-btn ${activeStep === idx ? "active" : ""}`}
                  aria-pressed={activeStep === idx}
                  onClick={() => setActiveStep(idx)}
                >
                  <span className="ed-step-num">STEP {s.num}</span>
                  <strong>{s.title}</strong>
                  <span>{s.short}</span>
                </button>
              ))}
            </div>

            <div className="ed-step-detail" aria-live="polite">
              <div>
                <span className="ed-pill ed-pill-ok">
                  <FileCheck2 size={12} /> {currentStep.badge}
                </span>
                <p>{currentStep.detail}</p>
              </div>
              <button type="button" className="ed-btn ed-btn-sm ed-btn-secondary" onClick={enterWorkspace}>
                Try in Workspace <ArrowRight size={14} />
              </button>
            </div>
          </div>
        </section>

        {/* CONNECTED CARE */}
        <section id="connected-care" className="ed-section">
          <div className="ed-wrap ed-connected-grid">
            <div>
              <div className="ed-section-kicker">Optional Post-Discharge Layer</div>
              <h2 style={{ margin: "0 0 12px", font: "700 clamp(28px, 3vw, 36px)/1.08 var(--font-display)", letterSpacing: "-0.035em" }}>
                Connected recovery monitoring — cleanly separated.
              </h2>
              <p style={{ margin: "0 0 18px", fontSize: 15, lineHeight: 1.6, color: "#4b5952" }}>
                Wearable observations from verified BLE devices and Health Connect inform operational review priorities through our agentic layer, without altering frozen discharge-time CatBoost probabilities.
              </p>
              <span className="ed-pill ed-pill-slate">
                <ShieldCheck size={12} /> Patients without wearables remain equally prioritized
              </span>
            </div>

            <div className="ed-cap-grid">
              {CONNECTED_ITEMS.map((item) => (
                <article className="ed-cap-card" key={item.title}>
                  <span className="ed-cap-icon">
                    <item.icon size={18} aria-hidden="true" />
                  </span>
                  <h3>{item.title}</h3>
                  <p>{item.detail}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* FINAL CTA */}
        <section className="ed-cta">
          <div className="ed-wrap">
            <div className="ed-cta-card">
              <div>
                <h2>Explore the live hospital workspace.</h2>
                <p>
                  Upload multi-patient discharge PDFs, inspect TreeSHAP rationales, manage weekly P1/P2/P3 calls, and verify automated +1 outcome retraining.
                </p>
              </div>
              <button type="button" className="ed-btn ed-cta-btn" onClick={enterWorkspace}>
                Sign in to Lumera <ArrowRight size={16} />
              </button>
            </div>
          </div>
        </section>
      </main>

      <footer className="ed-footer">
        <div className="ed-wrap ed-footer-inner">
          <a href="#top" className="ed-brand">
            <BrandLogo size={22} />
            <span>Lumera</span>
          </a>
          <span>Clinical decision-support prototype using synthetic data exclusively. Staff review required for every recommendation.</span>
        </div>
      </footer>
    </div>
  );
}
