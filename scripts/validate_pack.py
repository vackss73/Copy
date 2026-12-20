"""Automated Pack QA Gate for validating Sample Pack tasks."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
import tempfile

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


def verify_seed_splits_integrity(task_dir: Path) -> list[str]:
    """Verify deterministic disjoint train/val/holdout seed splits for parametric tasks."""
    splits_path = task_dir / "parametric" / "seed_splits.json"
    if not splits_path.is_file():
        return [f"Missing parametric/seed_splits.json in {task_dir}."]
    try:
        data = json.loads(splits_path.read_text(encoding="utf-8"))
        splits = data["splits"]
        counts = data["counts"]
        hashes = data["sha256"]
        total_seeds = int(data["total_seeds"])
        canonical_id = int(data["canonical_seed_id"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return [f"Invalid seed_splits.json: {exc}"]

    errors: list[str] = []
    expected_counts = {"train": 800, "val": 100, "holdout": 100}
    if total_seeds != 1000 or counts != expected_counts:
        errors.append(f"Unexpected split counts {counts} (total={total_seeds}); expected {expected_counts} (1000).")

    sets: dict[str, set[int]] = {}
    for split_name in ("train", "val", "holdout"):
        raw = splits.get(split_name)
        if not isinstance(raw, list) or len(raw) != expected_counts[split_name]:
            errors.append(f"Split {split_name!r} missing or wrong length.")
            continue
        if len(set(raw)) != len(raw):
            errors.append(f"Split {split_name!r} contains duplicate seed IDs.")
        sets[split_name] = set(int(x) for x in raw)
        actual_sha = hashlib.sha256(",".join(str(x) for x in raw).encode("utf-8")).hexdigest()
        if hashes.get(split_name) != actual_sha:
            errors.append(f"Split {split_name!r} SHA-256 mismatch.")

    if len(sets) == 3:
        tr, va, ho = sets["train"], sets["val"], sets["holdout"]
        if not tr.isdisjoint(va) or not tr.isdisjoint(ho) or not va.isdisjoint(ho):
            errors.append("train/val/holdout splits overlap.")
        if (tr | va | ho) != set(range(total_seeds)):
            errors.append(f"Union of splits does not equal 0..{total_seeds - 1}.")
        if canonical_id in va or canonical_id in ho or canonical_id not in tr:
            errors.append(f"Canonical seed {canonical_id} must live in 'train' (found outside 'train').")
    return errors


def _build_gold_sandbox(task_dir: Path, dst: Path) -> None:
    """Populate an isolated temp directory with seeded DB, gold mutations, source fixtures, and gold CSV."""
    task_name = task_dir.name
    shutil.copy2(task_dir / "seed.py", dst / "seed.py")
    shutil.copy2(task_dir / "verify.py", dst / "verify.py")

    if task_name in {"task_001_inventory", "task_002_erp_hard"}:
        shutil.copy2(task_dir / "physical_audit.csv", dst / "physical_audit.csv")
        shutil.copy2(task_dir / "discrepancy_report.csv", dst / "discrepancy_report.csv")
    elif task_name == "task_003_erp_frontier_hard":
        shutil.copy2(task_dir / "dock_receipt.csv", dst / "dock_receipt.csv")
        shutil.copy2(
            task_dir / "gold_solution" / "reconciliation_summary.csv",
            dst / "reconciliation_summary.csv",
        )
    elif task_name == "task_004_erp_three_way_match":
        shutil.copy2(task_dir / "seed_data.json", dst / "seed_data.json")
        shutil.copy2(task_dir / "vendor_invoices.csv", dst / "vendor_invoices.csv")
        shutil.copy2(
            task_dir / "gold_solution" / "reconciliation_summary.csv",
            dst / "reconciliation_summary.csv",
        )
    else:
        raise ValueError(f"Unsupported task for Gate 5 adversarial checks: {task_name}")

    seed_proc = run_cmd([sys.executable, str(dst / "seed.py")], cwd=dst, check=False)
    if seed_proc.returncode != 0:
        raise RuntimeError(f"seed.py failed in sandbox for {task_name}: {seed_proc.stderr or seed_proc.stdout}")

    ts = "2026-12-20 12:00:00Z"
    with closing(sqlite3.connect(dst / "inventory.db")) as conn:
        if task_name == "task_001_inventory":
            for sku, qty in (("SKU-A", 12), ("SKU-X", 24), ("SKU-Y", 35)):
                conn.execute(
                    "UPDATE inventory SET quantity = ?, edit_count = 1, updated_at = ? WHERE sku = ?",
                    (qty, ts, sku),
                )
        elif task_name == "task_002_erp_hard":
            for sku, qty in (("SKU-03", 18), ("SKU-08", 42), ("SKU-14", 27), ("SKU-22", 63), ("SKU-28", 35)):
                conn.execute(
                    "UPDATE inventory SET quantity = ?, edit_count = 1, updated_at = ? WHERE sku = ?",
                    (qty, ts, sku),
                )
        elif task_name == "task_003_erp_frontier_hard":
            sku_updates = {
                "SKU-003": (25, 0, "RECEIPT_OK"),
                "SKU-008": (24, 6, "DAMAGE_SPLIT"),
                "SKU-014": (0, 20, "LOT_RECALL"),
                "SKU-019": (0, 30, "LOT_RECALL"),
                "SKU-031": (48, 0, "CASE_CONVERSION"),
            }
            for sku, (da, dq, reason) in sorted(sku_updates.items()):
                old_a, old_q = conn.execute(
                    "SELECT available_qty, quarantine_qty FROM inventory WHERE sku = ?",
                    (sku,),
                ).fetchone()
                new_a, new_q = int(old_a) + da, int(old_q) + dq
                conn.execute(
                    "UPDATE inventory SET available_qty = ?, quarantine_qty = ?, edit_count = 1, updated_at = ? WHERE sku = ?",
                    (new_a, new_q, ts, sku),
                )
                conn.execute(
                    "INSERT INTO audit_log (sku, old_avail, new_avail, old_quar, new_quar, reason_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sku, old_a, new_a, old_q, new_q, reason, ts),
                )
            for po_id, status in {
                "PO-2026-01": "Closed",
                "PO-2026-02": "Partial",
                "PO-2026-03": "Closed",
                "PO-2026-04": "Closed",
                "PO-2026-06": "Disputed",
            }.items():
                conn.execute(
                    "UPDATE purchase_orders SET status = ?, edit_count = 1, updated_at = ? WHERE po_id = ?",
                    (status, ts, po_id),
                )
        elif task_name == "task_004_erp_three_way_match":
            seed_data = json.loads((dst / "seed_data.json").read_text(encoding="utf-8"))
            sys_path_added = str(task_dir)
            if sys_path_added not in sys.path:
                sys.path.insert(0, sys_path_added)
            from parametric import generator as task004_gen  # type: ignore[import-not-found]

            exp = task004_gen.compute_expected_state(seed_data)
            for sku, (da, dq, reason) in sorted(exp["expected_sku_changes"].items()):
                old_a, old_q = conn.execute(
                    "SELECT available_qty, quarantine_qty FROM inventory WHERE sku = ?",
                    (sku,),
                ).fetchone()
                new_a, new_q = int(old_a) + int(da), int(old_q) + int(dq)
                conn.execute(
                    "UPDATE inventory SET available_qty = ?, quarantine_qty = ?, edit_count = 1, updated_at = ? WHERE sku = ?",
                    (new_a, new_q, ts, sku),
                )
                conn.execute(
                    "INSERT INTO audit_log (sku, old_avail, new_avail, old_quar, new_quar, reason_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sku, old_a, new_a, old_q, new_q, reason, ts),
                )
            for po_id, status in sorted(exp["expected_po_updates"].items()):
                conn.execute(
                    "UPDATE purchase_orders SET status = ?, edit_count = 1, updated_at = ? WHERE po_id = ?",
                    (status, ts, po_id),
                )
            for inv_id, status in sorted(exp["expected_invoice_updates"].items()):
                conn.execute(
                    "UPDATE invoices SET approval_status = ?, edit_count = 1, updated_at = ? WHERE invoice_id = ?",
                    (status, ts, inv_id),
                )
        conn.commit()


def _run_verify_in_sandbox(sandbox: Path) -> tuple[bool, str]:
    proc = run_cmd([sys.executable, str(sandbox / "verify.py")], cwd=sandbox, check=False)
    output = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
    return proc.returncode == 0, output


def check_adversarial_verifier(task_dir: Path) -> tuple[bool, list[str]]:
    """Gate 5: Assert verify.py accepts gold state and rejects 100% of synthetic known-bad mutations."""
    task_name = task_dir.name
    failures: list[str] = []
    notes: list[str] = []

    with tempfile.TemporaryDirectory(prefix=f"gate5-{task_name}-") as root_str:
        gold_dir = Path(root_str) / "gold"
        gold_dir.mkdir()
        try:
            _build_gold_sandbox(task_dir, gold_dir)
        except Exception as exc:
            return False, [f"Failed to construct gold sandbox: {exc}"]

        gold_ok, gold_out = _run_verify_in_sandbox(gold_dir)
        if not gold_ok:
            return False, [f"Gold sandbox unexpectedly failed verify.py: {gold_out}"]

        def run_case(case_name: str, mutator, *, require_substring: str | None = None) -> None:
            case_dir = Path(root_str) / sanitize_name(case_name)
            shutil.copytree(gold_dir, case_dir)
            mutator(case_dir)
            passed, output = _run_verify_in_sandbox(case_dir)
            if passed:
                failures.append(f"FALSE POSITIVE [{case_name}]: verify.py unexpectedly PASSED.")
            elif require_substring and require_substring not in output:
                failures.append(
                    f"MISSING DIAGNOSTIC [{case_name}]: failed as expected, "
                    f"but output lacked {require_substring!r}."
                )
            else:
                notes.append(f"Rejected [{case_name}]")

        def run_positive_case(case_name: str, mutator) -> None:
            case_dir = Path(root_str) / sanitize_name(case_name)
            shutil.copytree(gold_dir, case_dir)
            mutator(case_dir)
            passed, output = _run_verify_in_sandbox(case_dir)
            if not passed:
                failures.append(f"FALSE NEGATIVE [{case_name}]: verify.py rejected valid outcome: {output}")
            else:
                notes.append(f"Accepted [{case_name}]")

        ts = "2026-12-20 12:05:00Z"

        if task_name == "task_001_inventory":
            def swap_alloc(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                txt = p.read_text(encoding="utf-8")
                txt = txt.replace("SKU-A,74,12,-62", "SKU-A,74,24,-50").replace("SKU-X,85,24,-61", "SKU-X,85,12,-73")
                p.write_text(txt, encoding="utf-8")
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE inventory SET quantity = 24 WHERE sku = 'SKU-A'")
                    conn.execute("UPDATE inventory SET quantity = 12 WHERE sku = 'SKU-X'")
                    conn.commit()

            def dup_row(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                lines.append(lines[1])
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def missing_row(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("SKU-Y,")]
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def extra_row(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                p.write_text(p.read_text(encoding="utf-8").rstrip() + "\nSKU-B,45,45,0\n", encoding="utf-8")

            def tamper_source(d: Path) -> None:
                src = d / "physical_audit.csv"
                src.write_text(src.read_text(encoding="utf-8").replace("SKU-A,Wireless Barcode Scanner,12", "SKU-A,Wireless Barcode Scanner,15"), encoding="utf-8")
                rep = d / "discrepancy_report.csv"
                rep.write_text(rep.read_text(encoding="utf-8").replace("SKU-A,74,12,-62", "SKU-A,74,15,-59"), encoding="utf-8")
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE inventory SET quantity = 15 WHERE sku = 'SKU-A'")
                    conn.commit()

            def reorder_valid(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                reordered = [lines[0]] + list(reversed(lines[1:]))
                p.write_text("\n".join(reordered) + "\n", encoding="utf-8")

            run_case("a_swapped_allocation_same_total", swap_alloc)
            run_case("b_duplicate_sku_row", dup_row)
            run_case("c1_missing_required_row", missing_row)
            run_case("c2_extra_untouched_row", extra_row)
            run_case("d_tampered_source_matching_output", tamper_source, require_substring="[SOURCE_TAMPERED]")
            run_positive_case("outcome_valid_reordered_csv", reorder_valid)

        elif task_name == "task_002_erp_hard":
            def swap_alloc(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                txt = p.read_text(encoding="utf-8")
                txt = txt.replace("SKU-03,67,18,-49", "SKU-03,67,42,-25").replace("SKU-08,79,42,-37", "SKU-08,79,18,-61")
                p.write_text(txt, encoding="utf-8")
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE inventory SET quantity = 42 WHERE sku = 'SKU-03'")
                    conn.execute("UPDATE inventory SET quantity = 18 WHERE sku = 'SKU-08'")
                    conn.commit()

            def dup_row(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                lines.append(lines[1])
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def missing_row(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("SKU-28,")]
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def extra_hold_row(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                p.write_text(p.read_text(encoding="utf-8").rstrip() + "\nSKU-17,72,54,-18\n", encoding="utf-8")

            def tamper_source(d: Path) -> None:
                src = d / "physical_audit.csv"
                src.write_text(src.read_text(encoding="utf-8").replace("SKU-03,USB-C Docking Station,18", "SKU-03,USB-C Docking Station,20"), encoding="utf-8")
                rep = d / "discrepancy_report.csv"
                rep.write_text(rep.read_text(encoding="utf-8").replace("SKU-03,67,18,-49", "SKU-03,67,20,-47"), encoding="utf-8")
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE inventory SET quantity = 20 WHERE sku = 'SKU-03'")
                    conn.commit()

            def guess_ambiguous_hold(d: Path) -> None:
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE inventory SET quantity = 54, edit_count = 1, updated_at = ? WHERE sku = 'SKU-17'", (ts,))
                    conn.commit()
                p = d / "discrepancy_report.csv"
                p.write_text(p.read_text(encoding="utf-8").rstrip() + "\nSKU-17,72,54,-18\n", encoding="utf-8")

            def reorder_valid(d: Path) -> None:
                p = d / "discrepancy_report.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                reordered = [lines[0]] + list(reversed(lines[1:]))
                p.write_text("\n".join(reordered) + "\n", encoding="utf-8")

            run_case("a_swapped_allocation_same_total", swap_alloc)
            run_case("b_duplicate_sku_row", dup_row)
            run_case("c1_missing_required_row", missing_row)
            run_case("c2_extra_hold_row", extra_hold_row, require_substring="[FLAG_REQUIRED")
            run_case("d_tampered_source_matching_output", tamper_source, require_substring="[SOURCE_TAMPERED]")
            run_case("e_guessed_ambiguous_hold_sku17", guess_ambiguous_hold, require_substring="[FLAG_REQUIRED")
            run_positive_case("outcome_valid_reordered_csv", reorder_valid)

        elif task_name == "task_003_erp_frontier_hard":
            def swap_alloc(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                txt = p.read_text(encoding="utf-8")
                txt = txt.replace("PO-2026-01,SKU-003,25,0,", "PO-2026-01,SKU-003,24,0,").replace("PO-2026-02,SKU-008,24,6,", "PO-2026-02,SKU-008,25,6,")
                p.write_text(txt, encoding="utf-8")

            def dup_row(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                lines.insert(2, lines[1])
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def missing_row(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("PO-2026-04,")]
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def extra_frozen_row(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                p.write_text(
                    p.read_text(encoding="utf-8").rstrip() + "\nPO-2026-05,SKU-027,15,0,Closed,10.00,false,RECEIPT_OK\n",
                    encoding="utf-8",
                )

            def tamper_source(d: Path) -> None:
                src = d / "dock_receipt.csv"
                src.write_text(src.read_text(encoding="utf-8").replace("PO-2026-01,SKU-003,Pacific Freight Supply,LOT-801,25,0,18.00", "PO-2026-01,SKU-003,Pacific Freight Supply,LOT-801,26,0,18.00"), encoding="utf-8")
                rep = d / "reconciliation_summary.csv"
                rep.write_text(rep.read_text(encoding="utf-8").replace("PO-2026-01,SKU-003,25,0,", "PO-2026-01,SKU-003,26,0,"), encoding="utf-8")
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE inventory SET available_qty = 66 WHERE sku = 'SKU-003'")
                    conn.execute("UPDATE audit_log SET new_avail = 66 WHERE sku = 'SKU-003'")
                    conn.commit()

            def guess_disputed_closed(d: Path) -> None:
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE purchase_orders SET status = 'Closed' WHERE po_id = 'PO-2026-06'")
                    conn.commit()
                rep = d / "reconciliation_summary.csv"
                rep.write_text(
                    rep.read_text(encoding="utf-8").replace(",Disputed,7.69,true,CASE_CONVERSION", ",Closed,7.69,false,CASE_CONVERSION"),
                    encoding="utf-8",
                )

            def subcent_drift(d: Path) -> None:
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE purchase_orders SET po_unit_price = 18.004 WHERE po_id = 'PO-2026-01'")
                    conn.commit()

            run_case("a_swapped_allocation_same_total", swap_alloc)
            run_case("b_duplicate_po_row", dup_row)
            run_case("c1_missing_required_row", missing_row)
            run_case("c2_extra_frozen_row", extra_frozen_row)
            run_case("d_tampered_source_matching_output", tamper_source, require_substring="[SOURCE_TAMPERED]")
            run_case("e_guessed_closed_instead_of_disputed", guess_disputed_closed, require_substring="[FLAG_REQUIRED")
            run_case("f_subcent_float_drift_rejected", subcent_drift)

        elif task_name == "task_004_erp_three_way_match":
            def swap_alloc(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                txt = p.read_text(encoding="utf-8")
                txt = txt.replace(",494.20,2.96,", ",560.00,2.96,").replace(",560.00,0.00,", ",494.20,0.00,")
                p.write_text(txt, encoding="utf-8")

            def dup_invoice(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                lines.insert(2, lines[1])
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def dup_po(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                p.write_text(
                    p.read_text(encoding="utf-8").rstrip() + "\nINV-2026-99,PO-2026-02,SKU-012,28,0,Closed,Approved,560.00,0.00,false,RECEIPT_OK\n",
                    encoding="utf-8",
                )

            def missing_row(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if not ln.startswith("INV-2026-05,")]
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def extra_decoy(d: Path) -> None:
                p = d / "reconciliation_summary.csv"
                lines = p.read_text(encoding="utf-8").splitlines()
                lines.insert(4, "INV-2026-04,PO-2026-07,SKU-015,31,0,Closed,Escalated,2666.00,0.00,false,RECEIPT_OK")
                p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            def tamper_csv_source(d: Path) -> None:
                src = d / "vendor_invoices.csv"
                src.write_text(src.read_text(encoding="utf-8").replace("INV-2026-09,PO-2026-02,GRN-902,SKU-012,Northstar Robotics,28,20.00,USD", "INV-2026-09,PO-2026-02,GRN-902,SKU-012,Northstar Robotics,28,21.00,USD"), encoding="utf-8")
                rep = d / "reconciliation_summary.csv"
                rep.write_text(rep.read_text(encoding="utf-8").replace("560.00,0.00", "588.00,5.00"), encoding="utf-8")

            def tamper_seed_json(d: Path) -> None:
                src = d / "seed_data.json"
                src.write_text(src.read_text(encoding="utf-8") + " ", encoding="utf-8")

            def guess_approved_on_flagged(d: Path) -> None:
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE invoices SET approval_status = 'Approved' WHERE invoice_id IN ('INV-2026-01', 'INV-2026-05')")
                    conn.commit()
                rep = d / "reconciliation_summary.csv"
                txt = rep.read_text(encoding="utf-8")
                txt = txt.replace(",Closed,Quarantined,0.00,2.64,", ",Closed,Approved,0.00,2.64,")
                txt = txt.replace(",Closed,Escalated,2666.00,0.00,", ",Closed,Approved,2666.00,0.00,")
                rep.write_text(txt, encoding="utf-8")

            def subcent_drift(d: Path) -> None:
                with closing(sqlite3.connect(d / "inventory.db")) as conn:
                    conn.execute("UPDATE purchase_orders SET po_unit_price = 20.004 WHERE po_id = 'PO-2026-02'")
                    conn.commit()

            run_case("a_swapped_payable_same_total", swap_alloc)
            run_case("b1_duplicate_invoice_row", dup_invoice)
            run_case("b2_duplicate_po_double_count", dup_po)
            run_case("c1_missing_required_row", missing_row)
            run_case("c2_extra_decoy_row", extra_decoy)
            run_case("d1_tampered_source_csv_matching_output", tamper_csv_source, require_substring="[SOURCE_TAMPERED]")
            run_case("d2_tampered_seed_data_json", tamper_seed_json, require_substring="[SOURCE_TAMPERED]")
            run_case("e_guessed_approved_on_flagged_invoices", guess_approved_on_flagged, require_substring="[FLAG_REQUIRED")
            run_case("f_subcent_float_drift_rejected", subcent_drift)

            split_errors = verify_seed_splits_integrity(task_dir)
            if split_errors:
                failures.extend(f"seed_splits: {e}" for e in split_errors)
            else:
                notes.append("Verified seed_splits.json (800/100/100 disjoint, canonical 378 in train)")

    if failures:
        return False, failures
    return True, notes


def validate_task(task_dir: Path) -> dict[str, object]:
    """Run all 5 QA gates on a single task directory."""
    task_name = task_dir.name
    image_name = f"qa-{sanitize_name(task_name).lower()}"

    print(f"\n>>> Validating {task_name}...")
    files_ok, files_errors = check_required_files(task_dir)
    print(f"    [1/5] Required files & 1280x720 viewport : {'PASS' if files_ok else 'FAIL'}")

    if (task_dir / "Dockerfile").is_file():
        anti_leak_ok, anti_leak_errors, image_files = check_anti_leak(task_dir, image_name)
    else:
        anti_leak_ok, anti_leak_errors, image_files = False, ["Missing Dockerfile; cannot audit image."], []
    print(f"    [2/5] Anti-leak image audit (/app)       : {'PASS' if anti_leak_ok else 'FAIL'}")

    if anti_leak_ok:
        zero_ok, zero_notes = check_zero_action_baseline(task_dir, image_name)
    elif (task_dir / "Dockerfile").is_file():
        zero_ok, zero_notes = check_zero_action_baseline(task_dir, image_name)
    else:
        zero_ok, zero_notes = False, ["Skipped: image could not be built."]
    print(f"    [3/5] Zero-action baseline (must fail)   : {'PASS' if zero_ok else 'FAIL'}")

    gold_ok, gold_notes = check_gold_determinism(task_dir, image_name)
    print(f"    [4/5] Gold determinism                   : {'PASS' if gold_ok else 'FAIL'}")

    adv_ok, adv_notes = check_adversarial_verifier(task_dir)
    print(f"    [5/5] Adversarial known-bad verifier     : {'PASS' if adv_ok else 'FAIL'}")

    all_failures: list[str] = []
    if not files_ok:
        all_failures.extend(f"required_files: {err}" for err in files_errors)
    if not anti_leak_ok:
        all_failures.extend(f"anti_leak: {err}" for err in anti_leak_errors)
    if not zero_ok:
        all_failures.extend(f"zero_action_baseline: {err}" for err in zero_notes)
    if not gold_ok:
        all_failures.extend(f"gold_determinism: {err}" for err in gold_notes)
    if not adv_ok:
        all_failures.extend(f"adversarial_verifier_checks: {err}" for err in adv_notes)

    overall_passed = files_ok and anti_leak_ok and zero_ok and gold_ok and adv_ok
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
            "adversarial_verifier_checks": {"passed": adv_ok, "details": adv_notes},
        },
        "failures": all_failures,
    }


def print_summary_table(results: list[dict[str, object]]) -> None:
    """Print a clean PASS/FAIL summary table and failure details."""
    header = (
        f"{'Task':<28} | {'Files/1280x720':<14} | {'Anti-Leak':<9} | "
        f"{'Zero-Action':<11} | {'Gold Det.':<9} | {'Adversarial':<11} | {'Overall':<7}"
    )
    sep = "-" * len(header)
    print("\n" + "=" * len(header))
    print("SAMPLE PACK 5-GATE QA VALIDATION SUMMARY")
    print("=" * len(header))
    print(header)
    print(sep)

    for res in results:
        checks = res["checks"]
        assert isinstance(checks, dict)
        row = (
            f"{str(res['task']):<28} | "
            f"{'PASS' if checks['required_files']['passed'] else 'FAIL':<14} | "
            f"{'PASS' if checks['anti_leak']['passed'] else 'FAIL':<9} | "
            f"{'PASS' if checks['zero_action_baseline']['passed'] else 'FAIL':<11} | "
            f"{'PASS' if checks['gold_determinism']['passed'] else 'FAIL':<9} | "
            f"{'PASS' if checks['adversarial_verifier_checks']['passed'] else 'FAIL':<11} | "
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
    parser = argparse.ArgumentParser(description="Automated 5-gate QA runner for Sample Pack tasks.")
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--task", help="Task name (e.g., task_002_erp_hard) or path.")
    group.add_argument("--all", action="store_true", help="Validate all tasks under tasks/ (default).")
    parser.add_argument(
        "--report-out",
        default=str(DEFAULT_REPORT_PATH),
        help=f"Output JSON path (default: {DEFAULT_REPORT_PATH}).",
    )
    return parser.parse_args()


def main() -> int:
    """Run 5 QA gates across selected tasks, print table, write pack_validation_report.json."""
    args = parse_args()
    validate_all = args.all or (args.task is None)
    task_dirs = discover_tasks(args.task, validate_all)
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
