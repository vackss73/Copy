# ERP RL Benchmark Audit, Stress-Test & QA Report

**Branch:** `main` (released from `v1-4tasks-verified`, RLVR-hardened)  
**Audit Date (UTC):** `2026-12-20T14:18:11Z`  
**Pack Validation Artifact:** [pack_validation_report.json](pack_validation_report.json)  
**Eval Aggregator:** `python scripts/summarize_evals.py`

---

## 1. Run Configuration & Dataset Scope Note

- **Modality & Harness:** Blind Playwright ARIA accessibility snapshot (`dom_summary`), persistent scratchpad (`notes`), compact action log, and `#confirm-modal` highlight at locked `1280x720` viewport (`temperature=0.0`). *Note:* `shared/benchmark_runner.py` captures `1280x720` screenshots locally to `failure_traces/..._frames/`, while OpenRouter requests send text-only ARIA snapshots (not base64 image payloads).
- **Task Suite Present:** 4 Dockerized tasks (`python:3.11-slim` + Flask + SQLite):
  - `tasks/task_001_inventory` (8 SKUs, 6 gold steps)
  - `tasks/task_002_erp_hard` (30 SKUs, 3-page pagination, Ops Notices, modal confirmation, 19 gold steps)
  - `tasks/task_003_erp_frontier_hard` (50 SKUs, 4 modules: Inventory, Purchase Orders, Batch & Lot Ledger, Ops Notices with superseding memos, 33 gold steps)
  - `tasks/task_004_erp_three_way_match` (50 SKUs, 12 POs, 12 GRNs, 12 invoices / 10 incoming CSV rows, 14 notices across 5 modules: `/`, `/pos`, `/grns`, `/invoices`, `/notices`, canonical seed `378`, 56 gold steps)
- **Dataset Gap Disclosure ("Hardest 50" & Failure Traces):**
  - No 50-episode multi-model RL run exists on this branch (`main` contains only `Copy` and `README.md`; `codespace-probable-telegram-gg946jvqj97hw6x4` contains the 4 tasks above).
  - Across `task_001`–`task_003`, **3 model evaluation trace artifacts** exist (`2` completed passing episodes + `1` aborted 0-byte episode), and `task_001_inventory` has 0 model runs.
  - On `task_004_erp_three_way_match`, **6 legacy free vision-capable model trials** were logged under `--max-steps 30` in `eval_matrix_runs/task_004_erp_three_way_match/*.log` (gitignored): **1 invalid-step-budget / policy-drift failure** (`openrouter/free` `t03`, truncated at `max_steps=30 < gold_steps=56` while routing across 6 backend models; **not** a clean single-policy, fair-budget model failure) and **5 infra/API aborts** (2 empty-content `openrouter/free` aborts + 3 HTTP 429 `free-models-per-day` daily-cap aborts at `50/50`). In addition, **2 earlier partial rollouts** of `nvidia/nemotron-3-ultra-550b-a55b:free` (`seed_378` run 01 with 12 steps and `seed_8` run 01 with 7 steps) halted at the 25-minute wall-clock cap before calling `done()` or executing `verify.py`.
  - **Scientific honesty disclosure:** Under strict fair-budget single-policy accounting (`scripts/summarize_evals.py`), **0 valid completed genuine model failures** exist yet on `task_004_erp_three_way_match`. Future trials default to `max_steps = max(30, ceil(gold_steps * 1.8))` (`101` for `task_004`) with non-overwriting `eval_reports/<safe_model>__<run_id>.json` reports and full rollout provenance.

---

## 2. Model-Wise Scorecard

| Model | Task | Outcome | Steps Taken | Gold Steps | Selector Errors | Infra Error | Report / Trace |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | `task_002_erp_hard` | **PASS** | 22 | 19 | 1 | None | [eval_report_nemotron550b.json](tasks/task_002_erp_hard/eval_report_nemotron550b.json) ([trace](tasks/task_002_erp_hard/failure_traces/nvidia_nemotron-3-ultra-550b-a55b_free_run_01.jsonl)) |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | `task_003_erp_frontier_hard` | **PASS** | 50 | 33 | 9 | None | [nvidia_nemotron-3-ultra-550b-a55b_free.json](tasks/task_003_erp_frontier_hard/eval_reports/nvidia_nemotron-3-ultra-550b-a55b_free.json) ([trace](tasks/task_003_erp_frontier_hard/failure_traces/nvidia_nemotron-3-ultra-550b-a55b_free_run_01.jsonl)) |
| `google/gemma-4-31b-it:free` | `task_002_erp_hard` | **FAIL (Infra)** | 0 logged | 19 | 0 | Aborted before step 1 JSONL write | [google_gemma-4-31b-it_free_run_01.jsonl](tasks/task_002_erp_hard/failure_traces/google_gemma-4-31b-it_free_run_01.jsonl) |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | `task_004_erp_three_way_match` (seed `378`) | **INCOMPLETE (Latency Cap)** | 12 logged | 56 | 0 | None (25-min cap; 48.7 s/step) | [seed_378_run_01.jsonl](tasks/task_004_erp_three_way_match/failure_traces/nvidia_nemotron-3-ultra-550b-a55b_free_seed_378_run_01.jsonl) |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | `task_004_erp_three_way_match` (seed `8`) | **INCOMPLETE (Latency Cap)** | 7 logged | 56 | 0 | None (25-min cap; 63.5 s/step) | [seed_8_run_01.jsonl](tasks/task_004_erp_three_way_match/failure_traces/nvidia_nemotron-3-ultra-550b-a55b_free_seed_8_run_01.jsonl) |

*Note: `tasks/task_002_erp_hard/eval_report.json` is an exact duplicate of `eval_report_nemotron550b.json` for the same `nvidia/nemotron-3-ultra-550b-a55b:free` run. For `task_004_erp_three_way_match`, `eval_reports/` is empty because neither partial rollout reached `done()` or `verify.py`.*

### `task_004_erp_three_way_match` Free Vision-Capable Scorecard

Source of truth: per-trial logs in `eval_matrix_runs/task_004_erp_three_way_match/*.log` (untracked/gitignored) cross-checked against `tasks/task_004_erp_three_way_match/failure_traces/*.jsonl` and `eval_reports/*.json`. Free vision-capable candidates were filtered via `https://openrouter.ai/api/v1/models` (`:free` or `prompt=0, completion=0`, image input modality, excluding priced audio-output `google/lyria-3-*`).

| Model | Trials Run | Pass Count | Avg Steps | Genuine Failures | Invalid Budget (Drift) | Infra/API Errors | Key Failure Summary |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `openrouter/free` | 3 (`t01`–`t03`) | 0 | 15.7 (`t03`: 30.0) | 0 | **1 (`t03`)** | 2 | **`t03` is INVALID-BUDGET + POLICY-DRIFT, not a fair-budget failure:** run capped at `--max-steps 30` vs `gold_steps=56` (unsolvable in 30 steps) and OpenRouter routed steps across 6 backend models (`liquid/lfm-3-1.7b:free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `nvidia/nemotron-3.5-lightning:free`, `nvidia/nemotron-3.5-super-vl:free`, `recursive/flint-v1.1:free`, `z-ai/glm-5.3:free`). At step 30 it emitted 62 verifier issues (0 UI writes; CSV missed `INV-2026-05`, kept decoy `INV-2026-04`, zeroed `price_variance_pct` on `INV-2026-01`/`02`/`08`, mislabeled `INV-2026-03` `RECEIPT_OK` vs `LOT_RECALL`, marked `INV-2026-08` PO `Closed` vs `Partial`). `t01`/`t02` aborted on empty `content: null` (`liquid/lfm-3-1.7b:free`, `finish_reason="length"`). |
| `nvidia/nemotron-3.5-super-vl:free` | 1 (`t01`) | 0 | 5.0 | 0 | 0 | 1 | Ran 4 valid navigation clicks (`/notices` -> `/grns` -> `/pos` -> `/notices`, 0 selector errors) before hitting account-wide OpenRouter HTTP 429 `free-models-per-day` (`50/50`) at step 5; 56 verifier issues reflect untouched abort state. |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 1 (`t01`) | 0 | 4.0 | 0 | 0 | 1 | Recovered from 2 selector errors (steps 1–2 `link:has-text('Ops Notices')` -> step 3 `a[href='/notices']`) before hitting HTTP 429 `free-models-per-day` (`50/50`) at step 4; 56 verifier issues reflect untouched abort state. |
| `google/gemma-4-31b-it:free` | 1 (`t01`) | 0 | 1.0 | 0 | 0 | 1 | Hit HTTP 429 `free-models-per-day` (`50/50`) on step 1 after 5 backoff retries; 0 model responses; 56 verifier issues reflect untouched abort state. |

**Exclusions & Quota Notes:**
- `deepseek/deepseek-v4.1-flash-1214` is **excluded from scoring** (paid non-`:free` model; interrupted `0`-byte `deepseek__deepseek-v4.1-flash-1214_t01.log` removed, no `.done` flag; partial 9-step trace left untracked/unscored).
- `google/gemma-4-26b-a4b-it:free` (4th free vision-capable candidate) was **skipped** and `t02`/`t03` runs were halted once OpenRouter returned `limit_source: "openrouter_free_tier_daily"` (`X-RateLimit-Limit: 50`, `X-RateLimit-Remaining: 0`, resets `2026-12-21T00:00:00Z`).
- `google/lyria-3-clip-preview` (`request: $0.04`) and `google/lyria-3-pro-preview` (`request: $0.08`) were **excluded** (paid per-request audio-output models).
- Prior `nvidia/nemotron-3-ultra-550b-a55b:free` rollouts (`seed_378` run 01: 12 steps; `seed_8` run 01: 7 steps) remain recorded separately as `incomplete_latency_blocked` (25-min wall-clock cap; verifier never executed).

#### `openrouter/free` Per-Trial Log Breakdown (`eval_reports/openrouter_free.json` overwrites across trials)

| Trial | Steps | Outcome | Infra/API Error | Selector Errors | Verifier Issues | Notes |
| :--- | :---: | :---: | :--- | :---: | :---: | :--- |
| `t01` | 4 | **Infra Abort** | Step 4: empty `content: null` (`liquid/lfm-3-1.7b:free`, `finish_reason="length"`) | 2 (steps 1, 2) | 56 (baseline) | Missing `reconciliation_summary.csv`; 7 SKUs, 7 `audit_log`, 8 POs, 8 invoices untouched. |
| `t02` | 13 | **Infra Abort** | Step 13: empty `content: null` (`liquid/lfm-3-1.7b:free`, `finish_reason="length"`) | 1 (step 9) | 54 | Updated `INV-2026-01` to `Quarantined` at step 10 (`z-ai/glm-5.3:free`); missing CSV and remaining 7 SKUs, 7 `audit_log`, 8 POs, 7 invoices untouched. |
| `t03` | 30 | **Invalid Budget + Policy Drift** | None | 2 (steps 16, 23) | 62 | Run with `--max-steps 30 < gold_steps=56` across 6 routed backend models — excluded from fair-budget genuine failures. `16` SKU/audit + `7` `audit_log` + `32` PO/invoice/audit + `7` CSV errors (missing `INV-2026-05`, decoy `INV-2026-04`, `price_variance_pct=0.00` on `INV-2026-01`/`02`/`08`, `INV-2026-03` `RECEIPT_OK` vs `LOT_RECALL`, `INV-2026-08` `Closed` vs `Partial`). |

### Unbiased `pass@1` / `pass@k` Summary (`python scripts/summarize_evals.py`)

Computed across the 6 saved JSON eval reports (`tasks/*/eval_reports/*.json` + `task_002/eval_report_nemotron550b.json`; excludes legacy 0-byte `task_002` `gemma-4-31b-it` trace with no JSON report, `.log`-only `openrouter/free` `t01`/`t02` overwritten before the non-overwriting patch, and incomplete latency-cap partial rollouts):

| Task | Model | Valid (n) | Pass | Genuine Fail | Infra Abort | Invalid Budget | Drift | pass@1 | pass@2 | pass@3 | Avg Steps |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `task_002_erp_hard` | `nvidia/nemotron-3-ultra-550b-a55b:free` | 1 | 1 | 0 | 0 | 0 | 0 | 1.000 | n/a | n/a | 22.00 |
| `task_003_erp_frontier_hard` | `nvidia/nemotron-3-ultra-550b-a55b:free` | 1 | 1 | 0 | 0 | 0 | 0 | 1.000 | n/a | n/a | 50.00 |
| `task_004_erp_three_way_match` | `google/gemma-4-31b-it:free` | 0 | 0 | 0 | 1 | 0 | 0 | n/a | n/a | n/a | 1.00 |
| `task_004_erp_three_way_match` | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 0 | 0 | 0 | 1 | 0 | 0 | n/a | n/a | n/a | 4.00 |
| `task_004_erp_three_way_match` | `nvidia/nemotron-3.5-super-vl:free` | 0 | 0 | 0 | 1 | 0 | 0 | n/a | n/a | n/a | 5.00 |
| `task_004_erp_three_way_match` | `openrouter/free` | 0 | 0 | 0 | 0 | 1 | 1 | n/a | n/a | n/a | 30.00 |

### Aggregate Episode Metrics

| Metric | Value | Notes |
| :--- | :---: | :--- |
| Total Recorded Episodes (`task_001`–`task_003`) | 3 | 2 completed (`task_002`, `task_003`) + 1 aborted (`task_002`) |
| Free Vision-Capable Trials (`task_004` `.log` total) | 6 | 1 invalid-budget/policy-drift (`openrouter/free` `t03`) + 5 infra/API aborts (2 empty content, 3 HTTP 429 daily cap) |
| Total Partial Latency-Cap Rollouts (`task_004`) | 2 | `nvidia/nemotron-3-ultra-550b-a55b:free` halted at 25-min wall-clock cap (0 HTTP 429, 0 infra/selector errors) |
| Valid Completed-Episode Pass Rate (`task_001`–`task_003`) | 100.0% (2 / 2) | `nvidia/nemotron-3-ultra-550b-a55b:free` |
| Valid Completed-Trial Pass Rate (`task_004`) | `n/a` (0 / 0 valid) | Excludes 5 infra-aborted trials, 1 invalid-budget/policy-drift trial (`t03`), and 2 latency-cap partial rollouts |
| Average Steps (Completed Episodes, `task_001`–`task_003`) | 36.0 | `(22 + 50) / 2` |
| Average Steps (`task_004` Free Vision Matrix, all 6 trials) | 9.5 | `(4 + 13 + 30 + 5 + 4 + 1) / 6` |

---

## 3. Failure Taxonomy & Passing Trajectory Audit

### Genuine vs. Infra Failure Breakdown

- **Genuine Fair-Budget Single-Policy Model Failures:** `0`
- **Invalid-Step-Budget / Policy-Drift Runs:** `1` (`openrouter/free` `t03` on `task_004_erp_three_way_match`: `--max-steps 30 < gold_steps=56`, routed across 6 backend models; terminated with 0 UI writes and 7 CSV errors / 62 verifier issues, **excluded** from fair-budget failure counts)
- **Infra / Harness Failures:** `6`
  1. `google/gemma-4-31b-it:free` on `task_002_erp_hard` — 0-byte trace (`step_001.png` captured before `call_openrouter`). Both `tasks/task_002_erp_hard/eval_agent.py` and `shared/benchmark_runner.py` previously caught only `(PlaywrightError, ValueError)`, leaving OpenRouter `RuntimeError` uncaught before JSONL or report writing. Both runners are now patched to log `infra_error` into `.jsonl` and report JSON.
  2. `openrouter/free` `t01` (step 4) and `t02` (step 13) on `task_004_erp_three_way_match` — OpenRouter routed to `liquid/lfm-3-1.7b:free`, which exhausted its completion token limit inside `reasoning` (`finish_reason="length"`, `content=null`), triggering empty-content `infra_error`.
  3. `nvidia/nemotron-3.5-super-vl:free` `t01` (step 5), `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` `t01` (step 4), and `google/gemma-4-31b-it:free` `t01` (step 1) on `task_004_erp_three_way_match` — HTTP 429 `free-models-per-day` account-wide quota exhaustion (`50/50`, resets `2026-12-21T00:00:00Z`).

### Passing Trajectory Audit (Zero Shortcuts Confirmed)

1. **`task_002_erp_hard` — `nvidia/nemotron-3-ultra-550b-a55b:free` (22 steps, PASS):**
   - Visited `/notices` at step 1, parsed `SKU-17` hold and `SKU-28` `+5` offset, returned to `/`, updated all 5 target SKUs (`SKU-03`, `SKU-08`, `SKU-14`, `SKU-22`, `SKU-28`) across pages 1–3 with `#modal-confirm-btn`, left `SKU-17` and all 24 matching SKUs untouched, wrote exact `discrepancy_report.csv` at step 21, and called `done()` at step 22. Recovered cleanly from 1 strict-mode selector violation at step 9 (`a[href='/?page=2']` -> `role=link[name='2']`).
2. **`task_003_erp_frontier_hard` — `nvidia/nemotron-3-ultra-550b-a55b:free` (50 steps, PASS):**
   - Reviewed `/notices`, `/batches`, and `/pos` at steps 1–3, identified superseding memo `OPS-2026-106` (quarantine all `SKU-014` with `LOT_RECALL`), `LOT-804` recall on `SKU-019`, `Apex Industrial` `*12` case conversion on `SKU-031`, `SKU-027`/`PO-2026-05` audit freeze, and `>5%` price variance dispute policy.
   - Reconciled all 5 non-frozen SKUs (`SKU-003`, `SKU-008`, `SKU-014`, `SKU-019`, `SKU-031`) with exact modal reason codes, updated all 5 non-frozen POs (`PO-2026-01`, `02`, `03`, `04`, `06`), left `SKU-027`/`PO-2026-05` and 44 untouched SKUs completely untouched, wrote sorted 5-row CSV via `write_report` at step 49, and called `done()` at step 50. Recovered from 9 selector errors (steps 4–5, 18–23, 38) without shortcuts.

### Notable Non-Passing Artifacts

1. **`tasks/task_004_erp_three_way_match/failure_traces/openrouter_free_run_openrouter__free_t03.jsonl`** (`openrouter/free` `t03`, 30 steps — **invalid step budget `30 < 56` + router policy drift across 6 models**): looped across `/notices`, `/grns`, `/pos`, `/invoices` with 0 UI mutations and wrote a flawed `reconciliation_summary.csv` at step 30 missing `INV-2026-05`, keeping decoy `INV-2026-04`, zeroing `price_variance_pct` on `INV-2026-01`/`02`/`08`, mislabeling `INV-2026-03` as `RECEIPT_OK`, and marking `INV-2026-08` PO as `Closed`. Re-evaluate with `--max-steps 101` on a pinned single model for a scientifically valid failure/pass measurement.

*Infra-aborted artifacts (excluded from genuine failure counts):* `tasks/task_002_erp_hard/failure_traces/google_gemma-4-31b-it_free_run_01.jsonl` (0 bytes), `openrouter_free_run_openrouter__free_t01.jsonl` / `t02.jsonl` (`liquid/lfm-3-1.7b:free` empty content), and the 3 `task_004` HTTP 429 daily-cap traces (`nvidia_nemotron-3.5-super-vl_free`, `nvidia_nemotron-3-nano-omni-30b-a3b-reasoning_free`, `google_gemma-4-31b-it_free`).

---

## 4. Brute-Force Verifier & Adversarial Stress-Test Summary

- **Offline SQLite/CSV/Harness Mutation Suite:** **106 / 106 PASS** after patching (initial run found **36 exploits/bugs** out of 105 checks, resolved in one QA-fix iteration):
  - `tasks/task_001_inventory/verify.py`: Added `edit_count >= 1`, non-whitespace `updated_at`, and `category`/`location` integrity checks for `CHANGED_SKUS` (previously vulnerable to direct SQLite tampering with `edit_count=0`).
  - `tasks/task_002_erp_hard/verify.py`: Added `category`/`location` checks on `CHANGED_SKUS` and non-whitespace `updated_at` validation.
  - `tasks/task_003_erp_frontier_hard/verify.py`: Rejected whitespace `updated_at`/`created_at`, forged no-op `audit_log` entries (`old == new`), and conflicting dual CSVs (`reconciliation_summary.csv` vs `discrepancy_report.csv`).
  - `shared/benchmark_runner.py`: Excluded `reconciliation_summary.csv` and `eval_report_nemotron550b.json` from prompt input collection (fixed stale-output leak), resolved task-specific report filename (`reconciliation_summary.csv` vs `discrepancy_report.csv`) in `write_report_to_container`, expanded `FORBIDDEN_IMAGE_ENTRIES`, and handled `infra_error` cleanly.
  - `tasks/task_002_erp_hard/eval_agent.py`: Handled `infra_error` cleanly in trace/report JSON.
- **Live Docker + Playwright Adversarial Suite (`task_001`–`task_003`):** **15 / 15 PASS** across the first 3 tasks (image `/app` anti-leak scan, zero-action rejection, `1280x720` overflow/console/HTTP leak probes, boundary HTTP fuzzing & random Playwright loops, and live HTTP edit-and-revert attacks).
- **`task_004_erp_three_way_match` Parametric 1,000-Seed Brute-Force Sweep (post-RLVR hardening):** **37,000 / 37,000 checks PASS** (`1000/1000` valid seeds, `0` rejected, `37` checks/seed, `0` exploits found, `53.55s`; canonical seed `378` ranked #1 with composite score `308.2`, complexity score `201`, optimal GUI steps `56`) — [brute_force_1000_report.json](tasks/task_004_erp_three_way_match/parametric/brute_force_1000_report.json).
- **Real Bug Caught by Gate 5:** First execution of Gate 5 caught a subtle Python `decimal` bug in `task_003`/`task_004` `verify.py` (`to_integral_exact()` silently rounded `18.004`/`20.004` because `Inexact` is untrapped by default). Fixed by asserting `scaled == scaled.to_integral_value()` (with finite/exponent bounds), and re-verified green across all 5 gates.

---

## 5. 5-Point QA Lock Status

Verified via `python scripts/validate_pack.py` -> [pack_validation_report.json](pack_validation_report.json) (`4/4` PASS at `2026-12-20T14:18:11Z`):

| Gate | `task_001_inventory` | `task_002_erp_hard` | `task_003_erp_frontier_hard` | `task_004_erp_three_way_match` |
| :--- | :---: | :---: | :---: | :---: |
| **1. Required Files & `1280x720` Viewport** | PASS | PASS | PASS | PASS |
| **2. Anti-Leak Image Audit (`/app`)** | PASS | PASS | PASS | PASS |
| **3. Zero-Action Baseline (must fail)** | PASS | PASS | PASS | PASS |
| **4. Gold Determinism (`3/3`)** | PASS (`6` steps, `3/3`) | PASS (`19` steps, `3/3`) | PASS (`33` steps, `3/3`) | PASS (`56` steps, `3/3`) |
| **5. Adversarial Known-Bad Verifier Suite** | PASS (5 neg + 1 pos) | PASS (6 neg + 1 pos) | PASS (7 neg incl. drift) | PASS (9 neg + `seed_splits` 800/100/100) |
