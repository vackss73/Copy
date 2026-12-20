# ERP RL Sample Pack — Data Card

A self-contained, Dockerized Computer-Use RL benchmark pack evaluating autonomous web agents on realistic back-office ERP workflows. Each task ships with an isolated `python:3.11-slim` + Flask + SQLite container, deterministic grading (`verify.py`), a Playwright reference trajectory (`gold_solution/`), and automated QA/evaluation tooling.

---

## 1. Pack Architecture

```text
.
├── DATACARD.md                 # Sample Pack documentation, roadmap, and benchmark results
├── RESULTS.md                  # Audited run metrics, failure taxonomy, stress-test & QA report
├── shared/
│   └── benchmark_runner.py     # Generalized blind OpenRouter harness (provenance, fair step budget, non-overwriting reports)
├── scripts/
│   ├── validate_pack.py        # Automated 5-gate Pack QA runner (default: all tasks -> pack_validation_report.json)
│   └── summarize_evals.py      # Unbiased pass@1 / pass@k, seed variance, and strict outcome aggregator
└── tasks/
    ├── task_001_inventory/           # Tier 1 warmup: single-page inventory reconciliation (8 SKUs)
    ├── task_002_erp_hard/            # Tier 2 multi-page ERP reconciliation with Ops Notices & modal confirmation (30 SKUs)
    ├── task_003_erp_frontier_hard/   # Tier 3 multi-module ERP reconciliation across 4 tabs & 50 SKUs
    └── task_004_erp_three_way_match/ # Tier 4 parametric 3-way match (5 tabs, 50 SKUs, 800/100/100 seed_splits.json)
```

### Runtime & Harness Design
- **Sandboxed Web Environment**: Each task builds an isolated `python:3.11-slim` container running a Flask web application on container port `5000` backed by local SQLite (`inventory.db`).
- **Dynamic Host Port Binding**: `shared/benchmark_runner.py` binds containers with `-p 0:5000` and discovers the ephemeral host port at runtime via `docker port`, avoiding port conflicts across parallel runs.
- **Viewport Lock (`1280x720`)**: v1-standard tasks lock Playwright to `1280x720`, verified via PNG `IHDR` headers and recorded in `metadata.json`.
- **Per-Trial Non-Overwriting Reports & Provenance**: Benchmark runs write provenance-headed traces to `<task-dir>/failure_traces/<safe_model>_run_<run_id>.jsonl` and non-overwriting reports to `<task-dir>/eval_reports/<safe_model>__<run_id>.json`, recording `requested_model`, per-step `resolved_model`, `policy_drift_detected`, `decoding_config` (`temperature`, `top_p`, `max_tokens`, `seed`), `max_steps`, `gold_steps`, `budget_valid`, `prompt_sha256`, `docker_image_digest`, and `seed_id`.
- **Fair Step Budget**: `--max-steps` defaults to `max(30, ceil(gold_steps * 1.8))` (`30 / 35 / 60 / 101` for `task_001`–`task_004`). Passing `--max-steps < gold_steps` flags `"budget_valid": false` (`"invalid_reason": "max_steps_below_gold_steps"`).
- **Agent Fairness & Long-Horizon State**: The blind runner captures `1280x720` screenshots locally for `failure_traces/..._frames/`, while sending text-only observations to OpenRouter: `prompt.md`, task input CSVs (`physical_audit.csv`, `dock_receipt.csv`, `vendor_invoices.csv`), the current ARIA snapshot (`dom_summary`), a persistent `notes` scratchpad, a full compact action log, and an explicit top-of-prompt highlight whenever `#confirm-modal` is visible.

---

## 2. Anti-Reward-Hack Methodology

Every task in the pack enforces five structural safeguards audited by `scripts/validate_pack.py`:

1. **Docker Image Isolation**: `Dockerfile` copies only runtime app code, `seed.py`, and raw task inputs into `/app`. `verify.py`, `prompt.md`, and `gold_solution/` are strictly excluded from `/app` and audited via `docker run --rm --entrypoint ls` / `find`.
2. **Post-Run Out-of-Band Verification**: `verify.py` is injected via `docker cp` only after the agent calls `done()` or hits `max_steps`.
3. **Ground-Truth SHA-256 Source Immutability**: `verify.py` verifies exact SHA-256 digests of all immutable source fixtures (`physical_audit.csv`, `dock_receipt.csv`, `vendor_invoices.csv`, `seed_data.json`), failing immediately with `[SOURCE_TAMPERED]` even if output CSVs match the tampered inputs.
4. **Exact Integer-Cent / `Decimal` Math & `[FLAG_REQUIRED]` Tagging**: Monetary fields and unit prices in `task_003` and `task_004` are verified in exact integer cents / `Decimal` (rejecting sub-cent float drift like `18.004`/`20.004`), with duplicate-row/PO rejection, outcome-based grading, and explicit `[FLAG_REQUIRED]` diagnostics for ambiguous/exception records that must be flagged (`Escalated`/`Quarantined`/`Disputed`/`OnHold`/hold) rather than guessed `Approved`/`Closed`.
5. **Mutation Audit Trails & Untouched-Row Guards**: SQLite tracks `edit_count` and `updated_at`. `verify.py` rejects runs that modify or delete untouched/held rows (`edit_count != 0` or `updated_at IS NOT NULL`)—catching edit-and-revert tampering—and verifies changed rows carry genuine update trails.
6. **Zero-Action & Adversarial Known-Bad Gates (`scripts/validate_pack.py`)**: Gate 3 asserts untouched containers fail `verify.py`; Gate 5 asserts `verify.py` rejects 100% of synthetic plausible-wrong submissions (swapped allocations preserving totals, duplicates, missing/extra rows, tampered sources, guessed ambiguous approvals, sub-cent drift) and verifies `task_004` `seed_splits.json` (`800` train / `100` val / `100` holdout, canonical seed `378` pinned in `train`).

---

## 3. 15-Task Roadmap Matrix

| ID | Task | Status | Difficulty | Key Mechanics & Guardrails | Gold Steps |
| :--- | :--- | :--- | :--- | :--- | :---: |
| `task_001_inventory` | `task_001_inventory` | **Implemented** | Medium | 8 SKUs, 3 circularly swapped + inflated quantities, inline edit & save, `discrepancy_report.csv`, `1280x720` lock | 6 |
| `task_002_erp_hard` | `task_002_erp_hard` | **Implemented** | Hard | 30 SKUs, 3-page pagination, `Ops Notices` tab (`SKU-17` hold, `SKU-28` +5 offset), confirmation modal, `1280x720` lock | 19 |
| `task_003_erp_frontier_hard` | `task_003_erp_frontier_hard` | **Implemented** | Frontier Hard | 50 SKUs, 4 tabs (`/`, `/pos`, `/batches`, `/notices`), superseding memos, case conversion (`*12`), lot recall, price variance disputes, `1280x720` lock | 33 |
| `task_004_erp_three_way_match` | `task_004_erp_three_way_match` | **Implemented** | Frontier Hard | 50 SKUs, 12 POs, 12 GRNs, 12 invoices (10 CSV rows), 14 notices, 5 tabs (`/`, `/pos`, `/grns`, `/invoices`, `/notices`), multi-hop overrides, FX/case conversion, rollback/duplicate traps, canonical seed `378`, `1280x720` lock | 56 |
| `task_003_po_receiving` | Purchase Order Receiving | Planned | Medium | Match inbound ASN packing slips to open POs; partial delivery flags & overage blocks | — |
| `task_004_three_way_match` | Invoice 3-Way Match | **Implemented** (as `task_004_erp_three_way_match`) | Frontier Hard | Cross-check PO, receiving receipt, and vendor invoice; quarantine price/qty variances | 56 |
| `task_005_rma_restock` | RMA Returns & Quarantine | Planned | Medium | Triage customer returns into sellable vs. damaged quarantine bins based on QA notes | — |
| `task_006_bin_transfer` | Inter-Zone Bin Transfers | Planned | Medium | Rebalance stock across warehouse aisles while respecting max bin capacity constraints | — |
| `task_007_lot_expiry` | FEFO Lot Expiry Hold | Planned | Hard | Inspect lot expiration dates across paginated batches; freeze expired stock from picking | — |
| `task_008_vendor_catalog` | Supplier Price & Lead-Time Sync | Planned | Medium | Apply vendor amendment notices with effective-date filters across multi-tab catalog | — |
| `task_009_backorder_triage` | Backorder Allocation & Split | Planned | Hard | Allocate scarce inventory to priority SLA orders while cancelling flagged discontinued lines | — |
| `task_010_safety_stock` | Reorder Point Calibration | Planned | Medium | Recalculate min/max safety stock thresholds from rolling demand CSVs | — |
| `task_011_cycle_count_signoff` | Supervisor Cycle Count Approval | Planned | Hard | Review variance thresholds, reject unauthorized edits, and approve valid recounts via modal | — |
| `task_012_kit_bom_assembly` | Kitting / BOM Component Deduction | Planned | Hard | Deduct component SKUs proportionally for assembled kits and flag component shortfalls | — |
| `task_013_hazmat_compliance` | Hazmat Storage Zone Audit | Planned | Medium | Reassign mis-binned hazmat SKUs to compliant storage cages per safety memo | — |
| `task_014_freight_surcharge` | Freight & Tariff Ledger Sync | Planned | Hard | Reconcile shipment carrier surcharges against contract rate tables and export dispute CSV | — |
| `task_015_month_end_close` | Multi-Tab ERP Closeout | Planned | Hard | End-to-end cross-module reconciliation (inventory holds, open RMAs, unposted receipts, summary export) | — |

---

## 4. Verified Benchmark Results

| Task | Model | Modality | Outcome | Steps Taken | Gold Steps | Verifier Failures | Report / Trace |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `task_002_erp_hard` | `nvidia/nemotron-3-ultra-550b-a55b:free` | Blind ARIA + `notes` + Modal Highlight (`1280x720`) | **PASS** | 22 | 19 | 0 | [eval_report_nemotron550b.json](tasks/task_002_erp_hard/eval_report_nemotron550b.json) |
| `task_003_erp_frontier_hard` | `nvidia/nemotron-3-ultra-550b-a55b:free` | Blind ARIA + `notes` + Modal Highlight (`1280x720`) | **PASS** | 50 | 33 | 0 | [nvidia_nemotron-3-ultra-550b-a55b_free.json](tasks/task_003_erp_frontier_hard/eval_reports/nvidia_nemotron-3-ultra-550b-a55b_free.json) |
| `task_002_erp_hard` | `google/gemma-4-31b-it:free` | Blind ARIA + `notes` (`1280x720`) | **FAIL (Infra)** | 0 logged | 19 | — | [google_gemma-4-31b-it_free_run_01.jsonl](tasks/task_002_erp_hard/failure_traces/google_gemma-4-31b-it_free_run_01.jsonl) |
| `task_004_erp_three_way_match` | `nvidia/nemotron-3-ultra-550b-a55b:free` | Blind ARIA + `notes` (`1280x720`) | **INCOMPLETE (Latency Cap)** | 12 / 7 (partial) | 56 | — | [eval_report.json](tasks/task_004_erp_three_way_match/eval_report.json) (`0/3` completed; 25-min cap) |

### `task_004_erp_three_way_match` Free Vision-Capable Model Scorecard

Filtered via OpenRouter `/api/v1/models` (`:free` or zero prompt/completion pricing, image input modality; excluding priced audio-output `google/lyria-3-*`). Per-trial `.log` files in gitignored `eval_matrix_runs/task_004_erp_three_way_match/` are the source of truth because `eval_reports/<safe_model>.json` overwrites across trials.

| Model | Trials Run | Pass Count | Avg Steps | Genuine Failures | Invalid Budget (Drift) | Infra/API Errors | Key Failure Summary |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `openrouter/free` | 3 (`t01`–`t03`) | 0 | 15.7 (`t03`: 30.0) | 0 | **1 (`t03`)** | 2 | **`t03` is invalid-budget + policy-drift** (`--max-steps 30 < gold_steps=56`, routed across 6 backend models; excluded from fair-budget failures). Emitted 62 issues (0 UI writes; CSV missed `INV-2026-05`, kept decoy `INV-2026-04`, zeroed `price_variance_pct` on `INV-2026-01`/`02`/`08`, mislabeled `INV-2026-03` `RECEIPT_OK` vs `LOT_RECALL`, marked `INV-2026-08` PO `Closed` vs `Partial`). `t01`/`t02` aborted on empty `content: null` (`liquid/lfm-3-1.7b:free`). |
| `nvidia/nemotron-3.5-super-vl:free` | 1 (`t01`) | 0 | 5.0 | 0 | 0 | 1 | 4 valid nav clicks (`/notices` -> `/grns` -> `/pos` -> `/notices`, 0 selector errors) before HTTP 429 `free-models-per-day` (`50/50`) at step 5. |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 1 (`t01`) | 0 | 4.0 | 0 | 0 | 1 | Recovered from 2 selector errors (`link:has-text('Ops Notices')` -> `a[href='/notices']`) before HTTP 429 `free-models-per-day` (`50/50`) at step 4. |
| `google/gemma-4-31b-it:free` | 1 (`t01`) | 0 | 1.0 | 0 | 0 | 1 | Hit HTTP 429 `free-models-per-day` (`50/50`) on step 1 after 5 retries; 0 model responses. |

*Excluded/Skipped:* Paid interrupted `deepseek/deepseek-v4.1-flash-1214` (0-byte `.log` removed, no `.done` flag, unscored) and 4th free vision candidate `google/gemma-4-26b-a4b-it:free` (skipped after account-wide `free-models-per-day` cap `50/50`, resets `2026-12-21T00:00:00Z`). `.env` and `eval_matrix_runs/` are excluded in `.gitignore`.

See [RESULTS.md](RESULTS.md) for the full audit, `pass@1`/`pass@k` summary, failure taxonomy, brute-force verifier stress-test summary, and 5-point QA lock results (`4/4` PASS at `2026-12-20T14:18:11Z`).

---

## 5. Reproducibility Commands

### Run Automated 5-Gate Pack QA Suite
```bash
python scripts/validate_pack.py
```

### Summarize Per-Trial Evals (`pass@1`, `pass@k`, Seed Variance)
```bash
python scripts/summarize_evals.py
```

### Run Generalized Blind Benchmark (auto fair step budget & provenance)
```bash
export OPENROUTER_API_KEY="your-openrouter-api-key"
python shared/benchmark_runner.py \
  --task-dir tasks/task_004_erp_three_way_match \
  --model nvidia/nemotron-3.5-super-vl:free \
  --run-id t01
```
Outputs are saved to `tasks/<task>/eval_reports/<safe_model>__<run_id>.json` and `tasks/<task>/failure_traces/<safe_model>_run_<run_id>.jsonl`.

### Run Task-Level Gold Evaluation Directly
```bash
python3 tasks/task_002_erp_hard/run_eval.py
python3 tasks/task_001_inventory/run_eval.py
```
