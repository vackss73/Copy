"""One-command evaluation harness for task_001_inventory."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
IMAGE_NAME = "task-001"
CONTAINER_NAME = "inv-sandbox"
APP_URL = "http://localhost:5000"
HEALTH_URL = f"{APP_URL}/health"
EXPECTED_IMAGE_FILES = {"app.py", "seed.py", "physical_audit.csv", "inventory.db"}


@dataclass
class GateResult:
    """Result from running verify.py inside the evaluation container."""

    name: str
    passed: bool
    exit_code: int
    output: str


def run_cmd(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command and return the completed process."""
    return subprocess.run(
        cmd,
        cwd=BASE_DIR,
        text=True,
        capture_output=True,
        check=check,
    )


def remove_container_if_exists() -> None:
    """Force-remove the sandbox container if it exists."""
    run_cmd(["docker", "rm", "-f", CONTAINER_NAME], check=False)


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


def verify_image_contents() -> list[str]:
    """Confirm the built Docker image contains only the allowed files in /app."""
    proc = run_cmd(
        ["docker", "run", "--rm", "--entrypoint", "ls", IMAGE_NAME, "-A", "/app"]
    )
    actual_files = sorted(line.strip() for line in proc.stdout.splitlines() if line.strip())
    if set(actual_files) != EXPECTED_IMAGE_FILES:
        raise RuntimeError(
            "Image /app contents mismatch! "
            f"Expected {sorted(EXPECTED_IMAGE_FILES)}, found {actual_files}."
        )
    return actual_files


def run_verify_gate(gate_name: str, *, expect_pass: bool) -> GateResult:
    """Copy verify.py into /app, execute it inside the container, and remove it afterwards."""
    verify_src = BASE_DIR / "verify.py"
    run_cmd(["docker", "cp", str(verify_src), f"{CONTAINER_NAME}:/app/verify.py"])
    try:
        proc = run_cmd(
            ["docker", "exec", CONTAINER_NAME, "python3", "/app/verify.py"],
            check=False,
        )
    finally:
        run_cmd(["docker", "exec", CONTAINER_NAME, "rm", "-f", "/app/verify.py"], check=False)

    combined_output = "\n".join(
        part for part in (proc.stdout.strip(), proc.stderr.strip()) if part
    )
    gate_passed = (proc.returncode == 0) if expect_pass else (proc.returncode != 0)
    return GateResult(
        name=gate_name,
        passed=gate_passed,
        exit_code=proc.returncode,
        output=combined_output,
    )


def print_summary(
    *,
    image_files: list[str],
    gate1: GateResult | None,
    gate2: GateResult | None,
    trajectory_steps: int,
    cleaned_up: bool,
    error_message: str | None,
) -> None:
    """Print a concise evaluation summary report."""
    print("\n" + "=" * 68)
    print("TASK_001_INVENTORY EVALUATION REPORT")
    print("=" * 68)
    print(f"Image /app files : {', '.join(image_files) if image_files else 'N/A'}")
    reward_hack_ok = bool(image_files) and set(image_files) == EXPECTED_IMAGE_FILES
    print(
        f"Reward-hack check: {'PASS (verify.py and prompt.md absent)' if reward_hack_ok else 'FAIL'}"
    )

    if gate1 is not None:
        status1 = "PASS (initial state failed as expected)" if gate1.passed else "FAIL"
        print(f"Gate 1 (Initial) : {status1} [exit={gate1.exit_code}]")
    else:
        print("Gate 1 (Initial) : NOT RUN")

    print(f"Gold Trajectory  : {trajectory_steps} UI step(s) recorded")

    if gate2 is not None:
        status2 = "PASS (gold trajectory verified)" if gate2.passed else "FAIL"
        print(f"Gate 2 (Gold)    : {status2} [exit={gate2.exit_code}]")
    else:
        print("Gate 2 (Gold)    : NOT RUN")

    print(f"Cleanup          : {'PASS (container removed)' if cleaned_up else 'FAIL'}")

    overall = (
        error_message is None
        and gate1 is not None
        and gate1.passed
        and gate2 is not None
        and gate2.passed
        and cleaned_up
    )
    print(f"Overall Result   : {'PASS' if overall else 'FAIL'}")
    if error_message:
        print(f"Error            : {error_message}")
    print("=" * 68)


def main() -> int:
    """Execute the full container build, Gate 1, gold recording, Gate 2, and cleanup."""
    report_path = BASE_DIR / "discrepancy_report.csv"
    trajectory_path = BASE_DIR / "gold_solution" / "trajectory.jsonl"

    image_files: list[str] = []
    gate1: GateResult | None = None
    gate2: GateResult | None = None
    trajectory_steps = 0
    cleaned_up = False
    error_message: str | None = None

    try:
        print("[1/5] Building Docker image and starting fresh inv-sandbox container...")
        remove_container_if_exists()
        if report_path.exists():
            report_path.unlink()

        run_cmd(["docker", "build", "-t", IMAGE_NAME, "."])
        image_files = verify_image_contents()
        print(f"      Image /app verified: {image_files}")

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

        print("[2/5] Running Gate 1: verify.py on untouched container...")
        gate1 = run_verify_gate("Gate 1", expect_pass=False)
        print(gate1.output)
        if not gate1.passed:
            raise RuntimeError("Gate 1 failed: untouched container unexpectedly passed verify.py.")

        print("[3/5] Running record_gold.py via headless Chromium...")
        gold_proc = run_cmd([sys.executable, str(BASE_DIR / "record_gold.py")])
        if gold_proc.stdout.strip():
            print(gold_proc.stdout.strip())
        if not report_path.is_file():
            raise RuntimeError(f"record_gold.py did not create {report_path}.")

        if trajectory_path.is_file():
            trajectory_steps = sum(
                1 for line in trajectory_path.read_text(encoding="utf-8").splitlines() if line.strip()
            )

        print("[4/5] Copying discrepancy_report.csv into /app/ and running Gate 2...")
        run_cmd(["docker", "cp", str(report_path), f"{CONTAINER_NAME}:/app/discrepancy_report.csv"])
        gate2 = run_verify_gate("Gate 2", expect_pass=True)
        print(gate2.output)
        if not gate2.passed:
            raise RuntimeError("Gate 2 failed: gold trajectory did not pass verify.py.")

    except Exception as exc:
        error_message = str(exc)
        if isinstance(exc, subprocess.CalledProcessError):
            detail = "\n".join(
                part for part in (exc.stdout.strip(), exc.stderr.strip()) if part
            )
            if detail:
                error_message = f"{exc}\n{detail}"
    finally:
        print("[5/5] Cleaning up inv-sandbox container...")
        remove_container_if_exists()
        check_leftover = run_cmd(
            ["docker", "ps", "-a", "--filter", f"name=^{CONTAINER_NAME}$", "--format", "{{.Names}}"],
            check=False,
        )
        cleaned_up = CONTAINER_NAME not in check_leftover.stdout.splitlines()

    print_summary(
        image_files=image_files,
        gate1=gate1,
        gate2=gate2,
        trajectory_steps=trajectory_steps,
        cleaned_up=cleaned_up,
        error_message=error_message,
    )
    return 0 if (
        error_message is None
        and gate1 is not None
        and gate1.passed
        and gate2 is not None
        and gate2.passed
        and cleaned_up
    ) else 1


if __name__ == "__main__":
    sys.exit(main())
