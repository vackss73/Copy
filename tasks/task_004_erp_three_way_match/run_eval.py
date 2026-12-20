"""3-Gate evaluation harness for task_004_erp_three_way_match."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
TASK_ID = "task_004_erp_three_way_match"
DOMAIN = "erp_three_way_match"
DIFFICULTY = "frontier_hard"
IMAGE_NAME = "task-004"
CONTAINER_PORT = 5000
VIEWPORT = {"width": 1280, "height": 720}
METADATA_PATH = BASE_DIR / "metadata.json"
EVAL_REPORT_PATH = BASE_DIR / "eval_report.json"
SEED_DATA_PATH = BASE_DIR / "seed_data.json"
BRUTE_FORCE_REPORT_PATH = BASE_DIR / "parametric" / "brute_force_1000_report.json"
TRAJECTORY_PATH = BASE_DIR / "gold_solution" / "trajectory.jsonl"
GOLD_SUMMARY_PATH = BASE_DIR / "gold_solution" / "reconciliation_summary.csv"
ROOT_STALE_SUMMARY_PATH = BASE_DIR / "reconciliation_summary.csv"

EXPECTED_IMAGE_FILES = {"app.py", "seed.py", "seed_data.json", "vendor_invoices.csv", "inventory.db"}
FORBIDDEN_IMAGE_ENTRIES = {
    "verify.py",
    "prompt.md",
    "gold_solution",
    "eval_report.json",
    "eval_reports",
    "failure_traces",
    "parametric",
    "expected_state.json",
    "run_eval.py",
    "record_gold.py",
    "metadata.json",
    "discrepancy_report.csv",
    "reconciliation_summary.csv",
    ".git",
}
DETERMINISM_RUNS = 3


@dataclass
class GateResult:
    """Outcome of running verify.py inside a Docker container."""

    passed: bool
    exit_code: int
    output: str


def run_cmd(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command in BASE_DIR and capture output."""
    return subprocess.run(
        cmd,
        cwd=BASE_DIR,
        text=True,
        capture_output=True,
        check=check,
    )


def remove_container_if_exists(container_name: str) -> None:
    """Force-remove a Docker container if present."""
    run_cmd(["docker", "rm", "-f", container_name], check=False)


def verify_image_isolation() -> list[str]:
    """Confirm /app contains only runtime files and excludes verify.py, prompt.md, parametric, etc."""
    ls_proc = run_cmd(
        ["docker", "run", "--rm", "--entrypoint", "ls", IMAGE_NAME, "-A", "/app"]
    )
    actual_files = sorted(line.strip() for line in ls_proc.stdout.splitlines() if line.strip())
    if set(actual_files) != EXPECTED_IMAGE_FILES:
        raise RuntimeError(
            f"Docker image /app contents mismatch: expected {sorted(EXPECTED_IMAGE_FILES)}, "
            f"found {actual_files}."
        )

    find_proc = run_cmd(
        ["docker", "run", "--rm", "--entrypoint", "find", IMAGE_NAME, "/app", "-maxdepth", "3"]
    )
    leaked = [
        line.strip()
        for line in find_proc.stdout.splitlines()
        if line.strip() and Path(line.strip()).name in FORBIDDEN_IMAGE_ENTRIES
    ]
    if leaked:
        raise RuntimeError(f"Forbidden entries found in image /app: {leaked}")
    return actual_files


def get_mapped_host_port(container_name: str) -> int:
    """Discover the dynamically assigned host port mapped to CONTAINER_PORT."""
    proc = run_cmd(["docker", "port", container_name, f"{CONTAINER_PORT}/tcp"])
    for line in proc.stdout.splitlines():
        match = re.search(r":(\d+)\s*$", line.strip())
        if match:
            return int(match.group(1))
    raise RuntimeError(f"Could not determine mapped port for {container_name}: {proc.stdout!r}")


def wait_for_server(container_name: str, base_url: str, timeout_seconds: float = 20.0) -> None:
    """Wait until the containerized Flask server responds HTTP 200 on /health."""
    health_url = f"{base_url.rstrip('/')}/health"
    deadline = time.monotonic() + timeout_seconds
    last_error = "no response"
    while time.monotonic() < deadline:
        state = run_cmd(
            ["docker", "inspect", "-f", "{{.State.Running}}", container_name],
            check=False,
        )
        if state.stdout.strip() != "true":
            logs = run_cmd(["docker", "logs", container_name], check=False)
            raise RuntimeError(
                f"Container {container_name} stopped unexpectedly.\n"
                f"{logs.stdout}\n{logs.stderr}".strip()
            )
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {health_url}: {last_error}")


def start_fresh_container(container_name: str) -> str:
    """Start a fresh container on an ephemeral host port (-p 0:5000) and return base URL."""
    remove_container_if_exists(container_name)
    run_cmd(
        [
            "docker",
            "run",
            "-d",
            "--name",
            container_name,
            "-p",
            f"0:{CONTAINER_PORT}",
            IMAGE_NAME,
        ]
    )
    host_port = get_mapped_host_port(container_name)
    base_url = f"http://127.0.0.1:{host_port}"
    wait_for_server(container_name, base_url)
    return base_url


def run_verify_in_container(container_name: str, *, expect_pass: bool) -> GateResult:
    """Inject verify.py into /app, execute it inside container, and remove it afterwards."""
    verify_src = BASE_DIR / "verify.py"
    run_cmd(["docker", "cp", str(verify_src), f"{container_name}:/app/verify.py"])
    try:
        proc = run_cmd(
            ["docker", "exec", container_name, "python3", "/app/verify.py"],
            check=False,
        )
    finally:
        run_cmd(["docker", "exec", container_name, "rm", "-f", "/app/verify.py"], check=False)

    output = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
    passed = (proc.returncode == 0) if expect_pass else (proc.returncode != 0)
    return GateResult(passed=passed, exit_code=proc.returncode, output=output)


def read_png_dimensions(png_path: Path) -> tuple[int, int]:
    """Read (width, height) from a PNG file's IHDR header."""
    header = png_path.read_bytes()[:24]
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise RuntimeError(f"Invalid PNG image header in {png_path}")
    return struct.unpack(">II", header[16:24])


def validate_trajectory_artifacts() -> int:
    """Validate trajectory.jsonl selectors, 1280x720 PNGs, and center coordinates."""
    if not TRAJECTORY_PATH.is_file():
        raise RuntimeError(f"Missing trajectory file: {TRAJECTORY_PATH}")

    lines = [line for line in TRAJECTORY_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("trajectory.jsonl is empty.")

    for idx, line in enumerate(lines, start=1):
        entry = json.loads(line)
        if entry.get("step") != idx:
            raise RuntimeError(f"Expected step={idx} in trajectory.jsonl, got {entry.get('step')}.")
        frame_path = BASE_DIR / str(entry.get("screenshot_path", ""))
        if not frame_path.is_file():
            raise RuntimeError(f"Missing screenshot frame: {frame_path}")
        width, height = read_png_dimensions(frame_path)
        if (width, height) != (VIEWPORT["width"], VIEWPORT["height"]):
            raise RuntimeError(
                f"Step {idx} screenshot size is {width}x{height}, "
                f"expected {VIEWPORT['width']}x{VIEWPORT['height']}."
            )
        action = entry.get("action") or {}
        if not action.get("selector"):
            raise RuntimeError(f"Step {idx} missing CSS selector.")
        coords = action.get("coordinates") or {}
        if not isinstance(coords.get("x"), int) or not isinstance(coords.get("y"), int):
            raise RuntimeError(f"Step {idx} missing integer center coordinates: {coords}")
        if not (0 <= coords["x"] < VIEWPORT["width"] and 0 <= coords["y"] < VIEWPORT["height"]):
            raise RuntimeError(
                f"Step {idx} coordinates {coords} fall outside viewport {VIEWPORT}."
            )
    return len(lines)


def load_seed_id() -> int | None:
    """Read seed_id from seed_data.json when present."""
    if not SEED_DATA_PATH.is_file():
        return None
    try:
        payload = json.loads(SEED_DATA_PATH.read_text(encoding="utf-8"))
        val = payload.get("seed_id")
        return int(val) if isinstance(val, int) else None
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def load_brute_force_summary(seed_id: int | None) -> dict[str, object] | None:
    """Extract a compact summary from parametric/brute_force_1000_report.json when present."""
    if not BRUTE_FORCE_REPORT_PATH.is_file():
        return None
    try:
        raw = json.loads(BRUTE_FORCE_REPORT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    summary: dict[str, object] = {
        "report_path": "parametric/brute_force_1000_report.json",
        "execution_mode": raw.get("execution_mode"),
        "total_seeds": raw.get("total_seeds"),
        "valid_seeds": raw.get("valid_seeds"),
        "rejected_seeds": raw.get("rejected_seeds"),
        "checks_per_seed": raw.get("checks_per_seed"),
        "total_checks_run": raw.get("total_checks_run"),
        "exploits_found_count": len(raw.get("exploits_found") or []),
        "runtime_seconds": raw.get("runtime_seconds"),
    }
    if seed_id is not None:
        for entry in raw.get("top_10_seeds") or []:
            if isinstance(entry, dict) and entry.get("seed_id") == seed_id:
                summary["canonical_seed_rank"] = entry.get("rank")
                summary["canonical_seed_composite_score"] = entry.get("composite_score")
                summary["canonical_seed_complexity_score"] = entry.get("complexity_score")
                summary["canonical_seed_optimal_gui_steps"] = entry.get("optimal_gui_steps")
                break
    return summary


def write_metadata(*, seed_id: int | None, total_steps: int, passed_runs: int) -> None:
    """Write metadata.json with task identity, seed_id, 1280x720 viewport, step count, and determinism."""
    payload: dict[str, object] = {
        "task_id": TASK_ID,
        "domain": DOMAIN,
        "difficulty": DIFFICULTY,
    }
    if seed_id is not None:
        payload["seed_id"] = seed_id
    payload.update(
        {
            "viewport": VIEWPORT,
            "total_steps": total_steps,
            "determinism": f"{passed_runs}/{DETERMINISM_RUNS}",
        }
    )
    METADATA_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_eval_report(
    *,
    seed_id: int | None,
    image_files: list[str],
    gate1: GateResult | None,
    gate2_results: list[GateResult],
    step_counts: list[int],
    cleaned_up: bool,
    error_message: str | None,
) -> None:
    """Write eval_report.json while preserving any existing live_model_eval disclosure block."""
    existing_live_eval: object = None
    if EVAL_REPORT_PATH.is_file():
        try:
            existing = json.loads(EVAL_REPORT_PATH.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and "live_model_eval" in existing:
                existing_live_eval = existing["live_model_eval"]
        except (OSError, json.JSONDecodeError):
            existing_live_eval = None

    passed_runs = sum(1 for res in gate2_results if res.passed)
    total_steps = step_counts[-1] if step_counts else 0
    anti_leak_ok = bool(image_files) and set(image_files) == EXPECTED_IMAGE_FILES
    overall_passed = (
        error_message is None
        and anti_leak_ok
        and gate1 is not None
        and gate1.passed
        and passed_runs == DETERMINISM_RUNS
        and cleaned_up
    )

    payload: dict[str, object] = {
        "task_id": TASK_ID,
        "domain": DOMAIN,
        "difficulty": DIFFICULTY,
        "seed_id": seed_id,
        "evaluated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "viewport": VIEWPORT,
        "total_steps": total_steps,
        "determinism": f"{passed_runs}/{DETERMINISM_RUNS}",
        "image_app_files": image_files,
        "anti_leak_audit": {
            "passed": anti_leak_ok,
            "expected_files": sorted(EXPECTED_IMAGE_FILES),
            "forbidden_entries_excluded": sorted(FORBIDDEN_IMAGE_ENTRIES),
        },
        "gate_1_zero_action_baseline": {
            "passed": bool(gate1 and gate1.passed),
            "exit_code": gate1.exit_code if gate1 is not None else None,
            "output": gate1.output if gate1 is not None else None,
        },
        "gate_2_gold_determinism": {
            "passed": passed_runs == DETERMINISM_RUNS and len(set(step_counts)) == 1,
            "passed_runs": passed_runs,
            "required_runs": DETERMINISM_RUNS,
            "steps_per_run": step_counts,
        },
        "cleanup_passed": cleaned_up,
        "overall_passed": overall_passed,
        "error": error_message,
    }
    bf_summary = load_brute_force_summary(seed_id)
    if bf_summary is not None:
        payload["brute_force_1000"] = bf_summary
    if existing_live_eval is not None:
        payload["live_model_eval"] = existing_live_eval

    EVAL_REPORT_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def print_summary(
    *,
    image_files: list[str],
    gate1: GateResult | None,
    gate2_results: list[GateResult],
    step_counts: list[int],
    cleaned_up: bool,
    error_message: str | None,
) -> None:
    """Print the 3-gate evaluation summary report."""
    passed_runs = sum(1 for res in gate2_results if res.passed)
    determinism = f"{passed_runs}/{DETERMINISM_RUNS}"
    total_steps = step_counts[-1] if step_counts else 0

    print("\n" + "=" * 72)
    print("TASK_004_ERP_THREE_WAY_MATCH 3-GATE EVALUATION REPORT")
    print("=" * 72)
    print(f"Image /app files : {', '.join(image_files) if image_files else 'N/A'}")
    print(
        "Reward-hack gate : "
        + (
            "PASS (verify.py, prompt.md, gold_solution, parametric excluded)"
            if image_files and set(image_files) == EXPECTED_IMAGE_FILES
            else "FAIL"
        )
    )
    if gate1 is not None:
        print(
            f"Gate 1 (Initial) : {'PASS (initial state failed as expected)' if gate1.passed else 'FAIL'} "
            f"[exit={gate1.exit_code}]"
        )
    else:
        print("Gate 1 (Initial) : NOT RUN")

    print(
        f"Gate 2 (Gold 3x) : {determinism} PASS"
        + (f" (steps per run: {step_counts})" if step_counts else "")
    )
    print(f"Total UI Steps   : {total_steps}")
    print(f"Viewport         : {VIEWPORT['width']}x{VIEWPORT['height']}")
    print(f"Metadata written : {'YES (' + METADATA_PATH.name + ')' if METADATA_PATH.is_file() else 'NO'}")
    print(f"Cleanup          : {'PASS (container removed)' if cleaned_up else 'FAIL'}")

    overall = (
        error_message is None
        and gate1 is not None
        and gate1.passed
        and passed_runs == DETERMINISM_RUNS
        and cleaned_up
    )
    print(f"Overall Result   : {'PASS' if overall else 'FAIL'}")
    if error_message:
        print(f"Error            : {error_message}")
    print("=" * 72)


def main() -> int:
    """Build Docker image, run Gate 1, run 3x Gate 2 determinism loop, and write metadata.json."""
    container_name = f"erp-3way-eval-{os.getpid()}"
    image_files: list[str] = []
    gate1: GateResult | None = None
    gate2_results: list[GateResult] = []
    step_counts: list[int] = []
    cleaned_up = False
    error_message: str | None = None

    if ROOT_STALE_SUMMARY_PATH.exists():
        ROOT_STALE_SUMMARY_PATH.unlink()

    try:
        print("[1/4] Building Docker image task-004 and verifying /app isolation...")
        remove_container_if_exists(container_name)
        run_cmd(["docker", "build", "-t", IMAGE_NAME, "."])
        image_files = verify_image_isolation()
        print(f"      Image /app verified: {image_files}")

        print("[2/4] Running Gate 1: Initial untouched container must FAIL verify.py...")
        base_url = start_fresh_container(container_name)
        try:
            gate1 = run_verify_in_container(container_name, expect_pass=False)
            print(gate1.output)
            if not gate1.passed:
                raise RuntimeError("Gate 1 failed: untouched container unexpectedly passed verify.py.")
        finally:
            remove_container_if_exists(container_name)

        print(f"[3/4] Running Gate 2: {DETERMINISM_RUNS} consecutive fresh container + gold runs...")
        for run_idx in range(1, DETERMINISM_RUNS + 1):
            print(f"      --- Determinism Run {run_idx}/{DETERMINISM_RUNS} ---")
            if GOLD_SUMMARY_PATH.exists():
                GOLD_SUMMARY_PATH.unlink()
            base_url = start_fresh_container(container_name)
            try:
                gold_proc = run_cmd(
                    [
                        sys.executable,
                        str(BASE_DIR / "record_gold.py"),
                        "--url",
                        base_url,
                        "--viewport-width",
                        str(VIEWPORT["width"]),
                        "--viewport-height",
                        str(VIEWPORT["height"]),
                    ]
                )
                if gold_proc.stdout.strip():
                    print("      " + gold_proc.stdout.strip())
                if not GOLD_SUMMARY_PATH.is_file():
                    raise RuntimeError(f"Run {run_idx}: {GOLD_SUMMARY_PATH} not created.")

                steps = validate_trajectory_artifacts()
                step_counts.append(steps)

                run_cmd(
                    [
                        "docker",
                        "cp",
                        str(GOLD_SUMMARY_PATH),
                        f"{container_name}:/app/reconciliation_summary.csv",
                    ]
                )
                gate2 = run_verify_in_container(container_name, expect_pass=True)
                gate2_results.append(gate2)
                print(gate2.output)
                if not gate2.passed:
                    raise RuntimeError(f"Gate 2 failed on determinism run {run_idx}.")
            finally:
                remove_container_if_exists(container_name)

        if len(set(step_counts)) != 1:
            raise RuntimeError(f"Non-deterministic step counts across runs: {step_counts}")

        print("[4/4] Writing metadata.json and eval_report.json...")
        seed_id = load_seed_id()
        write_metadata(
            seed_id=seed_id,
            total_steps=step_counts[-1],
            passed_runs=sum(1 for res in gate2_results if res.passed),
        )
    except Exception as exc:
        error_message = str(exc)
        if isinstance(exc, subprocess.CalledProcessError):
            detail = "\n".join(part for part in (exc.stdout.strip(), exc.stderr.strip()) if part)
            if detail:
                error_message = f"{exc}\n{detail}"
    finally:
        remove_container_if_exists(container_name)
        check_leftover = run_cmd(
            ["docker", "ps", "-a", "--filter", f"name=^{container_name}$", "--format", "{{.Names}}"],
            check=False,
        )
        cleaned_up = container_name not in check_leftover.stdout.splitlines()

    write_eval_report(
        seed_id=load_seed_id(),
        image_files=image_files,
        gate1=gate1,
        gate2_results=gate2_results,
        step_counts=step_counts,
        cleaned_up=cleaned_up,
        error_message=error_message,
    )

    print_summary(
        image_files=image_files,
        gate1=gate1,
        gate2_results=gate2_results,
        step_counts=step_counts,
        cleaned_up=cleaned_up,
        error_message=error_message,
    )
    passed_runs = sum(1 for res in gate2_results if res.passed)
    return 0 if (
        error_message is None
        and gate1 is not None
        and gate1.passed
        and passed_runs == DETERMINISM_RUNS
        and cleaned_up
    ) else 1


if __name__ == "__main__":
    sys.exit(main())
