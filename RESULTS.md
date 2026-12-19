# ERP RL Benchmark Audit, Stress-Test & QA Report

**Branch:** `codespace-probable-telegram-gg946jvqj97hw6x4` (audited from `66be091`)  
**Audit Date (UTC):** `2026-12-19T15:14:31Z`  
**Pack Validation Artifact:** [pack_validation_report.json](pack_validation_report.json)

---

## 1. Run Configuration & Dataset Scope Note

- **Modality & Harness:** Blind Playwright ARIA accessibility snapshot (`dom_summary`), persistent scratchpad (`notes`), compact action log, and `#confirm-modal` highlight at locked `1280x720` viewport (`temperature=0.0`).
- **Task Suite Present:** 3 Dockerized tasks (`python:3.11-slim` + Flask + SQLite):
  - `tasks/task_001_inventory` (8 SKUs, 6 gold steps)
  - `tasks/task_002_erp_hard` (30 SKUs, 3-page pagination, Ops Notices, modal confirmation, 19 gold steps)
  - `tasks/task_003_erp_frontier_hard` (50 SKUs, 4 modules: Inventory, Purchase Orders, Batch & Lot Ledger, Ops Notices with superseding memos, 33 gold steps)
- **Dataset Gap Disclosure ("Hardest 50" & Failure Traces):**
  - No 50-episode multi-model RL run exists on this branch (`main` contains only `Copy` and `README.md`; `codespace-probable-telegram-gg946jvqj97hw6x4` contains the 3 tasks above, where `task_003_erp_frontier_hard` is a 50-SKU task with a 50-step model trace).
  - Only **3 model evaluation trace artifacts** exist across the repo (`2` completed passing episodes + `1` aborted 0-byte episode), and `task_001_inventory` has 0 model runs.
  - Because **0 completed model failure episodes** exist on record, a "top 3 cleanest model failure traces" list cannot be populated from existing data.

---

## 2. Model-Wise Scorecard

| Model | Task | Outcome | Steps Taken | Gold Steps | Selector Errors | Infra Error | Report / Trace |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | `task_002_erp_hard` | **PASS** | 22 | 19 | 1 | None | [eval_report_nemotron550b.json](tasks/task_002_erp_hard/eval_report_nemotron550b.json) ([trace](tasks/task_002_erp_hard/failure_traces/nvidia_nemotron-3-ultra-550b-a55b_free_run_01.jsonl)) |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | `task_003_erp_frontier_hard` | **PASS** | 50 | 33 | 9 | None | [nvidia_nemotron-3-ultra-550b-a55b_free.json](tasks/task_003_erp_frontier_hard/eval_reports/nvidia_nemotron-3-ultra-550b-a55b_free.json) ([trace](tasks/task_003_erp_frontier_hard/failure_traces/nvidia_nemotron-3-ultra-550b-a55b_free_run_01.jsonl)) |
| `google/gemma-4-31b-it:free` | `task_002_erp_hard` | **FAIL (Infra)** | 0 logged | 19 | 0 | Aborted before step 1 JSONL write | [google_gemma-4-31b-it_free_run_01.jsonl](tasks/task_002_erp_hard/failure_traces/google_gemma-4-31b-it_free_run_01.jsonl) |

*Note: `tasks/task_002_erp_hard/eval_report.json` is an exact duplicate of `eval_report_nemotron550b.json` for the same `nvidia/nemotron-3-ultra-550b-a55b:free` run.*

### Aggregate Episode Metrics

| Metric | Value | Notes |
| :--- | :---: | :--- |
| Total Recorded Episodes | 3 | 2 completed (`task_002`, `task_003`) + 1 aborted (`task_002`) |
| Completed-Episode Pass Rate | 100.0% (2 / 2) | `nvidia/nemotron-3-ultra-550b-a55b:free` |
| Overall Pass Rate (incl. Aborted Infra Run) | 66.7% (2 / 3) | Includes 0-byte `google/gemma-4-31b-it:free` run |
| Average Steps (Completed Episodes) | 36.0 | `(22 + 50) / 2` |
| Average Steps (All 3 Trace Artifacts) | 24.0 | `(22 + 50 + 0) / 3` |

---

## 3. Failure Taxonomy & Passing Trajectory Audit

### Genuine vs. Infra Failure Breakdown

- **Genuine Model Reasoning / Execution Failures:** `0`
- **Infra / Harness Failures:** `1` (`google/gemma-4-31b-it:free` on `task_002_erp_hard`)
  - **Root Cause:** `tasks/task_002_erp_hard/failure_traces/google_gemma-4-31b-it_free_run_01.jsonl` is 0 bytes (with a single `1280x720` `step_001.png` captured before `call_openrouter`). Both `tasks/task_002_erp_hard/eval_agent.py` and `shared/benchmark_runner.py` previously caught only `(PlaywrightError, ValueError)`, leaving OpenRouter `RuntimeError` (HTTP 429/5xx/400/network) uncaught before JSONL or report writing. Both runners are now patched to log `infra_error` into `.jsonl` and report JSON.

### Passing Trajectory Audit (Zero Shortcuts Confirmed)

1. **`task_002_erp_hard` — `nvidia/nemotron-3-ultra-550b-a55b:free` (22 steps, PASS):**
   - Visited `/notices` at step 1, parsed `SKU-17` hold and `SKU-28` `+5` offset, returned to `/`, updated all 5 target SKUs (`SKU-03`, `SKU-08`, `SKU-14`, `SKU-22`, `SKU-28`) across pages 1–3 with `#modal-confirm-btn`, left `SKU-17` and all 24 matching SKUs untouched, wrote exact `discrepancy_report.csv` at step 21, and called `done()` at step 22. Recovered cleanly from 1 strict-mode selector violation at step 9 (`a[href='/?page=2']` -> `role=link[name='2']`).
2. **`task_003_erp_frontier_hard` — `nvidia/nemotron-3-ultra-550b-a55b:free` (50 steps, PASS):**
   - Reviewed `/notices`, `/batches`, and `/pos` at steps 1–3, identified superseding memo `OPS-2026-106` (quarantine all `SKU-014` with `LOT_RECALL`), `LOT-804` recall on `SKU-019`, `Apex Industrial` `*12` case conversion on `SKU-031`, `SKU-027`/`PO-2026-05` audit freeze, and `>5%` price variance dispute policy.
   - Reconciled all 5 non-frozen SKUs (`SKU-003`, `SKU-008`, `SKU-014`, `SKU-019`, `SKU-031`) with exact modal reason codes, updated all 5 non-frozen POs (`PO-2026-01`, `02`, `03`, `04`, `06`), left `SKU-027`/`PO-2026-05` and 44 untouched SKUs completely untouched, wrote sorted 5-row CSV via `write_report` at step 49, and called `done()` at step 50. Recovered from 9 selector errors (steps 4–5, 18–23, 38) without shortcuts.

### Top Cleanest Model Failure Traces

- **None available (0 completed model failure traces in repo).** The only failed artifact is the 0-byte infra-aborted trace:
  1. `tasks/task_002_erp_hard/failure_traces/google_gemma-4-31b-it_free_run_01.jsonl` (0 bytes; infra/API abort before step 1 JSONL entry).

---

## 4. Brute-Force Verifier & Adversarial Stress-Test Summary

- **Offline SQLite/CSV/Harness Mutation Suite:** **106 / 106 PASS** after patching (initial run found **36 exploits/bugs** out of 105 checks, resolved in one QA-fix iteration):
  - `tasks/task_001_inventory/verify.py`: Added `edit_count >= 1`, non-whitespace `updated_at`, and `category`/`location` integrity checks for `CHANGED_SKUS` (previously vulnerable to direct SQLite tampering with `edit_count=0`).
  - `tasks/task_002_erp_hard/verify.py`: Added `category`/`location` checks on `CHANGED_SKUS` and non-whitespace `updated_at` validation.
  - `tasks/task_003_erp_frontier_hard/verify.py`: Rejected whitespace `updated_at`/`created_at`, forged no-op `audit_log` entries (`old == new`), and conflicting dual CSVs (`reconciliation_summary.csv` vs `discrepancy_report.csv`).
  - `shared/benchmark_runner.py`: Excluded `reconciliation_summary.csv` and `eval_report_nemotron550b.json` from prompt input collection (fixed stale-output leak), resolved task-specific report filename (`reconciliation_summary.csv` vs `discrepancy_report.csv`) in `write_report_to_container`, expanded `FORBIDDEN_IMAGE_ENTRIES`, and handled `infra_error` cleanly.
  - `tasks/task_002_erp_hard/eval_agent.py`: Handled `infra_error` cleanly in trace/report JSON.
- **Live Docker + Playwright Adversarial Suite:** **15 / 15 PASS** across all 3 tasks (image `/app` anti-leak scan, zero-action rejection, `1280x720` overflow/console/HTTP leak probes, boundary HTTP fuzzing & random Playwright loops, and live HTTP edit-and-revert attacks).

---

## 5. 4-Point QA Lock Status

Verified via `python3 scripts/validate_pack.py --all` -> [pack_validation_report.json](pack_validation_report.json):

| Gate | `task_001_inventory` | `task_002_erp_hard` | `task_003_erp_frontier_hard` |
| :--- | :---: | :---: | :---: |
| **1. Zero-Action Baseline (must fail)** | PASS | PASS | PASS |
| **2. Gold Determinism (`3/3`)** | PASS (`6` steps, `3/3`) | PASS (`19` steps, `3/3`) | PASS (`33` steps, `3/3`) |
| **3. Viewport (`1280x720` IHDR) & Anti-Leak (`/app`)** | PASS | PASS | PASS |
| **4. Verifier Robustness (Brute-Force + Live)** | PASS | PASS | PASS |
