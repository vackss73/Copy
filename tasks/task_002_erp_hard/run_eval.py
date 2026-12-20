"""3-Gate Lab-Standard evaluation harness for task_002_erp_hard."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
TASK_ID = "task_002_erp_hard"
DOMAIN = "erp_inventory"
DIFFICULTY = "hard"
IMAGE_NAME = "task-002"
CONTAINER_NAME = "erp-hard-sandbox"
APP_URL = "http://localhost:5000"
HEALTH_URL = f"{APP_URL}/health"
VIEWPORT = {"width": 1280, "height": 720}
METADATA_PATH = BASE_DIR / "metadata.json"
TRAJECTORY_PATH = BASE_DIR / "gold_solution" / "trajectory.jsonl"
REPORT_PATH = BASE_DIR / "discrepancy_report.csv"

EXPECTED_IMAGE_FILES = {"app.py", "seed.py", "physical_audit.csv", "inventory.db"}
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


def remove_container_if_exists() -> None:
    """Force-remove the sandbox container if present."""
    run_cmd(["docker", "rm", "-f", CONTAINER_NAME], check=False)


def verify_image_isolation() -> list[str]:
    """Confirm verify.py and prompt.md are excluded and only expected files exist in /app."""
    proc = run_cmd(
        ["docker", "run", "--rm", "--entrypoint", "ls", IMAGE_NAME, "-A", "/app"]
    )
    actual_files = sorted(line.strip() for line in proc.stdout.splitlines() if line.strip())
    if set(actual_files) != EXPECTED_IMAGE_FILES:
        raise RuntimeError(
            "Docker image /app contents mismatch! "
            f"Expected {sorted(EXPECTED_IMAGE_FILES)}, found {actual_files}."
        )
    return actual_files


def wait_for_server(timeout_seconds: float = 20.0) -> None:
    """Wait until the containerized Flask server responds healthy on port 5000."""
    deadline = time.monotonic() + timeout_seconds
    last_error = "no response"
    while time.monotonic() < deadline:
        state = run_cmd(
            ["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER_NAME],
            check=False,
        )
        if state.stdout.strip() != "true":
            logs = run_cmd(["docker", "logs", CONTAINER_NAME], check=False)
            raise RuntimeError(
                f"Container {CONTAINER_NAME} stopped unexpectedly.\n"
                f"{logs.stdout}\n{logs.stderr}".strip()
            )
        try:
            with urllib.request.urlopen(HEALTH_URL, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {HEALTH_URL}: {last_error}")


def start_fresh_container() -> None:
    """Remove any old container, start a fresh container on port 5000, and wait for /health."""
    remove_container_if_exists()
    run_cmd(
        [
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER_NAME,
            "-p",
            "5000:5000",
            IMAGE_NAME,
        ]
    )
    wait_for_server()


def run_verify_in_container(*, expect_pass: bool) -> GateResult:
    """Copy verify.py into /app, run it inside the container, and remove it afterwards."""
    verify_src = BASE_DIR / "verify.py"
    run_cmd(["docker", "cp", str(verify_src), f"{CONTAINER_NAME}:/app/verify.py"])
    try:
        proc = run_cmd(
            ["docker", "exec", CONTAINER_NAME, "python3", "/app/verify.py"],
            check=False,
        )
    finally:
        run_cmd(["docker", "exec", CONTAINER_NAME, "rm", "-f", "/app/verify.py"], check=False)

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
    """Validate that trajectory.jsonl contains selectors, 1280x720 PNGs, and coordinates."""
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


def write_metadata(*, total_steps: int, passed_runs: int) -> None:
    """Write metadata.json summarizing task identity, viewport, step count, and determinism."""
    payload = {
        "task_id": TASK_ID,
        "domain": DOMAIN,
        "difficulty": DIFFICULTY,
        "viewport": VIEWPORT,
        "total_steps": total_steps,
        "determinism": f"{passed_runs}/{DETERMINISM_RUNS}",
    }
    METADATA_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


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
    print("TASK_002_ERP_HARD 3-GATE EVALUATION REPORT")
    print("=" * 72)
    print(f"Image /app files : {', '.join(image_files) if image_files else 'N/A'}")
    print(
        "Reward-hack gate : "
        + (
            "PASS (verify.py & prompt.md excluded)"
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
    image_files: list[str] = []
    gate1: GateResult | None = None
    gate2_results: list[GateResult] = []
    step_counts: list[int] = []
    cleaned_up = False
    error_message: str | None = None

    try:
        print("[1/4] Building Docker image task-002 and verifying /app isolation...")
        remove_container_if_exists()
        run_cmd(["docker", "build", "-t", IMAGE_NAME, "."])
        image_files = verify_image_isolation()
        print(f"      Image /app verified: {image_files}")

        print("[2/4] Running Gate 1: Initial untouched container must FAIL verify.py...")
        if REPORT_PATH.exists():
            REPORT_PATH.unlink()
        start_fresh_container()
        try:
            gate1 = run_verify_in_container(expect_pass=False)
            print(gate1.output)
            if not gate1.passed:
                raise RuntimeError("Gate 1 failed: untouched container unexpectedly passed verify.py.")
        finally:
            remove_container_if_exists()

        print(f"[3/4] Running Gate 2: {DETERMINISM_RUNS} consecutive fresh container + gold runs...")
        for run_idx in range(1, DETERMINISM_RUNS + 1):
            print(f"      --- Determinism Run {run_idx}/{DETERMINISM_RUNS} ---")
            if REPORT_PATH.exists():
                REPORT_PATH.unlink()
            start_fresh_container()
            try:
                gold_proc = run_cmd(
                    [
                        sys.executable,
                        str(BASE_DIR / "record_gold.py"),
                        "--viewport-width",
                        str(VIEWPORT["width"]),
                        "--viewport-height",
                        str(VIEWPORT["height"]),
                    ]
                )
                if gold_proc.stdout.strip():
                    print("      " + gold_proc.stdout.strip())
                if not REPORT_PATH.is_file():
                    raise RuntimeError(f"Run {run_idx}: discrepancy_report.csv not created.")

                steps = validate_trajectory_artifacts()
                step_counts.append(steps)

                run_cmd(["docker", "cp", str(REPORT_PATH), f"{CONTAINER_NAME}:/app/discrepancy_report.csv"])
                gate2 = run_verify_in_container(expect_pass=True)
                gate2_results.append(gate2)
                print(gate2.output)
                if not gate2.passed:
                    raise RuntimeError(f"Gate 2 failed on determinism run {run_idx}.")
            finally:
                remove_container_if_exists()

        if len(set(step_counts)) != 1:
            raise RuntimeError(f"Non-deterministic step counts across runs: {step_counts}")

        print("[4/4] Writing metadata.json...")
        write_metadata(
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
        remove_container_if_exists()
        check_leftover = run_cmd(
            ["docker", "ps", "-a", "--filter", f"name=^{CONTAINER_NAME}$", "--format", "{{.Names}}"],
            check=False,
        )
        cleaned_up = CONTAINER_NAME not in check_leftover.stdout.splitlines()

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
