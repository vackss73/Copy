"""Aggregate per-trial RL evaluation reports into unbiased pass@1 / pass@k metrics."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TASKS_DIR = REPO_ROOT / "tasks"


def unbiased_pass_at_k(n: int, c: int, k: int) -> float | None:
    """Compute Chen et al. (2021) unbiased pass@k = 1 - C(n - c, k) / C(n, k)."""
    if n <= 0 or k <= 0 or k > n:
        return None
    if c <= 0:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - (math.comb(n - c, k) / math.comb(n, k))


def load_task_gold_steps(task_dir: Path) -> int:
    """Return gold_steps from metadata.json (total_steps) or trajectory.jsonl line count."""
    meta_path = task_dir / "metadata.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta, dict) and isinstance(meta.get("total_steps"), int):
                return int(meta["total_steps"])
        except (OSError, json.JSONDecodeError):
            pass
    traj_path = task_dir / "gold_solution" / "trajectory.jsonl"
    if traj_path.is_file():
        return sum(1 for ln in traj_path.read_text(encoding="utf-8").splitlines() if ln.strip())
    return 0


def load_task_default_seed_id(task_dir: Path) -> int | None:
    """Return default seed_id from metadata.json if present."""
    meta_path = task_dir / "metadata.json"
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(meta, dict) and isinstance(meta.get("seed_id"), int):
            return int(meta["seed_id"])
    except (OSError, json.JSONDecodeError):
        pass
    return None


def classify_report(report: dict[str, Any], *, gold_steps: int) -> str:
    """Strictly separate passed, infra_aborts, invalid_step_budget, and genuine_failures."""
    if report.get("infra_error"):
        return "infra_abort"

    budget_valid = report.get("budget_valid")
    if budget_valid is False:
        return "invalid_step_budget"

    max_steps = report.get("max_steps")
    if isinstance(max_steps, int) and gold_steps > 0 and max_steps < gold_steps:
        return "invalid_step_budget"

    # Legacy task_004 openrouter/free t03 report predates the max_steps provenance field:
    # it terminated at steps_taken=30 under a hardcoded --max-steps 30 cap vs gold_steps=56.
    if (
        max_steps is None
        and report.get("task") == "task_004_erp_three_way_match"
        and report.get("model") == "openrouter/free"
        and report.get("passed") is False
        and report.get("steps_taken") == 30
        and gold_steps > 30
    ):
        return "invalid_step_budget"

    return "passed" if report.get("passed") is True else "genuine_failure"


def discover_reports(tasks_dir: Path = TASKS_DIR) -> list[dict[str, Any]]:
    """Collect per-trial JSON reports across all tasks without double-counting legacy duplicates."""
    records: list[dict[str, Any]] = []
    for task_dir in sorted(p for p in tasks_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        gold_steps = load_task_gold_steps(task_dir)
        default_seed_id = load_task_default_seed_id(task_dir)

        report_paths: list[Path] = []
        eval_reports_dir = task_dir / "eval_reports"
        if eval_reports_dir.is_dir():
            report_paths.extend(sorted(eval_reports_dir.glob("*.json")))

        # Include legacy task-level agent report (e.g. task_002/eval_report_nemotron550b.json),
        # skipping task_002/eval_report.json (exact duplicate) and task_004/eval_report.json (QA gate summary).
        legacy_nemotron = task_dir / "eval_report_nemotron550b.json"
        if legacy_nemotron.is_file():
            report_paths.append(legacy_nemotron)

        for path in report_paths:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict) or "model" not in data or "passed" not in data:
                continue

            requested_model = str(data.get("requested_model") or data.get("model"))
            resolved_models = data.get("resolved_models") or []
            policy_drift = bool(data.get("policy_drift_detected")) or (
                isinstance(resolved_models, list) and len(set(resolved_models)) > 1
            )
            outcome = classify_report(data, gold_steps=gold_steps)
            seed_id = data.get("seed_id") if isinstance(data.get("seed_id"), int) else default_seed_id
            records.append(
                {
                    "task": str(data.get("task") or task_dir.name),
                    "model": requested_model,
                    "resolved_models": resolved_models,
                    "policy_drift_detected": policy_drift,
                    "outcome": outcome,
                    "passed": outcome == "passed",
                    "steps_taken": int(data.get("steps_taken") or 0),
                    "max_steps": data.get("max_steps"),
                    "gold_steps": int(data.get("gold_steps") or gold_steps),
                    "budget_valid": outcome != "invalid_step_budget",
                    "seed_id": seed_id,
                    "source_file": str(path.relative_to(REPO_ROOT)),
                }
            )
    return records


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute per-task and per-(task, model) pass@1, pass@k, seed variance, and outcome counts."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        grouped[(rec["task"], rec["model"])].append(rec)
        by_task[rec["task"]].append(rec)

    group_rows: list[dict[str, Any]] = []
    for (task, model), items in sorted(grouped.items()):
        valid_items = [x for x in items if x["outcome"] in {"passed", "genuine_failure"}]
        n_valid = len(valid_items)
        c_pass = sum(1 for x in valid_items if x["passed"])
        pass_at_1 = unbiased_pass_at_k(n_valid, c_pass, 1)
        pass_at_2 = unbiased_pass_at_k(n_valid, c_pass, 2)
        pass_at_3 = unbiased_pass_at_k(n_valid, c_pass, 3)

        by_seed: dict[int, list[float]] = defaultdict(list)
        for x in valid_items:
            if x["seed_id"] is not None:
                by_seed[int(x["seed_id"])].append(1.0 if x["passed"] else 0.0)
        seed_means = [sum(v) / len(v) for v in by_seed.values()]
        seed_variance = statistics.variance(seed_means) if len(seed_means) >= 2 else None

        group_rows.append(
            {
                "task": task,
                "model": model,
                "total_reports": len(items),
                "valid_trials": n_valid,
                "passed": c_pass,
                "genuine_failures": sum(1 for x in items if x["outcome"] == "genuine_failure"),
                "infra_aborts": sum(1 for x in items if x["outcome"] == "infra_abort"),
                "invalid_step_budget": sum(1 for x in items if x["outcome"] == "invalid_step_budget"),
                "policy_drift_runs": sum(1 for x in items if x["policy_drift_detected"]),
                "pass_at_1": pass_at_1,
                "pass_at_2": pass_at_2,
                "pass_at_3": pass_at_3,
                "seed_variance": seed_variance,
                "avg_steps_all": round(sum(x["steps_taken"] for x in items) / len(items), 2),
            }
        )

    task_rates: dict[str, dict[str, Any]] = {}
    for task, items in sorted(by_task.items()):
        valid_items = [x for x in items if x["outcome"] in {"passed", "genuine_failure"}]
        n_valid = len(valid_items)
        c_pass = sum(1 for x in valid_items if x["passed"])
        task_rates[task] = {
            "total_reports": len(items),
            "valid_trials": n_valid,
            "passed": c_pass,
            "valid_pass_rate": round(c_pass / n_valid, 4) if n_valid > 0 else None,
            "genuine_failures": sum(1 for x in items if x["outcome"] == "genuine_failure"),
            "infra_aborts": sum(1 for x in items if x["outcome"] == "infra_abort"),
            "invalid_step_budget": sum(1 for x in items if x["outcome"] == "invalid_step_budget"),
        }

    return {
        "total_reports": len(records),
        "totals": {
            "passed": sum(1 for r in records if r["outcome"] == "passed"),
            "genuine_failures": sum(1 for r in records if r["outcome"] == "genuine_failure"),
            "infra_aborts": sum(1 for r in records if r["outcome"] == "infra_abort"),
            "invalid_step_budget": sum(1 for r in records if r["outcome"] == "invalid_step_budget"),
            "policy_drift_runs": sum(1 for r in records if r["policy_drift_detected"]),
        },
        "per_task": task_rates,
        "per_task_model": group_rows,
        "note": (
            "Unbiased pass@1 / pass@k excludes infra_aborts and invalid_step_budget "
            "(max_steps < gold_steps). Per-trial reports in eval_reports/ are the input source; "
            "legacy single-file reports (e.g. openrouter_free.json) reflect only the latest trial."
        ),
    }


def _fmt_metric(val: float | None) -> str:
    return f"{val:.3f}" if val is not None else "n/a"


def print_summary(summary: dict[str, Any]) -> None:
    """Render concise human-readable evaluation summary tables."""
    print("=== EVAL SUMMARY (STRICT OUTCOME SEPARATION) ===")
    totals = summary["totals"]
    print(
        f"Total reports: {summary['total_reports']} | "
        f"passed={totals['passed']} | "
        f"genuine_failures={totals['genuine_failures']} | "
        f"infra_aborts={totals['infra_aborts']} | "
        f"invalid_step_budget={totals['invalid_step_budget']} | "
        f"policy_drift_runs={totals['policy_drift_runs']}"
    )
    print("\n| Task | Model | Valid (n) | Pass | Genuine Fail | Infra Abort | Invalid Budget | Drift | pass@1 | pass@2 | pass@3 | Seed Var | Avg Steps |")
    print("| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for row in summary["per_task_model"]:
        print(
            f"| `{row['task']}` | `{row['model']}` | {row['valid_trials']} | {row['passed']} | "
            f"{row['genuine_failures']} | {row['infra_aborts']} | {row['invalid_step_budget']} | "
            f"{row['policy_drift_runs']} | {_fmt_metric(row['pass_at_1'])} | "
            f"{_fmt_metric(row['pass_at_2'])} | {_fmt_metric(row['pass_at_3'])} | "
            f"{_fmt_metric(row['seed_variance'])} | {row['avg_steps_all']:.2f} |"
        )

    print("\nPer-Task Valid Pass Rates:")
    for task, stats in summary["per_task"].items():
        rate = _fmt_metric(stats["valid_pass_rate"])
        print(
            f"  - {task}: pass_rate={rate} ({stats['passed']}/{stats['valid_trials']} valid; "
            f"genuine_fail={stats['genuine_failures']}, infra_abort={stats['infra_aborts']}, "
            f"invalid_budget={stats['invalid_step_budget']})"
        )
    print(f"\nNote: {summary['note']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize per-trial RL evaluation reports (pass@1 / pass@k).")
    parser.add_argument("--tasks-dir", default=str(TASKS_DIR), help="Path to tasks/ directory.")
    parser.add_argument("--json-out", default=None, help="Optional JSON output path.")
    args = parser.parse_args()

    records = discover_reports(Path(args.tasks_dir).resolve())
    result = summarize(records)
    print_summary(result)
    if args.json_out:
        out_path = Path(args.json_out).resolve()
        out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
