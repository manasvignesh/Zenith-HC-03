import { HeartPulse as SectionIcon } from "lucide-react";
import React from "react";
import { Activity, ArrowRight, HeartPulse, Moon, ShieldCheck, Smartphone, Wind, AlertTriangle } from "lucide-react";

const PIPELINE_STEPS = [
  { step: "01", title: "Android / Wearable", desc: "Consumer or clinical wearable sensors paired via Android Health Connect." },
  { step: "02", title: "Consent-Based Data Collection", desc: "Explicit patient opt-in, granular scope controls, and revocation support." },
  { step: "03", title: "Secure Data Pipeline", desc: "Encrypted ingestion, schema validation, and de-identified synchronization." },
  { step: "04", title: "Separate Longitudinal Monitoring", desc: "Dedicated time-series model—independent from the discharge CatBoost engine." },
  { step: "05", title: "Care Team", desc: "Actionable trend alerts surfaced for nurse and clinician review." },
];

const PLANNED_METRICS = [
  {
    icon: HeartPulse,
    name: "Heart Rate",
    detail: "Resting and recovery heart-rate trends across post-discharge days.",
    status: "Planned capability",
  },
  {
    icon: Activity,
    name: "Blood Pressure",
    detail: "Periodic cuff or paired monitor readings where supported by device.",
    status: "Planned capability",
  },
  {
    icon: Wind,
    name: "Oxygen Saturation (SpO₂)",
    detail: "Nocturnal and spot-check SpO₂ trends if supported by the connected wearable.",
    status: "Device-dependent",
  },
  {
    icon: Moon,
    name: "Activity & Sleep",
    detail: "Daily step count, mobility recovery, and sleep duration where supported.",
    status: "Device-dependent",
  },
];

export const ConnectedCarePage: React.FC = () => {
  return (
    <div className="workspace-stack">
      {/* Explicit Planned Integration Notice */}
      <div className="banner banner-warn" role="status">
        <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
        <div>
          <strong>Planned Integration — Hardware Not Implemented Yet</strong>
          <div style={{ marginTop: 4 }}>
            This section outlines the planned future Android &amp; wearable extension for Lumera. Live wearable telemetry is not connected, no fabricated readings are displayed, and wearable data does <strong>not</strong> currently feed the frozen 30-day discharge model (<code>h3_prod_v1.1.0</code>).
          </div>
        </div>
      </div>

      {/* Architecture Flow */}
      <section className="panel">
        <div className="panel-header">
          <div>
            <div className="badge badge-warn" style={{ marginBottom: 8 }}>Planned Integration</div>
            <h2 className="panel-title"><SectionIcon className="section-icon" size={18} aria-hidden="true" />Future Longitudinal Monitoring Architecture</h2>
            <p className="panel-sub">
              End-to-end data flow designed as a separate consent-gated pipeline and separate validation requirement.
            </p>
          </div>
          <Smartphone size={20} style={{ color: "var(--steel)" }} />
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: 12,
            marginTop: 12,
          }}
        >
          {PIPELINE_STEPS.map((s, idx) => (
            <div
              key={s.step}
              style={{
                padding: 16,
                borderRadius: 12,
                background: "var(--raised)",
                border: "1px solid var(--hairline)",
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                gap: 8,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="mono" style={{ fontSize: 11.5, fontWeight: 700, color: "var(--steel)" }}>
                  STAGE {s.step}
                </span>
                {idx < PIPELINE_STEPS.length - 1 && <ArrowRight size={14} style={{ color: "var(--ink-muted)" }} />}
              </div>
              <div style={{ fontSize: 14.5, fontWeight: 600, color: "var(--navy-deep)" }}>{s.title}</div>
              <div style={{ fontSize: 12.5, color: "var(--ink-secondary)", lineHeight: 1.5 }}>{s.desc}</div>
            </div>
          ))}
        </div>
      </section>

      {/* Supported Future Metrics */}
      <section className="panel">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">Planned Future Physiological &amp; Recovery Metrics</h2>
            <p className="panel-sub">Capabilities contingent on patient consent and compatible Android / wearable hardware.</p>
          </div>
          <span className="badge badge-neutral">No Live Hardware Connected</span>
        </div>

        <div className="grid-2">
          {PLANNED_METRICS.map((m) => {
            const Icon = m.icon;
            return (
              <div
                key={m.name}
                style={{
                  padding: 18,
                  borderRadius: 12,
                  border: "1px solid var(--hairline)",
                  background: "var(--paper-solid)",
                  display: "flex",
                  alignItems: "flex-start",
                  gap: 14,
                }}
              >
                <div
                  style={{
                    width: 40,
                    height: 40,
                    borderRadius: 10,
                    background: "var(--accent-soft)",
                    border: "1px solid var(--accent-border)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    color: "var(--steel)",
                    flexShrink: 0,
                  }}
                >
                  <Icon size={18} />
                </div>
                <div style={{ flex: 1 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <strong style={{ fontSize: 15, color: "var(--navy-deep)" }}>{m.name}</strong>
                    <span className="badge badge-teal">{m.status}</span>
                  </div>
                  <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--ink-secondary)", lineHeight: 1.55 }}>
                    {m.detail}
                  </p>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Separate Validation & Governance Requirement */}
      <section className="panel">
        <div style={{ display: "flex", alignItems: "flex-start", gap: 12 }}>
          <ShieldCheck size={20} style={{ color: "var(--sage)", flexShrink: 0, marginTop: 2 }} />
          <div>
            <h3 style={{ margin: "0 0 6px", fontSize: 15, fontWeight: 600, color: "var(--navy-deep)" }}>
              Separate Model &amp; Validation Boundary
            </h3>
            <p style={{ margin: 0, fontSize: 13.5, color: "var(--ink-secondary)", lineHeight: 1.6 }}>
              The existing discharge-time model (<code>h3_prod_v1.1.0</code>) is frozen and evaluated strictly on discharge-time hospital records. Any future longitudinal monitoring using Android or wearable signals will require its own prospective dataset, calibration audit, and clinical validation before care-team deployment.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
};
