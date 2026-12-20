"""Shared Blind GUI Model Benchmark runner for ERP RL Pack tasks."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from playwright.sync_api import Error as PlaywrightError, Page, sync_playwright
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/free"
DEFAULT_DELAY = 1.0
MAX_STEPS_FLOOR = 30
MAX_STEPS_GOLD_MULTIPLIER = 1.8
DEFAULT_TEMPERATURE = 0.0
DEFAULT_TOP_P = 1.0
DEFAULT_MAX_TOKENS = 4096
CONTAINER_PORT = 5000
VIEWPORT = {"width": 1280, "height": 720}

ALLOWED_ACTIONS = {"click", "fill", "write_report", "done"}
RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
MAX_HTTP_RETRIES = 5
RETRY_BASE_SECONDS = 15.0
FORBIDDEN_IMAGE_ENTRIES = {
    "verify.py",
    "prompt.md",
    "gold_solution",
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
OUTPUT_FILES_EXCLUDED_FROM_PROMPT = {
    "discrepancy_report.csv",
    "reconciliation_summary.csv",
    "metadata.json",
    "eval_report.json",
    "eval_report_nemotron550b.json",
    "pack_validation_report.json",
    "expected_state.json",
    "seed_data.json",
    "verify.py",
    "prompt.md",
    "seed.py",
    "app.py",
}


def sanitize_name(raw: str) -> str:
    """Convert a model or task identifier into a filesystem-safe stem."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw.strip()).strip("_")
    return cleaned or "item"


def resolve_task_dir(task_dir_arg: str) -> Path:
    """Resolve --task-dir relative to CWD or repository root."""
    candidate = Path(task_dir_arg)
    if candidate.exists():
        resolved = candidate.resolve()
    else:
        resolved = (REPO_ROOT / task_dir_arg).resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(f"Task directory not found: {task_dir_arg}")
    return resolved


def run_cmd(cmd: list[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command in cwd and capture stdout/stderr."""
    return subprocess.run(
        cmd,
        cwd=cwd,
        text=True,
        capture_output=True,
        check=check,
    )


def audit_image_anti_leak(task_dir: Path, image_name: str) -> list[str]:
    """Verify anti-leak exclusions inside /app for an existing Docker image."""
    ls_proc = run_cmd(
        ["docker", "run", "--rm", "--entrypoint", "ls", image_name, "-A", "/app"],
        cwd=task_dir,
    )
    actual_entries = sorted(line.strip() for line in ls_proc.stdout.splitlines() if line.strip())
    leaked = sorted(set(actual_entries) & FORBIDDEN_IMAGE_ENTRIES)
    if leaked:
        raise RuntimeError(
            f"Image {image_name} failed anti-leak audit; forbidden entries in /app: {leaked}"
        )
    return actual_entries


def build_and_audit_image(task_dir: Path, image_name: str) -> list[str]:
    """Build the task Docker image and verify anti-leak exclusions inside /app."""
    dockerfile = task_dir / "Dockerfile"
    if not dockerfile.is_file():
        raise FileNotFoundError(f"Missing Dockerfile in {task_dir}")

    run_cmd(["docker", "build", "-t", image_name, "."], cwd=task_dir)
    return audit_image_anti_leak(task_dir, image_name)


def remove_container_if_exists(container_name: str, cwd: Path) -> None:
    """Force-remove a Docker container if it exists."""
    run_cmd(["docker", "rm", "-f", container_name], cwd=cwd, check=False)


def get_mapped_host_port(container_name: str, container_port: int, cwd: Path) -> int:
    """Discover the dynamically assigned host port mapped to container_port."""
    proc = run_cmd(
        ["docker", "port", container_name, f"{container_port}/tcp"],
        cwd=cwd,
    )
    for line in proc.stdout.splitlines():
        match = re.search(r":(\d+)\s*$", line.strip())
        if match:
            return int(match.group(1))
    raise RuntimeError(
        f"Could not determine mapped host port for {container_name}:{container_port}. "
        f"Output: {proc.stdout!r}"
    )


def wait_for_server(container_name: str, base_url: str, cwd: Path, timeout_seconds: float = 20.0) -> None:
    """Wait until the containerized web server responds healthy on the mapped host port."""
    health_url = f"{base_url.rstrip('/')}/health"
    root_url = f"{base_url.rstrip('/')}/"
    deadline = time.monotonic() + timeout_seconds
    last_error = "no response"

    while time.monotonic() < deadline:
        state = run_cmd(
            ["docker", "inspect", "-f", "{{.State.Running}}", container_name],
            cwd=cwd,
            check=False,
        )
        if state.stdout.strip() != "true":
            logs = run_cmd(["docker", "logs", container_name], cwd=cwd, check=False)
            raise RuntimeError(
                f"Container {container_name} stopped unexpectedly.\n"
                f"{logs.stdout}\n{logs.stderr}".strip()
            )
        for check_url in (health_url, root_url):
            try:
                with urllib.request.urlopen(check_url, timeout=1.5) as resp:
                    if resp.status == 200:
                        return
            except urllib.error.HTTPError as exc:
                if check_url == root_url and exc.code < 500:
                    return
                last_error = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = str(exc)
        time.sleep(0.25)

    raise TimeoutError(f"Timed out waiting for {base_url}: {last_error}")


def start_fresh_container(
    *,
    task_dir: Path,
    image_name: str,
    container_name: str,
    container_port: int = CONTAINER_PORT,
    seed_dir: Path | None = None,
    input_filenames: list[str] | None = None,
) -> str:
    """Start a fresh container bound to a dynamic free host port (-p 0:5000) and wait for readiness."""
    remove_container_if_exists(container_name, task_dir)
    cmd = [
        "docker",
        "run",
        "-d",
        "--name",
        container_name,
        "-p",
        f"0:{container_port}",
    ]
    if seed_dir is not None:
        resolved_seed = seed_dir.resolve()
        seed_json = resolved_seed / "seed_data.json"
        if seed_json.is_file():
            cmd.extend(["-v", f"{seed_json}:/app/seed_data.json:ro", "-e", "ERP_FORCE_RESEED=1"])
        for filename in input_filenames or []:
            candidate = resolved_seed / filename
            if candidate.is_file() and filename not in OUTPUT_FILES_EXCLUDED_FROM_PROMPT:
                cmd.extend(["-v", f"{candidate}:/app/{filename}:ro"])
    cmd.append(image_name)
    run_cmd(cmd, cwd=task_dir)
    host_port = get_mapped_host_port(container_name, container_port, task_dir)
    base_url = f"http://127.0.0.1:{host_port}"
    wait_for_server(container_name, base_url, task_dir)
    return base_url


def collect_task_input_files(
    task_dir: Path,
    prompt_text: str,
    *,
    seed_dir: Path | None = None,
) -> list[tuple[str, str]]:
    """Collect ground-truth input files (e.g. physical_audit.csv) referenced by the task."""
    candidates: list[str] = []
    search_dirs = [seed_dir, task_dir] if seed_dir is not None else [task_dir]
    if any((d / "physical_audit.csv").is_file() for d in search_dirs):
        candidates.append("physical_audit.csv")

    for match in re.findall(r"\b([A-Za-z0-9._-]+\.(?:csv|json|txt))\b", prompt_text):
        if match in OUTPUT_FILES_EXCLUDED_FROM_PROMPT or match in candidates:
            continue
        if any((d / match).is_file() for d in search_dirs):
            candidates.append(match)

    collected: list[tuple[str, str]] = []
    for filename in candidates:
        for base in search_dirs:
            path = base / filename
            if path.is_file():
                collected.append((filename, path.read_text(encoding="utf-8")))
                break
    return collected


def resolve_report_filename(prompt_text: str) -> str:
    """Resolve the task's required output CSV filename from prompt.md."""
    if "reconciliation_summary.csv" in prompt_text:
        return "reconciliation_summary.csv"
    return "discrepancy_report.csv"


def build_system_prompt(report_filename: str = "discrepancy_report.csv") -> str:
    """Build strict blind action schema prompt with persistent scratchpad notes."""
    return (
        "You are an autonomous GUI agent operating a web browser via Playwright.\n"
        "You must solve the user's task using ONLY the task prompt, the provided input files, "
        "the current page ARIA accessibility snapshot, and your prior action history.\n\n"
        "Respond with a SINGLE valid JSON object (no markdown fences or extra text) matching this exact schema:\n"
        "{\n"
        '  "thought": "<concise reasoning for your next step>",\n'
        '  "notes": "<persistent scratchpad: record rules learned, items already updated, and remaining work>",\n'
        '  "action": "click" | "fill" | "write_report" | "done",\n'
        '  "selector": "<Playwright selector string for click or fill, otherwise null>",\n'
        '  "value": "<string value for fill, otherwise null>",\n'
        '  "csv_text": "<complete CSV file text for write_report, otherwise null>"\n'
        "}\n\n"
        "Allowed actions:\n"
        '- click: click the single element matched by "selector".\n'
        '- fill: fill the single input matched by "selector" with "value".\n'
        f'- write_report: write {report_filename} using the exact CSV content in "csv_text".\n'
        f"- done: finish once all portal updates are saved and {report_filename} is written.\n"
        'Note: Your latest "notes" field and compact action log are carried into every future step.\n\n'
        "Selector guidelines:\n"
        '- Provide a Playwright selector string directly (for example: a[href="/path"], '
        'role=link[name="Tab Name"], [aria-label="Field Label"], '
        'tr:has-text("ROW-ID") button:has-text("Button Label")).\n'
        "- Do not output Python code (such as page.locator(...)).\n"
        "- A selector must uniquely match one visible element."
    )


def build_step_message(
    *,
    prompt_text: str,
    input_files: list[tuple[str, str]],
    step: int,
    max_steps: int,
    current_url: str,
    dom_summary: str,
    history: list[str],
    latest_notes: str,
    modal_notice: str = "",
) -> str:
    """Construct the blind step observation prompt with scratchpad notes and full compact action log."""
    history_block = "\n".join(history) if history else "(none yet)"
    notes_block = latest_notes.strip() if latest_notes.strip() else "(none yet)"
    files_sections = "\n\n".join(
        f"=== TASK INPUT FILE ({filename}) ===\n{content.strip()}"
        for filename, content in input_files
    )
    if files_sections:
        files_sections += "\n\n"

    return (
        f"{modal_notice}"
        f"=== CURRENT STEP ===\n"
        f"Step {step} of {max_steps} | URL: {current_url}\n\n"
        f"=== PERSISTENT SCRATCHPAD (notes) ===\n{notes_block}\n\n"
        f"=== COMPACT ACTION LOG (all past steps) ===\n{history_block}\n\n"
        f"=== TASK INSTRUCTIONS (prompt.md) ===\n{prompt_text.strip()}\n\n"
        f"{files_sections}"
        f"=== CURRENT ARIA SNAPSHOT (dom_summary) ===\n{dom_summary.strip()}\n\n"
        "Return your next single JSON action object."
    )


def extract_visible_modal_notice(page: Page) -> str:
    """If #confirm-modal is visible, highlight its text and Confirm Update selector."""
    modal = page.locator("#confirm-modal")
    if modal.count() > 0 and modal.first.is_visible():
        modal_text = " ".join(modal.first.inner_text().split())
        return (
            "!!! ACTIVE CONFIRMATION MODAL VISIBLE (#confirm-modal) !!!\n"
            f"Modal text: {modal_text}\n"
            'Confirm button selector: #modal-confirm-btn (button "Confirm Update").\n\n'
        )
    return ""


def resolve_gold_steps(task_dir: Path) -> int:
    """Read gold_steps from metadata.json (total_steps) or gold_solution/trajectory.jsonl line count."""
    meta_path = task_dir / "metadata.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta, dict) and isinstance(meta.get("total_steps"), int) and meta["total_steps"] > 0:
                return int(meta["total_steps"])
        except (OSError, json.JSONDecodeError):
            pass
    traj_path = task_dir / "gold_solution" / "trajectory.jsonl"
    if traj_path.is_file():
        lines = [line for line in traj_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            return len(lines)
    return 0


def resolve_default_max_steps(gold_steps: int) -> int:
    """Compute fair default step budget: max(30, ceil(gold_steps * 1.8))."""
    if gold_steps <= 0:
        return MAX_STEPS_FLOOR
    return max(MAX_STEPS_FLOOR, math.ceil(gold_steps * MAX_STEPS_GOLD_MULTIPLIER))


def resolve_seed_id(task_dir: Path, seed_dir: Path | None) -> int | None:
    """Extract integer seed_id from seed_dir/seed_data.json, task_dir/seed_data.json, or metadata.json."""
    candidates: list[Path] = []
    if seed_dir is not None:
        candidates.append(seed_dir / "seed_data.json")
    candidates.append(task_dir / "seed_data.json")
    candidates.append(task_dir / "metadata.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("seed_id"), int):
            return int(data["seed_id"])
    return None


def get_docker_image_digest(image_name: str, cwd: Path) -> str | None:
    """Return RepoDigest if available, else local image ID for provenance tracking."""
    proc = run_cmd(
        ["docker", "image", "inspect", "-f", "{{json .RepoDigests}}|{{.Id}}", image_name],
        cwd=cwd,
        check=False,
    )
    if proc.returncode != 0:
        return None
    line = proc.stdout.strip()
    if "|" not in line:
        return line or None
    digests_raw, image_id = line.split("|", 1)
    try:
        digests = json.loads(digests_raw)
        if isinstance(digests, list) and digests and isinstance(digests[0], str):
            return digests[0]
    except json.JSONDecodeError:
        pass
    return image_id.strip() or None


def call_openrouter(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    user_message: str,
    temperature: float = DEFAULT_TEMPERATURE,
    top_p: float = DEFAULT_TOP_P,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    seed: int | None = None,
) -> tuple[str, str | None]:
    """Call OpenRouter chat completions with backoff on HTTP 429 and transient 502/503."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    base_payload: dict[str, object] = {
        "model": model,
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
    }
    if seed is not None:
        base_payload["seed"] = seed

    use_json_mode = True
    for attempt in range(MAX_HTTP_RETRIES + 1):
        payload = dict(base_payload)
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}

        try:
            resp = requests.post(
                OPENROUTER_URL,
                headers=headers,
                json=payload,
                timeout=60,
            )
        except requests.RequestException as exc:
            if attempt >= MAX_HTTP_RETRIES:
                raise RuntimeError(f"OpenRouter request failed after retries: {exc}") from exc
            delay = min(90.0, RETRY_BASE_SECONDS * (1.5 ** attempt))
            print(f"[openrouter] Network error ({exc}); retrying in {delay:.1f}s...", file=sys.stderr)
            time.sleep(delay)
            continue

        if resp.status_code == 400 and use_json_mode:
            lowered = resp.text.lower()
            if "response_format" in lowered or "json_object" in lowered or "json" in lowered:
                use_json_mode = False
                continue

        if resp.status_code in RETRYABLE_STATUS_CODES:
            if attempt >= MAX_HTTP_RETRIES:
                raise RuntimeError(
                    f"OpenRouter returned HTTP {resp.status_code} after {MAX_HTTP_RETRIES} retries: "
                    f"{resp.text[:500]}"
                )
            retry_after = resp.headers.get("Retry-After", "").strip()
            try:
                delay = max(1.0, float(retry_after))
            except ValueError:
                delay = min(90.0, RETRY_BASE_SECONDS * (1.5 ** attempt))
            print(
                f"[openrouter] HTTP {resp.status_code} rate/capacity limit; "
                f"backing off {delay:.1f}s (attempt {attempt + 1}/{MAX_HTTP_RETRIES})...",
                file=sys.stderr,
            )
            time.sleep(delay)
            continue

        if resp.status_code >= 400:
            raise RuntimeError(
                f"OpenRouter API error HTTP {resp.status_code}: {resp.text[:500]}"
            )

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"OpenRouter returned no choices: {json.dumps(data)[:500]}")
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, list):
            text_parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            content = "\n".join(text_parts)
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError(f"OpenRouter returned empty message content: {json.dumps(data)[:500]}")
        raw_model = data.get("model")
        resolved_model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
        return content, resolved_model

    raise RuntimeError("OpenRouter call failed unexpectedly.")


def extract_json_object(raw_text: str) -> dict[str, object]:
    """Parse a JSON object from raw model output, stripping optional code fences."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch == "{":
            try:
                parsed, _ = decoder.raw_decode(cleaned[idx:])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    raise ValueError(f"Model response did not contain a valid JSON object: {raw_text[:240]!r}")


def parse_and_validate_action(raw_text: str) -> tuple[str, str | None, dict[str, object]]:
    """Validate strict JSON action fields and return (thought, notes, normalized_action)."""
    obj = extract_json_object(raw_text)
    thought = str(obj.get("thought") or "").strip()
    raw_notes = obj.get("notes")
    notes = raw_notes.strip() if isinstance(raw_notes, str) and raw_notes.strip() else None
    action_name = obj.get("action")
    if not isinstance(action_name, str) or action_name.strip() not in ALLOWED_ACTIONS:
        raise ValueError(
            f"Invalid 'action' {action_name!r}; must be one of {sorted(ALLOWED_ACTIONS)}."
        )
    action_name = action_name.strip()

    selector = obj.get("selector")
    value = obj.get("value")
    csv_text = obj.get("csv_text")

    if action_name in {"click", "fill"}:
        if not isinstance(selector, str) or not selector.strip():
            raise ValueError(f"Action {action_name!r} requires a non-empty string 'selector'.")
        selector = selector.strip()
    else:
        selector = None

    if action_name == "fill":
        if value is None:
            raise ValueError("Action 'fill' requires a non-null 'value'.")
        value_str = str(value)
    else:
        value_str = None

    if action_name == "write_report":
        if not isinstance(csv_text, str) or not csv_text.strip():
            raise ValueError("Action 'write_report' requires non-empty string 'csv_text'.")
    else:
        csv_text = None

    normalized = {
        "action": action_name,
        "selector": selector,
        "value": value_str,
        "csv_text": csv_text,
    }
    return thought, notes, normalized


def write_report_to_container(
    csv_text: str,
    container_name: str,
    cwd: Path,
    report_filename: str = "discrepancy_report.csv",
) -> None:
    """Copy the model-generated report CSV into /app inside the running container."""
    content = csv_text if csv_text.endswith("\n") else csv_text + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".csv", delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        run_cmd(["docker", "cp", str(tmp_path), f"{container_name}:/app/{report_filename}"], cwd=cwd)
    finally:
        tmp_path.unlink(missing_ok=True)


def execute_action(
    page: Page,
    action: dict[str, object],
    *,
    container_name: str,
    cwd: Path,
    report_filename: str = "discrepancy_report.csv",
) -> None:
    """Execute one validated GUI or report action against Playwright / container."""
    kind = str(action["action"])
    if kind == "click":
        selector = str(action["selector"])
        locator = page.locator(selector)
        locator.wait_for(state="visible", timeout=5000)
        locator.click(timeout=5000)
        page.wait_for_load_state("load", timeout=5000)
        page.wait_for_timeout(150)
    elif kind == "fill":
        selector = str(action["selector"])
        value = str(action["value"])
        locator = page.locator(selector)
        locator.wait_for(state="visible", timeout=5000)
        locator.fill(value, timeout=5000)
    elif kind == "write_report":
        write_report_to_container(
            str(action["csv_text"]),
            container_name=container_name,
            cwd=cwd,
            report_filename=report_filename,
        )
    elif kind == "done":
        return


def parse_verifier_failures(output: str, returncode: int) -> list[str]:
    """Extract clean failure reasons from verify.py stdout/stderr."""
    if returncode == 0:
        return []
    reasons: list[str] = []
    for raw_line in output.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("- "):
            reasons.append(stripped[2:].strip())
        elif stripped.startswith("[FAIL]"):
            reasons.append(stripped)
    if not reasons:
        reasons = [line.strip() for line in output.splitlines() if line.strip()]
    return reasons or [f"verify.py exited with code {returncode}"]


def run_verifier_in_container(
    verify_path: Path,
    container_name: str,
    cwd: Path,
    *,
    expected_state_path: Path | None = None,
) -> tuple[bool, list[str], str]:
    """Inject verify.py (and optional expected_state.json) out-of-band, execute, and clean up."""
    run_cmd(["docker", "cp", str(verify_path), f"{container_name}:/app/verify.py"], cwd=cwd)
    exec_cmd = ["docker", "exec"]
    if expected_state_path is not None and expected_state_path.is_file():
        run_cmd(
            ["docker", "cp", str(expected_state_path), f"{container_name}:/tmp/expected_state.json"],
            cwd=cwd,
        )
        exec_cmd.extend(["-e", "VERIFY_EXPECTED_STATE_PATH=/tmp/expected_state.json"])
    exec_cmd.extend([container_name, "python3", "/app/verify.py"])
    try:
        proc = run_cmd(exec_cmd, cwd=cwd, check=False)
    finally:
        run_cmd(
            ["docker", "exec", container_name, "rm", "-f", "/app/verify.py", "/tmp/expected_state.json"],
            cwd=cwd,
            check=False,
        )
    output = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
    passed = proc.returncode == 0
    failures = parse_verifier_failures(output, proc.returncode)
    return passed, failures, output


def run_benchmark(
    *,
    task_dir: Path,
    model: str = DEFAULT_MODEL,
    delay: float = DEFAULT_DELAY,
    max_steps: int | None = None,
    run_id: str = "01",
    container_port: int = CONTAINER_PORT,
    image_name: str | None = None,
    no_build: bool = False,
    seed_dir: Path | None = None,
    temperature: float = DEFAULT_TEMPERATURE,
    top_p: float = DEFAULT_TOP_P,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    seed: int | None = None,
) -> dict[str, object]:
    """Run the blind OpenRouter GUI benchmark against task_dir and write per-trial report JSON."""
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY environment variable is missing or empty. "
            "Export OPENROUTER_API_KEY before running benchmark_runner.py."
        )

    prompt_path = task_dir / "prompt.md"
    verify_path = task_dir / "verify.py"
    if not prompt_path.is_file():
        raise FileNotFoundError(f"Missing prompt.md in {task_dir}")
    if not verify_path.is_file():
        raise FileNotFoundError(f"Missing verify.py in {task_dir}")

    resolved_seed_dir: Path | None = None
    expected_state_path: Path | None = None
    if seed_dir is not None:
        resolved_seed_dir = seed_dir.resolve()
        if not resolved_seed_dir.is_dir():
            raise FileNotFoundError(f"Seed directory not found: {seed_dir}")
        candidate_state = resolved_seed_dir / "expected_state.json"
        if candidate_state.is_file():
            expected_state_path = candidate_state

    prompt_bytes = prompt_path.read_bytes()
    prompt_text = prompt_bytes.decode("utf-8")
    prompt_sha256 = hashlib.sha256(prompt_bytes).hexdigest()
    gold_steps = resolve_gold_steps(task_dir)
    effective_max_steps = (
        int(max_steps) if max_steps is not None else resolve_default_max_steps(gold_steps)
    )
    budget_valid = (gold_steps <= 0) or (effective_max_steps >= gold_steps)
    invalid_reason = None if budget_valid else "max_steps_below_gold_steps"
    seed_id = resolve_seed_id(task_dir, resolved_seed_dir)
    decoding_config: dict[str, object] = {
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
        "seed": seed,
    }

    report_filename = resolve_report_filename(prompt_text)
    input_files = collect_task_input_files(task_dir, prompt_text, seed_dir=resolved_seed_dir)
    input_filenames = [name for name, _ in input_files]
    system_prompt = build_system_prompt(report_filename)

    safe_model = sanitize_name(model)
    safe_run_id = sanitize_name(run_id)
    safe_task = sanitize_name(task_dir.name).lower()
    artifact_stem = (
        f"{safe_model}_{sanitize_name(resolved_seed_dir.name)}"
        if resolved_seed_dir is not None
        else safe_model
    )
    resolved_image_name = image_name or f"bench-{safe_task}"
    container_name = f"bench-{safe_task}-{os.getpid()}"

    trace_dir = task_dir / "failure_traces"
    trace_rel = f"failure_traces/{artifact_stem}_run_{safe_run_id}.jsonl"
    trace_path = task_dir / trace_rel
    frames_rel_dir = f"failure_traces/{artifact_stem}_run_{safe_run_id}_frames"
    frames_dir = task_dir / frames_rel_dir

    reports_dir = task_dir / "eval_reports"
    report_path = reports_dir / f"{artifact_stem}__{safe_run_id}.json"

    trace_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    for stale_png in frames_dir.glob("*.png"):
        stale_png.unlink()
    if trace_path.exists():
        trace_path.unlink()

    if no_build:
        audit_image_anti_leak(task_dir, resolved_image_name)
    else:
        build_and_audit_image(task_dir, resolved_image_name)

    docker_image_digest = get_docker_image_digest(resolved_image_name, task_dir)

    steps_taken = 0
    passed = False
    verifier_failures: list[str] = []
    resolved_models: list[str] = []
    infra_error: str | None = None

    try:
        base_url = start_fresh_container(
            task_dir=task_dir,
            image_name=resolved_image_name,
            container_name=container_name,
            container_port=container_port,
            seed_dir=resolved_seed_dir,
            input_filenames=input_filenames,
        )
        history: list[str] = []
        latest_notes = ""

        with sync_playwright() as playwright, trace_path.open("w", encoding="utf-8") as trace_file:
            header_record = {
                "record_type": "provenance",
                "task": task_dir.name,
                "run_id": safe_run_id,
                "requested_model": model,
                "decoding_config": decoding_config,
                "max_steps": effective_max_steps,
                "gold_steps": gold_steps,
                "budget_valid": budget_valid,
                "invalid_reason": invalid_reason,
                "prompt_sha256": prompt_sha256,
                "docker_image_digest": docker_image_digest,
                "seed_id": seed_id,
            }
            trace_file.write(json.dumps(header_record) + "\n")
            trace_file.flush()

            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport=VIEWPORT)
            page = context.new_page()
            page.set_default_timeout(5000)

            try:
                page.goto(base_url, wait_until="load")
                page.locator("body").wait_for(state="visible")

                for step in range(1, effective_max_steps + 1):
                    steps_taken = step
                    frame_rel = f"{frames_rel_dir}/step_{step:03d}.png"
                    frame_abs = task_dir / frame_rel
                    page.screenshot(path=str(frame_abs), full_page=False)
                    dom_summary = page.locator("body").aria_snapshot()
                    modal_notice = extract_visible_modal_notice(page)
                    current_url = page.url

                    user_message = build_step_message(
                        prompt_text=prompt_text,
                        input_files=input_files,
                        step=step,
                        max_steps=effective_max_steps,
                        current_url=current_url,
                        dom_summary=dom_summary,
                        history=history,
                        latest_notes=latest_notes,
                        modal_notice=modal_notice,
                    )

                    thought = ""
                    step_notes: str | None = None
                    resolved_model: str | None = None
                    chosen_action: dict[str, object] | None = None
                    selector_error: str | None = None
                    raw_response = ""

                    try:
                        raw_response, resolved_model = call_openrouter(
                            api_key=api_key,
                            model=model,
                            system_prompt=system_prompt,
                            user_message=user_message,
                            temperature=temperature,
                            top_p=top_p,
                            max_tokens=max_tokens,
                            seed=seed,
                        )
                        if resolved_model and resolved_model not in resolved_models:
                            resolved_models.append(resolved_model)
                        thought, step_notes, chosen_action = parse_and_validate_action(raw_response)
                        if step_notes is not None:
                            latest_notes = step_notes
                        execute_action(
                            page,
                            chosen_action,
                            container_name=container_name,
                            cwd=task_dir,
                            report_filename=report_filename,
                        )
                    except (PlaywrightError, ValueError) as exc:
                        selector_error = str(exc)
                    except Exception as exc:
                        infra_error = str(exc)

                    trace_entry = {
                        "step": step,
                        "timestamp_ms": int(time.time() * 1000),
                        "url": current_url,
                        "requested_model": model,
                        "resolved_model": resolved_model,
                        "screenshot_path": frame_rel,
                        "thought": thought,
                        "notes": step_notes if step_notes is not None else latest_notes,
                        "action": chosen_action,
                        "selector_error": selector_error,
                        "infra_error": infra_error,
                    }
                    trace_file.write(json.dumps(trace_entry) + "\n")
                    trace_file.flush()

                    if infra_error:
                        print(f"[step {step:02d}/{effective_max_steps}] INFRA ERROR: {infra_error}", file=sys.stderr)
                        break

                    if selector_error:
                        action_desc = json.dumps(chosen_action) if chosen_action else raw_response[:160]
                        compact_error = selector_error.splitlines()[0][:220]
                        history.append(f"Step {step}: {action_desc} -> ERROR: {compact_error}")
                        print(f"[step {step:02d}/{effective_max_steps}] ERROR: {selector_error}")
                    else:
                        assert chosen_action is not None
                        kind = chosen_action["action"]
                        if kind == "click":
                            summary = f"click({chosen_action['selector']!r})"
                        elif kind == "fill":
                            summary = f"fill({chosen_action['selector']!r}, {chosen_action['value']!r})"
                        elif kind == "write_report":
                            summary = f"write_report(<{report_filename}>)"
                        else:
                            summary = "done()"
                        history.append(f"Step {step}: {summary} -> OK")
                        print(f"[step {step:02d}/{effective_max_steps}] {summary}")

                        if kind == "done":
                            break

                    if step < effective_max_steps and delay > 0:
                        time.sleep(delay)
            finally:
                context.close()
                browser.close()

        passed, verifier_failures, verify_output = run_verifier_in_container(
            verify_path,
            container_name=container_name,
            cwd=task_dir,
            expected_state_path=expected_state_path,
        )
        print("\n" + verify_output)
        if infra_error:
            passed = False
    finally:
        remove_container_if_exists(container_name, task_dir)

    policy_drift_detected = len(resolved_models) > 1
    report: dict[str, object] = {
        "task": task_dir.name,
        "run_id": safe_run_id,
        "model": model,
        "requested_model": model,
        "resolved_models": resolved_models,
        "policy_drift_detected": policy_drift_detected,
        "decoding_config": decoding_config,
        "max_steps": effective_max_steps,
        "gold_steps": gold_steps,
        "budget_valid": budget_valid,
        "invalid_reason": invalid_reason,
        "prompt_sha256": prompt_sha256,
        "docker_image_digest": docker_image_digest,
        "seed_id": seed_id,
        "passed": passed,
        "steps_taken": steps_taken,
        "verifier_failures": verifier_failures,
        "infra_error": infra_error,
        "trace_path": trace_rel,
        "report_path": str(report_path.relative_to(task_dir)),
    }
    if resolved_seed_dir is not None:
        report["seed_dir"] = str(resolved_seed_dir)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Run a generalized blind OpenRouter GUI benchmark against an ERP RL task."
    )
    parser.add_argument(
        "--task-dir",
        required=True,
        help="Path to the task directory (e.g., tasks/task_002_erp_hard).",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenRouter model ID (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY,
        help=f"Delay in seconds between steps (default: {DEFAULT_DELAY}).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="Maximum agent steps (default: max(30, ceil(gold_steps * 1.8))).",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=DEFAULT_TEMPERATURE,
        help=f"Sampling temperature (default: {DEFAULT_TEMPERATURE}).",
    )
    parser.add_argument(
        "--top-p",
        type=float,
        default=DEFAULT_TOP_P,
        help=f"Nucleus sampling top_p (default: {DEFAULT_TOP_P}).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=f"Max completion tokens per step (default: {DEFAULT_MAX_TOKENS}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional sampling seed forwarded to OpenRouter and recorded in provenance.",
    )
    parser.add_argument(
        "--run-id",
        default="01",
        help="Run identifier suffix for trace filename (default: 01).",
    )
    parser.add_argument(
        "--image-name",
        default=None,
        help="Optional Docker image name override (defaults to bench-<task>).",
    )
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="Reuse an existing Docker image without running docker build (still runs anti-leak audit).",
    )
    parser.add_argument(
        "--seed-dir",
        default=None,
        help=(
            "Optional directory containing runtime seed overrides (seed_data.json, raw CSV inputs, "
            "and optional expected_state.json injected only during post-run verification)."
        ),
    )
    return parser.parse_args()


def main() -> int:
    """Execute the generalized benchmark runner and exit 0 on pass or 1 on fail/error."""
    args = parse_args()
    seed_dir = Path(args.seed_dir) if args.seed_dir else None
    try:
        task_dir = resolve_task_dir(args.task_dir)
        report = run_benchmark(
            task_dir=task_dir,
            model=args.model,
            delay=args.delay,
            max_steps=args.max_steps,
            run_id=args.run_id,
            image_name=args.image_name,
            no_build=args.no_build,
            seed_dir=seed_dir,
            temperature=args.temperature,
            top_p=args.top_p,
            max_tokens=args.max_tokens,
            seed=args.seed,
        )
    except Exception as exc:
        print(f"Benchmark error: {exc}", file=sys.stderr)
        return 1

    out_file = task_dir / str(report["report_path"])
    print(
        f"\nSaved {out_file}: task={report['task']} model={report['model']} "
        f"passed={report['passed']} steps_taken={report['steps_taken']}/{report['max_steps']} "
        f"budget_valid={report['budget_valid']} policy_drift={report['policy_drift_detected']}"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
