> **Historical record.** Contains results or references from model `h3_prod_v1.0.0`. See the [current model card](FINAL_MODEL_CARD.md) for `h3_prod_v1.1.0`.

# Final Release Report — ZENITH'26 HC-03

- **Status:** **GO — Release Ready**
- **Model:** `h3_prod_v1.0.0` (`0684f7f5f38fd3198e32f718fb006c382f9a0fbd4adaffce90659c4bf219ea7d`)
- **Submission CSV:** `e13f86062118b378ede48b06370467cd79d1393cebbe30471bd951e9dfdeefae` (`5,486` rows)
- **Evaluator:** `85aa5ffbd6c48e58c98b0637046f2dd62085fc8eca5f35473b1ae707a49c84ffbe63` (untouched)
- **Locked Holdout (Semi-Independent):** Primary `0.492326` vs baseline `0.404629`; AUC-PR `0.228145`; Recall@50 `0.575924`; ECE `0.014651`; ROC-AUC `0.778105`; Brier `0.064579`. Hidden test score is unknown.
- **Phase 7 Enhancements:**
  1. Fixed `390x844` mobile horizontal overflow (`scrollWidth: 390`, `hasOverflow: false`).
  2. Initialized Git repository with verified `.gitignore` exclusions (`H3_30Day_Readmission_Risk/`, `data/`, `models/`, `.env`, `.venv/`, `node_modules/`).
  3. Completed genuine fresh-clone reconstruction (`npm ci`, `vite build`, `pip install -r FULL_CODE\requirements-lock.txt`, `phase2_finalize`, `MAX_ABS_DIFF: 0.0`, `4 passed` in `test_phase6.py`).
  4. Verified offline operation using browser-level network isolation and proxy-based testing (`0` external requests).
  5. Added Windows one-command launcher (`FULL_CODE/launch_demo.bat`), portable root `README.md`, and complete team/jury preparation package.
