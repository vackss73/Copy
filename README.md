# ERP RLVR Benchmark Pack

A self-contained, Dockerized **RL with Verifiable Rewards (RLVR)** suite evaluating autonomous web/GUI agents on multi-module back-office ERP workflows. Every task ships with an isolated Flask + SQLite web app, SHA-256-locked source fixtures, exact integer-cent/`Decimal` deterministic grading (`verify.py`), a `3/3`-deterministic `1280x720` Playwright gold trajectory (`gold_solution/`), and an automated 5-gate QA suite.

---

## 1. 4-Tier RLVR Curriculum

| Tier | Task | Difficulty | Scope | Core Mechanics & Traps | Gold Steps | Default `--max-steps` |
| :---: | :--- | :--- | :--- | :--- | :---: | :---: |
| **1. Warmup** | `task_001_inventory` | Medium | 8 SKUs, 1 page | Circularly swapped quantities, inline edits, `discrepancy_report.csv` | 6 | 30 |
| **2. Multi-Page** | `task_002_erp_hard` | Hard | 30 SKUs, 3 pages + Notices | Pagination, `SKU-17` In-Transit hold (`[FLAG_REQUIRED]`), `SKU-28` `+5` offset, confirmation modal | 19 | 35 |
| **3. Multi-Module** | `task_003_erp_frontier_hard` | Frontier Hard | 50 SKUs, 4 tabs | `/`, `/pos`, `/batches`, `/notices`; superseding memos, `*12` case conversion, lot recalls, `>5%` price disputes, audit freeze | 33 | 60 |
| **4. Parametric Frontier** | `task_004_erp_three_way_match` | Frontier Hard | 50 SKUs, 12 POs, 12 GRNs, 12 invoices, 14 notices, 5 tabs | 1,000-seed 3-way match (`/`, `/pos`, `/grns`, `/invoices`, `/notices`), multi-hop overrides, FX/case conversions, rollback/duplicate decoys, exact integer-cent payable & variance math | 56 | 101 |

*Fair Step Budget Rule:* `shared/benchmark_runner.py` defaults `--max-steps` to `max(30, ceil(gold_steps * 1.8))`. Any run executed with `--max-steps < gold_steps` is automatically flagged `"budget_valid": false` (`"invalid_reason": "max_steps_below_gold_steps"`) and excluded from genuine failure counts.

---

## 2. 5-Point QA Lock (`scripts/validate_pack.py`)

Every task in `tasks/` must pass all 5 automated gates (`pack_validation_report.json`):

1. **Required Files & `1280x720` Viewport** — verifies `Dockerfile`, `prompt.md`, `verify.py`, and `metadata.json` (`1280x720`).
2. **Anti-Leak Image Audit (`/app`)** — builds the Docker image and confirms `verify.py`, `prompt.md`, `gold_solution/`, `expected_state.json`, `parametric/`, and report/trace artifacts are absent from `/app`.
3. **Zero-Action Baseline Rejection** — boots a fresh container, injects `verify.py` out-of-band, and asserts an untouched environment exits non-zero.
4. **Gold Determinism (`3/3`)** — replays `run_eval.py` across 3 fresh containers and validates PNG `IHDR` dimensions are strictly `1280x720`.
5. **Adversarial Known-Bad Verifier Suite** — constructs isolated synthetic submissions and asserts `verify.py` rejects 100% of them (0 false positives):
   - (a) Swapped per-row allocations preserving grand totals & row counts
   - (b) Duplicate / double-counted SKU, PO, or invoice rows
   - (c) Missing required rows and extra untouched/frozen/decoy rows
   - (d) Tampered source fixtures (`physical_audit.csv`, `dock_receipt.csv`, `vendor_invoices.csv`, `seed_data.json`), even when output CSVs match the tampered inputs (SHA-256 enforced)
   - (e) Guessing `Approved`/`Closed`/`RECEIPT_OK` on ambiguous/exception records tagged `[FLAG_REQUIRED]`
   - (f) Sub-cent floating-point drift on monetary fields (`task_003`/`task_004`) plus `seed_splits.json` integrity (`task_004`)

---

## 3. Train / Val / Holdout Seed Splits (`task_004_erp_three_way_match`)

`tasks/task_004_erp_three_way_match/parametric/seed_splits.json` partitions seeds `0..999` deterministically (`rng_seed=20261220`) into three strictly disjoint sets with SHA-256 digests:

| Split | Seed Count | Notes |
| :--- | :---: | :--- |
| **`train`** | **800** | Pins canonical dev seed **`378`** so it never leaks into evaluation splits |
| **`val`** | **100** | Strictly disjoint validation set (`seed_378` excluded) |
| **`holdout`** | **100** | Strictly disjoint test set (`seed_378` excluded) |

---

## 4. Quickstart Commands

### Run 5-Gate Pack QA (no API keys required)
```bash
python scripts/validate_pack.py
```

### Summarize Per-Trial Evals (`pass@1`, `pass@k`, Seed Variance)
```bash
python scripts/summarize_evals.py
```

### Run Blind Agent Benchmark (full rollout provenance, no report overwrites)
```bash
export OPENROUTER_API_KEY="your-openrouter-api-key"
python shared/benchmark_runner.py \
  --task-dir tasks/task_004_erp_three_way_match \
  --model nvidia/nemotron-3.5-super-vl:free \
  --run-id t01
```
Each trial writes a non-overwriting report to `eval_reports/<safe_model>__<run_id>.json` and a provenance-headed JSONL trace containing `requested_model`, per-step `resolved_model`, `policy_drift_detected`, `decoding_config`, `max_steps`, `gold_steps`, `budget_valid`, `prompt_sha256`, `docker_image_digest`, and `seed_id`.

### Regenerate `task_004` Seed Splits or Freeze a Seed
```bash
python tasks/task_004_erp_three_way_match/parametric/generator.py --write-splits
python tasks/task_004_erp_three_way_match/parametric/generator.py --seed-id 378 --no-patch-verify
```

---

## 5. Docker Resource Footprint

- **Base Image:** `python:3.11-slim` + `flask==3.1.0` + local SQLite (`inventory.db`) — **no external databases, queues, or GPUs required**.
- **Image Size:** ~`212 MB` uncompressed (~`51.5 MB` content size) per task container (e.g., `bench-task004`).
- **Port Allocation:** Ephemeral dynamic host binding (`-p 0:5000`) discovered via `docker port`, safe for parallel rollouts.
- **Cleanup:** `docker system prune -af` removes all temporary QA/benchmark images and build cache cleanly.

---

## 6. Documentation & Honesty Notes

- See [DATACARD.md](DATACARD.md) for architecture, anti-reward-hack methodology, 15-task roadmap, and runner modality disclosure (local `1280x720` screenshots captured for traces; text-only ARIA snapshots sent to OpenRouter).
- See [RESULTS.md](RESULTS.md) for audited benchmark results with strict separation of `passed`, `genuine_failures`, `infra_aborts`, `invalid_step_budget` (including `task_004` `openrouter/free` `t03`'s `max_steps=30 < gold_steps=56` truncation), and `policy_drift_runs`.
