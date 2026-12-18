import React from "react";

/** Lumera geometric mark: 3 overlapping discs in theme colors */
export const BrandLogo: React.FC<{ size?: number }> = ({ size = 30 }) => (
  <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
    <circle cx="13" cy="14" r="7.5" fill="var(--chart-teal)" fillOpacity="0.65" />
    <circle cx="19.5" cy="14" r="7.5" fill="var(--chart-blue)" fillOpacity="0.72" />
    <circle cx="16.2" cy="19.5" r="7.5" fill="var(--mint)" fillOpacity="0.82" />
    <circle cx="16.2" cy="15.8" r="2.2" fill="var(--canvas)" />
  </svg>
);

export const CapacityRing: React.FC<{
  selected: number;
  capacity: number;
  label?: string;
  compact?: boolean;
}> = ({ selected, capacity, label = "Weekly outreach capacity", compact = false }) => {
  const pct = capacity > 0 ? Math.min(1, selected / capacity) : 0;
  const r = 40;
  const circ = 2 * Math.PI * r;
  const offset = circ * (1 - pct);

  return (
    <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
      <svg width="96" height="96" viewBox="0 0 96 96" aria-label={`${selected} of ${capacity} outreach slots filled`}>
        <circle cx="48" cy="48" r={r} fill="none" stroke="rgba(152, 170, 157, 0.25)" strokeWidth="7" />
        <circle
          cx="48"
          cy="48"
          r={r}
          fill="none"
          stroke="var(--mint)"
          strokeWidth="7"
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={offset}
          transform="rotate(-90 48 48)"
          style={{ transition: "stroke-dashoffset 0.55s ease" }}
        />
        <text x="48" y="46" textAnchor="middle" fontSize="18" fontWeight="600" fill="var(--ink)" className="num">
          {compact ? Math.round(pct * 100) + "%" : selected}
        </text>
        <text x="48" y="61" textAnchor="middle" fontSize="11" fontWeight="500" fill="var(--mint)">
          {compact ? "allocated" : "of " + capacity}
        </text>
      </svg>
      {!compact && <div>
        <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink-muted)" }}>{label}</div>
        <div style={{ fontSize: 16, fontWeight: 600, marginTop: 2, color: "var(--soot)" }}>{Math.round(pct * 100)}% allocated</div>
        <div style={{ fontSize: 12.5, color: "var(--ink-secondary)", marginTop: 2 }}>
          {Math.max(0, capacity - selected)} open slots remaining
        </div>
      </div>}
    </div>
  );
};

export const RiskSpectrumBar: React.FC<{
  bins: { bin: string; cnt: number }[];
}> = ({ bins }) => {
  const total = Math.max(1, bins.reduce((a, b) => a + b.cnt, 0));
  const palette = ["var(--chart-blue)", "var(--chart-teal)", "var(--mint)", "var(--warn)", "var(--chart-red)"];
  return (
    <div className="risk-spectrum">
      <div style={{ display: "flex", height: 9, borderRadius: 6, overflow: "hidden", background: "var(--chart-grid)", gap: 2 }}>
        {bins.map((b, i) => (
          <div
            key={b.bin}
            title={`${b.bin}: ${b.cnt} patients`}
            style={{ width: `${(b.cnt / total) * 100}%`, background: palette[i % palette.length], transition: "width 0.4s ease" }}
          />
        ))}
      </div>
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginTop: 10 }}>
        {bins.map((b, i) => (
          <div key={b.bin} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5 }}>
            <span style={{ width: 8, height: 8, borderRadius: 2, background: palette[i % palette.length], display: "inline-block" }} />
            <span style={{ color: "var(--ink-secondary)" }}>{b.bin}</span>
            <strong className="num" style={{ fontWeight: 600 }}>{b.cnt}</strong>
          </div>
        ))}
      </div>
    </div>
  );
};

/** Minimal precision SVG risk gauge matching CapacityRing */
export const RiskPrecisionRing: React.FC<{ value: number; size?: number }> = ({ value, size = 60 }) => {
  const pct = Math.max(0, Math.min(1, value || 0));
  const r = 24;
  const circ = 2 * Math.PI * r;
  const offset = circ * (1 - pct);
  const stroke = pct >= 0.25 ? "var(--danger)" : pct >= 0.12 ? "var(--warn)" : "var(--mint)";
  return (
    <svg width={size} height={size} viewBox="0 0 60 60" aria-label={`${(pct * 100).toFixed(1)}% average risk`} style={{ flexShrink: 0 }}>
      <circle cx="30" cy="30" r={r} fill="none" stroke="var(--raised)" strokeWidth="5.5" />
      <circle
        cx="30"
        cy="30"
        r={r}
        fill="none"
        stroke={stroke}
        strokeWidth="5.5"
        strokeLinecap="round"
        strokeDasharray={circ}
        strokeDashoffset={offset}
        transform="rotate(-90 30 30)"
        style={{ transition: "stroke-dashoffset 0.55s ease" }}
      />
      <text x="30" y="34" textAnchor="middle" fontSize="11.5" fontWeight="700" fill="var(--ink)" className="mono">
        {Math.round(pct * 100)}%
      </text>
    </svg>
  );
};

/** Real backend 26-week discharge & readmission-risk trend SVG chart */
export const WeeklyTrendChart: React.FC<{
  weeks: { week: string; n_unique_entities: number; n_escalations: number; mean_calibrated_risk: number }[];
  selectedWeek: string;
}> = ({ weeks, selectedWeek }) => {
  if (!weeks || weeks.length === 0) return null;
  const maxPts = Math.max(1, ...weeks.map((w) => w.n_unique_entities));
  const yMax = Math.ceil(maxPts / 50) * 50 || maxPts;
  const w = 660;
  const h = 166;
  const padL = 38;
  const padR = 10;
  const padT = 14;
  const padB = 26;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const barW = Math.max(8, Math.floor(plotW / weeks.length) - 4);

  return (
    <div style={{ width: "100%", overflowX: "auto" }}>
      <svg viewBox={`0 0 ${w} ${h}`} style={{ width: "100%", minWidth: 440, height: "auto", display: "block" }} role="img" aria-label="26-week discharge volume chart">
        {[0, 0.5, 1].map((frac) => {
          const y = Math.round(padT + plotH - frac * plotH);
          const lbl = Math.round(frac * yMax);
          return (
            <g key={frac}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="var(--chart-grid)" strokeWidth="1" strokeDasharray={frac === 0 ? undefined : "3 3"} />
              <text x={padL - 8} y={y + 3.5} textAnchor="end" fontSize="10" fill="var(--chart-axis)" className="mono">
                {lbl}
              </text>
            </g>
          );
        })}
        {weeks.map((wk, idx) => {
          const x = padL + idx * (plotW / weeks.length) + 2;
          const barH = Math.max(3, Math.round((wk.n_unique_entities / yMax) * plotH));
          const y = padT + plotH - barH;
          const isSel = wk.week === selectedWeek;
          return (
            <g key={wk.week}>
              <rect
                x={x}
                y={y}
                width={barW}
                height={barH}
                rx="3"
                fill={isSel ? "var(--mint)" : "var(--chart-blue)"}
                fillOpacity={isSel ? 1 : 0.62}
              >
                <title>{`${wk.week}: ${wk.n_unique_entities} unique patients, ${wk.n_escalations} escalations`}</title>
              </rect>
              {idx % 4 === 0 || isSel ? (
                <text x={x + barW / 2} y={h - 7} textAnchor="middle" fontSize="9.5" fontWeight={isSel ? 700 : 400} fill={isSel ? "var(--ink)" : "var(--chart-axis)"} className="mono">
                  {wk.week.slice(5)}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
    </div>
  );
};
