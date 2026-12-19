"""Automated Pack QA Gate for validating Sample Pack tasks."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import struct
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.benchmark_runner import (  # noqa: E402
    FORBIDDEN_IMAGE_ENTRIES,
    build_and_audit_image,
    remove_container_if_exists,
    run_cmd,
    run_verifier_in_container,
    sanitize_name,
    start_fresh_container,
)

TASKS_DIR = REPO_ROOT / "tasks"
DEFAULT_REPORT_PATH = REPO_ROOT / "pack_validation_report.json"
EXPECTED_VIEWPORT = {"width": 1280, "height": 720}
DETERMINISM_RUNS = 3


def discover_tasks(task_arg: str | None, validate_all: bool) -> list[Path]:
    """Resolve target task directories from --task or --all."""
    if validate_all:
        if not TASKS_DIR.is_dir():
            raise FileNotFoundError(f"Tasks directory not found: {TASKS_DIR}")
        tasks = sorted(p for p in TASKS_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))
        if not tasks:
            raise RuntimeError(f"No task directories found in {TASKS_DIR}")
        return tasks

    assert task_arg is not None
    candidate = Path(task_arg)
    if candidate.is_dir():
        return [candidate.resolve()]
    under_tasks = TASKS_DIR / task_arg
    if under_tasks.is_dir():
        return [under_tasks.resolve()]
    under_root = REPO_ROOT / task_arg
    if under_root.is_dir():
        return [under_root.resolve()]
    raise FileNotFoundError(f"Task not found: {task_arg}")


def check_required_files(task_dir: Path) -> tuple[bool, list[str]]:
    """Verify Dockerfile, prompt.md, verify.py, and metadata.json (1280x720 viewport)."""
    failures: list[str] = []
    for filename in ("Dockerfile", "prompt.md", "verify.py", "metadata.json"):
        path = task_dir / filename
        if not path.is_file():
            failures.append(f"Missing required file: {filename}")
        elif filename == "prompt.md" and not path.read_text(encoding="utf-8").strip():
            failures.append("prompt.md is empty")

    meta_path = task_dir / "metadata.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"Invalid metadata.json: {exc}")
        else:
            if not isinstance(meta, dict):
                failures.append("metadata.json must be a JSON object")
            elif meta.get("viewport") != EXPECTED_VIEWPORT:
                failures.append(
                    f"metadata.json viewport is {meta.get('viewport')!r}; expected {EXPECTED_VIEWPORT}"
                )

    return len(failures) == 0, failures


def check_anti_leak(task_dir: Path, image_name: str) -> tuple[bool, list[str], list[str]]:
    """Build Docker image and verify verify.py, prompt.md, and gold_solution are absent from /app."""
    try:
        top_entries = build_and_audit_image(task_dir, image_name)
        find_proc = run_cmd(
            ["docker", "run", "--rm", "--entrypoint", "find", image_name, "/app", "-maxdepth", "3"],
            cwd=task_dir,
            check=False,
        )
        leaked: list[str] = []
        if find_proc.returncode == 0:
            for line in find_proc.stdout.splitlines():
                rel = line.strip()
                if not rel or rel == "/app":
                    continue
                name = Path(rel).name
                if name in FORBIDDEN_IMAGE_ENTRIES:
                    leaked.append(rel)
        if leaked:
            return False, [f"Forbidden paths found inside image /app: {sorted(set(leaked))}"], top_entries
        return True, [], top_entries
    except Exception as exc:
        return False, [str(exc)], []


def check_zero_action_baseline(task_dir: Path, image_name: str) -> tuple[bool, list[str]]:
    """Boot a fresh container on a dynamic port, inject verify.py, and assert it fails."""
    verify_path = task_dir / "verify.py"
    if not verify_path.is_file():
        return False, ["Missing verify.py; cannot run zero-action baseline."]

    container_name = f"qa-zero-{sanitize_name(task_dir.name).lower()}-{os.getpid()}"
    try:
        start_fresh_container(
            task_dir=task_dir,
            image_name=image_name,
            container_name=container_name,
        )
        passed_verify, _, output = run_verifier_in_container(
            verify_path,
            container_name=container_name,
            cwd=task_dir,
        )
        if passed_verify:
            return False, ["Zero-action baseline unexpectedly PASSED verify.py (expected failure)."]
        return True, [f"Confirmed untouched container failed verify.py as expected ({len(output.splitlines())} output lines)."]
    except Exception as exc:
        return False, [f"Zero-action baseline error: {exc}"]
    finally:
        remove_container_if_exists(container_name, task_dir)


def read_png_dimensions(png_path: Path) -> tuple[int, int]:
    """Read (width, height) from a PNG file's IHDR header."""
    header = png_path.read_bytes()[:24]
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise RuntimeError(f"Invalid PNG image header in {png_path}")
    return struct.unpack(">II", header[16:24])


def check_gold_determinism(task_dir: Path, image_name: str) -> tuple[bool, list[str]]:
    """Run the task's evaluation/gold script and verify 3/3 PASS + 1280x720 frame dimensions."""
    run_eval_path = task_dir / "run_eval.py"
    record_gold_path = task_dir / "record_gold.py"

    def verify_frames_viewport() -> list[str]:
        frames_dir = task_dir / "gold_solution" / "frames"
        if not frames_dir.is_dir():
            return ["Missing gold_solution/frames directory."]
        pngs = sorted(frames_dir.glob("*.png"))
        if not pngs:
            return ["No PNG frames found in gold_solution/frames."]
        bad: list[str] = []
        for png in pngs:
            w, h = read_png_dimensions(png)
            if (w, h) != (EXPECTED_VIEWPORT["width"], EXPECTED_VIEWPORT["height"]):
                bad.append(f"{png.name}: {w}x{h} != {EXPECTED_VIEWPORT['width']}x{EXPECTED_VIEWPORT['height']}")
        return bad

    if run_eval_path.is_file():
        proc = run_cmd([sys.executable, str(run_eval_path)], cwd=task_dir, check=False)
        if proc.returncode != 0:
            detail = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
            tail = "\n".join(detail.splitlines()[-15:]) if detail else f"exit code {proc.returncode}"
            return False, [f"run_eval.py failed (exit={proc.returncode}): {tail}"]
        meta_path = task_dir / "metadata.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("determinism") != f"{DETERMINISM_RUNS}/{DETERMINISM_RUNS}":
                return False, [
                    f"metadata.json determinism={meta.get('determinism')!r}; "
                    f"expected {DETERMINISM_RUNS}/{DETERMINISM_RUNS}."
                ]
        bad_frames = verify_frames_viewport()
        if bad_frames:
            return False, bad_frames
        return True, [f"run_eval.py passed (exit=0, {DETERMINISM_RUNS}/{DETERMINISM_RUNS}, 1280x720 frames verified)."]

    if record_gold_path.is_file():
        verify_path = task_dir / "verify.py"
        if not verify_path.is_file():
            return False, ["Missing verify.py for record_gold.py verification."]
        report_path = task_dir / "discrepancy_report.csv"
        for run_idx in range(1, DETERMINISM_RUNS + 1):
            container_name = f"qa-gold-{sanitize_name(task_dir.name).lower()}-{os.getpid()}-{run_idx}"
            try:
                if report_path.exists():
                    report_path.unlink()
                base_url = start_fresh_container(
                    task_dir=task_dir,
                    image_name=image_name,
                    container_name=container_name,
                )
                gold_proc = run_cmd(
                    [sys.executable, str(record_gold_path), "--url", base_url],
                    cwd=task_dir,
                    check=False,
                )
                if gold_proc.returncode != 0:
                    return False, [f"record_gold.py run {run_idx} failed: {gold_proc.stderr.strip() or gold_proc.stdout.strip()}"]
                if report_path.is_file():
                    run_cmd(["docker", "cp", str(report_path), f"{container_name}:/app/discrepancy_report.csv"], cwd=task_dir)
                passed_verify, verifier_failures, _ = run_verifier_in_container(
                    verify_path,
                    container_name=container_name,
                    cwd=task_dir,
                )
                if not passed_verify:
                    return False, [f"Gold run {run_idx} failed verify.py: {verifier_failures}"]
            finally:
                remove_container_if_exists(container_name, task_dir)
        return True, [f"record_gold.py passed {DETERMINISM_RUNS}/{DETERMINISM_RUNS} runs."]

    return False, ["Missing run_eval.py and record_gold.py."]


def validate_task(task_dir: Path) -> dict[str, object]:
    """Run all 4 QA gates on a single task directory."""
    task_name = task_dir.name
    image_name = f"qa-{sanitize_name(task_name).lower()}"

    print(f"\n>>> Validating {task_name}...")
    files_ok, files_errors = check_required_files(task_dir)
    print(f"    [1/4] Required files & 1280x720 viewport : {'PASS' if files_ok else 'FAIL'}")

    if (task_dir / "Dockerfile").is_file():
        anti_leak_ok, anti_leak_errors, image_files = check_anti_leak(task_dir, image_name)
    else:
        anti_leak_ok, anti_leak_errors, image_files = False, ["Missing Dockerfile; cannot audit image."], []
    print(f"    [2/4] Anti-leak image audit (/app)       : {'PASS' if anti_leak_ok else 'FAIL'}")

    if anti_leak_ok:
        zero_ok, zero_notes = check_zero_action_baseline(task_dir, image_name)
    elif (task_dir / "Dockerfile").is_file():
        zero_ok, zero_notes = check_zero_action_baseline(task_dir, image_name)
    else:
        zero_ok, zero_notes = False, ["Skipped: image could not be built."]
    print(f"    [3/4] Zero-action baseline (must fail)   : {'PASS' if zero_ok else 'FAIL'}")

    gold_ok, gold_notes = check_gold_determinism(task_dir, image_name)
    print(f"    [4/4] Gold determinism                   : {'PASS' if gold_ok else 'FAIL'}")

    all_failures: list[str] = []
    if not files_ok:
        all_failures.extend(f"required_files: {err}" for err in files_errors)
    if not anti_leak_ok:
        all_failures.extend(f"anti_leak: {err}" for err in anti_leak_errors)
    if not zero_ok:
        all_failures.extend(f"zero_action_baseline: {err}" for err in zero_notes)
    if not gold_ok:
        all_failures.extend(f"gold_determinism: {err}" for err in gold_notes)

    overall_passed = files_ok and anti_leak_ok and zero_ok and gold_ok
    return {
        "task": task_name,
        "task_dir": str(task_dir.relative_to(REPO_ROOT)),
        "passed": overall_passed,
        "image_app_files": image_files,
        "checks": {
            "required_files": {"passed": files_ok, "details": files_errors},
            "anti_leak": {"passed": anti_leak_ok, "details": anti_leak_errors},
            "zero_action_baseline": {"passed": zero_ok, "details": zero_notes},
            "gold_determinism": {"passed": gold_ok, "details": gold_notes},
        },
        "failures": all_failures,
    }


def print_summary_table(results: list[dict[str, object]]) -> None:
    """Print a clean PASS/FAIL summary table and failure details."""
    header = (
        f"{'Task':<24} | {'Files/1280x720':<14} | {'Anti-Leak':<9} | "
        f"{'Zero-Action':<11} | {'Gold Det.':<9} | {'Overall':<7}"
    )
    sep = "-" * len(header)
    print("\n" + "=" * len(header))
    print("SAMPLE PACK QA VALIDATION SUMMARY")
    print("=" * len(header))
    print(header)
    print(sep)

    for res in results:
        checks = res["checks"]
        assert isinstance(checks, dict)
        row = (
            f"{str(res['task']):<24} | "
            f"{'PASS' if checks['required_files']['passed'] else 'FAIL':<14} | "
            f"{'PASS' if checks['anti_leak']['passed'] else 'FAIL':<9} | "
            f"{'PASS' if checks['zero_action_baseline']['passed'] else 'FAIL':<11} | "
            f"{'PASS' if checks['gold_determinism']['passed'] else 'FAIL':<9} | "
            f"{'PASS' if res['passed'] else 'FAIL':<7}"
        )
        print(row)

    print("=" * len(header))
    for res in results:
        failures = res["failures"]
        if failures:
            print(f"\nFailure details for {res['task']}:")
            for reason in failures:
                print(f"  - {reason}")


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Automated QA gate for Sample Pack tasks.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--task", help="Task name (e.g., task_002_erp_hard) or path.")
    group.add_argument("--all", action="store_true", help="Validate all tasks under tasks/.")
    parser.add_argument(
        "--report-out",
        default=str(DEFAULT_REPORT_PATH),
        help=f"Output JSON path (default: {DEFAULT_REPORT_PATH}).",
    )
    return parser.parse_args()


def main() -> int:
    """Run QA gates across selected tasks, print table, write pack_validation_report.json."""
    args = parse_args()
    task_dirs = discover_tasks(args.task, args.all)
    results = [validate_task(task_dir) for task_dir in task_dirs]
    print_summary_table(results)

    all_passed = all(bool(r["passed"]) for r in results)
    report_payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_tasks": len(results),
        "passed_tasks": sum(1 for r in results if r["passed"]),
        "failed_tasks": sum(1 for r in results if not r["passed"]),
        "all_passed": all_passed,
        "results": results,
    }
    report_out = Path(args.report_out)
    report_out.write_text(json.dumps(report_payload, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote {report_out}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
