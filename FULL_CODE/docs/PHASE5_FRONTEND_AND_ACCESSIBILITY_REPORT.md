> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# ZENITH'26 HC-03 — Phase 5 Frontend, Visual QA, Accessibility & Offline Launch Report

---

## 1. Frontend Architecture (`FULL_CODE/frontend/`)
- **Stack:** React 19 + TypeScript + Vite 6 + React Router 7 + TanStack Query 5 + Lucide React (100% locally bundled, zero CDN or external AI dependencies).
- **Design System (`src/styles/clinical.css`):** Deep navy navigation rail (`#0f2537`), restrained clinical teal accents (`#0d7377`), crisp white/neutral surfaces, tabular numbers, `4px` radii, accessible focus-visible outlines, and `prefers-reduced-motion` support.
- **Typed Backend Integration (`src/api/types.ts`, `src/api/client.ts`):** Connected to all 26 `/api/v1/*` endpoints with centralized Bearer auth, 401 session-expiry handling, and blob downloads for PDF/CSV.

---

## 2. Implemented Screens (10 Workspaces + Intelligence Drawer)
1. **Login (`/`)**: Local demo role selector (`care_coordinator`, `nurse`, `pharmacist`, `clinical_reviewer`, `admin`) with no hard-coded secrets in frontend source and clear synthetic-data notice.
2. **Operations Overview (`/`)**: Backend-derived KPIs (weekly unique patients, selected vs capacity, pending/assigned/deferred, simulated contacts, expected events) + 4 operational bar charts + prominent Call List CTA.
3. **Monday Morning Call List (`/call-list`)**: Compact 50-row clinical table, Operational (unique-patient, `HIGH`-dup collapsed) vs Official Scorer mode toggle, capacity input, waitlist tab, approve/lock workflow, 1-page PDF & CSV exports, and click-to-open **Patient Intelligence Drawer**.
4. **Patient Intelligence Drawer**: Calibrated risk vs raw score & duplicate harmonization delta, observed facts, TreeSHAP raw log-odds bars (non-causal), missing/uncertain info, safety/escalation banners, and clinician-reviewed intervention actions.
5. **Patient Registry (`/patients`)**: Server-side paginated search/filter/sort + 2 MB / 2,000-row synthetic CSV batch scoring.
6. **Care Workflow (`/workflow`)**: Status queue (`pending_review` → `approved` → `assigned` → `contact_attempted` → `completed` / `deferred` / `closed`) with server-validated transitions.
7. **Staff & Workload (`/staff`)**: 2 Nurses & 1 Pharmacist availability, role eligibility, unique patients vs total tasks, and deferred count.
8. **Impact Simulator (`/impact`)**: Live scenario calculator (`conservative`, `moderate`, `optimistic`, `custom`) with transparent formula and non-observed disclaimer.
9. **Fairness Observatory (`/fairness`)**: Labeled `protected_holdout` subgroup metrics (`age_band`, `sex`, `payer_type`), policy comparison, and unlabeled test demographic summary.
10. **Model Laboratory (`/model-lab`)**: CatBoost `h3_prod_v1.0.0` identity, SHA-256 checksum, Phase 1 leaderboard, locked evaluation, reproducibility commands, and live synthetic prediction playground.
11. **Configuration (`/config`) & Audit History (`/audit`)**: Surprise-challenge config preview/apply + SHA-256 hash-chained audit viewer.

---

## 3. Browser QA, Defects Found & Fixed
- **Verified in browser (`1440x900`, HTTP 200 across all API calls, 0 console errors):** Login, Operations Overview (5 KPIs + 4 charts), Monday Morning Call List generation (`WL-2025-11-24-operational`, 50 selected + 15 waitlist + 4 dups collapsed), Patient Intelligence Drawer (`IPD-6DJK3MO2`, `56.3%` calibrated risk, TreeSHAP bars, 3 interventions), Patient Registry, Care Workflow, Staff & Workload, Impact Simulator (`1300` patients, `212.019` risk sum, `28.623` moderate averted), and Fairness Observatory.
- **Defects caught & fixed:**
  1. Risk distribution bins sorted lexicographically (`5-10%` at bottom) → fixed SQL `ORDER BY MIN(calibrated_risk_score) ASC` in `service.py`.
  2. Two long bar labels truncated in `SimpleBars.tsx` → widened label track to `minmax(150px, 235px)`.
  3. 1-page Call List PDF clipped rows 47–50 at footer → adjusted axes bounds (`[0.02, 0.055, 0.96, 0.845]`) and table scale (`0.76`) in `call_list.py` so all 50 rows fit cleanly above the footer.
- *Limitation:* The IDE's built-in `webview_browser` host timed out on `/model-lab` during the second pass; `/model-lab`, `/config`, `/audit`, and `test_phase4.py` are verified via `TestClient` + `Vitest` + `vite build`.

---

## 4. Accessibility & Offline Launch
- **Accessibility:** Semantic `<nav>`, `<main>`, `<header>`, `role="dialog"`, `role="alert"`, `role="status"`, `<label htmlFor>`, keyboard focus outlines, non-color status badges (text + icon), and `prefers-reduced-motion`.
- **Single-Command Offline Launch:** `python FULL_CODE/scripts/launch_app.py` validates datasets, model checksums, and `FULL_CODE/frontend/dist/index.html`, starts FastAPI serving both `/api/v1/*` and the production SPA on `127.0.0.1:8000` (configurable via `H3_PORT`), and opens the browser.
