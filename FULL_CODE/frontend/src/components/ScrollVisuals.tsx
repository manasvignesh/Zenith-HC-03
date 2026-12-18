import React from "react";
import { motion, useScroll, useSpring, useTransform } from "framer-motion";
import { prefersReducedMotion } from "./reactbits/MotionPrimitives";

export const ScrollFlowBackdrop: React.FC = () => {
  const reduced = prefersReducedMotion();
  const { scrollYProgress } = useScroll();
  const smooth = useSpring(scrollYProgress, { stiffness: 85, damping: 24, restDelta: 0.001 });

  const shiftX1 = useTransform(smooth, [0, 1], reduced ? [0, 0] : [-120, 220]);
  const shiftY1 = useTransform(smooth, [0, 1], reduced ? [0, 0] : [-60, 180]);
  const orbScale = useTransform(smooth, [0, 0.5, 1], reduced ? [1, 1, 1] : [1, 1.18, 1.05]);

  return (
    <div
      aria-hidden="true"
      style={{
        position: "fixed",
        inset: 0,
        pointerEvents: "none",
        zIndex: 1,
        overflow: "hidden",
      }}
    >
      {/* Richer layered botanical gradients that shift gently with scroll (no background lines) */}
      <motion.div
        style={{
          position: "absolute",
          inset: "-12%",
          scale: orbScale,
          x: shiftX1,
          y: shiftY1,
          background:
            "radial-gradient(640px circle at 82% 18%, rgba(179, 201, 214, 0.42), transparent 62%), radial-gradient(580px circle at 16% 68%, rgba(152, 170, 157, 0.34), transparent 64%), radial-gradient(520px circle at 54% 92%, rgba(105, 124, 112, 0.22), transparent 66%)",
        }}
      />
    </div>
  );
};

export const HeroForecastVisual: React.FC = () => {
  const reduced = prefersReducedMotion();

  return (
    <motion.div
      className="glass-panel"
      initial={reduced ? undefined : { opacity: 0, y: 20 }}
      animate={reduced ? undefined : { opacity: 1, y: 0 }}
      transition={{ duration: 0.6, delay: 0.14 }}
      whileHover={reduced ? undefined : { y: -4 }}
      style={{
        padding: "16px 18px",
        maxWidth: 460,
        marginLeft: "auto",
        width: "100%",
        borderRadius: 14,
        background: "linear-gradient(165deg, var(--surface) 0%, var(--raised) 100%)",
        border: "1px solid rgba(105, 124, 112, 0.24)",
        boxShadow: "0 20px 40px -24px rgba(45, 53, 54, 0.16)",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
        <span className="mono" style={{ fontSize: 10, fontWeight: 600, color: "var(--moss)", letterSpacing: "0.08em" }}>
          LUMERA // DISCHARGE TRIAGE
        </span>
        <span className="badge badge-teal mono" style={{ fontSize: 9.5, padding: "2px 8px" }}>
          ● h3_prod_v1.1.0
        </span>
      </div>

      {/* Compact Rectangular Risk Bands */}
      <div
        style={{
          padding: "10px 12px",
          marginBottom: 8,
          borderRadius: 10,
          background: "var(--surface)",
          border: "1px solid var(--chart-grid)",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 6 }}>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--soot)" }}>30-Day Risk Bands</span>
          <span className="mono" style={{ fontSize: 9.5, color: "var(--ink-muted)" }}>CALIBRATED</span>
        </div>

        <div style={{ display: "flex", height: 7, borderRadius: 4, overflow: "hidden", gap: 2, marginBottom: 6 }}>
          <div style={{ flex: 58, background: "var(--chart-blue)" }} />
          <div style={{ flex: 28, background: "var(--chart-teal)" }} />
          <div style={{ flex: 14, background: "var(--chart-red)" }} />
        </div>

        <div className="mono" style={{ display: "flex", justifyContent: "space-between", fontSize: 9.5, color: "var(--ink-secondary)" }}>
          <span>Low &lt;12%</span>
          <span>Mod 12–25%</span>
          <span style={{ color: "var(--chart-red)", fontWeight: 600 }}>High ≥25%</span>
        </div>
      </div>

      {/* Compact Rectangular Weekly Outreach Cap */}
      <div
        style={{
          padding: "10px 12px",
          marginBottom: 8,
          borderRadius: 10,
          background: "var(--surface)",
          border: "1px solid var(--chart-grid)",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 6 }}>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--soot)" }}>Weekly Outreach Queue</span>
          <span className="mono" style={{ fontSize: 10, fontWeight: 600, color: "var(--chart-red)" }}>50 / wk cap</span>
        </div>
        <div style={{ height: 6, borderRadius: 4, background: "var(--chart-grid)", overflow: "hidden" }}>
          <motion.div
            initial={reduced ? undefined : { width: 0 }}
            animate={reduced ? undefined : { width: "24%" }}
            transition={{ duration: 0.9, delay: 0.3, ease: "easeOut" }}
            style={{ height: "100%", background: "linear-gradient(90deg, var(--mint), var(--chart-red))" }}
          />
        </div>
      </div>

      {/* Compact Rectangular Footer Strip */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 6 }}>
        {[
          { k: "TRAIN", v: "20,044" },
          { k: "COHORT", v: "5,486" },
          { k: "SIGNALS", v: "95 Feats" },
        ].map((item) => (
          <div
            key={item.k}
            style={{
              padding: "6px 8px",
              textAlign: "center",
              borderRadius: 8,
              background: "var(--surface)",
              border: "1px solid rgba(45, 53, 54, 0.07)",
            }}
          >
            <div className="mono" style={{ fontSize: 8.5, color: "var(--ink-muted)" }}>{item.k}</div>
            <div style={{ fontSize: 11.5, fontWeight: 600, color: "var(--soot)", marginTop: 1 }}>{item.v}</div>
          </div>
        ))}
      </div>
    </motion.div>
  );
};

export { ScrollRiskHistogram, ScrollDriverBars, ScrollFairnessBars } from "./LandingCharts";
