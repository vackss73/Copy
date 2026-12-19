"""Blind GUI Model Benchmark runner for task_002_erp_hard using OpenRouter."""

from __future__ import annotations

import argparse
import json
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

BASE_DIR = Path(__file__).resolve().parent
AUDIT_PATH = BASE_DIR / "physical_audit.csv"
PROMPT_PATH = BASE_DIR / "prompt.md"
VERIFY_PATH = BASE_DIR / "verify.py"
TRACE_DIR = BASE_DIR / "failure_traces"
REPORT_JSON_PATH = BASE_DIR / "eval_report.json"

IMAGE_NAME = "task-002"
CONTAINER_NAME = "erp-hard-eval-agent"
DEFAULT_URL = "http://localhost:5000"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/free"
VIEWPORT = {"width": 1280, "height": 720}
MAX_STEPS_DEFAULT = 30
STEP_DELAY_SECONDS = 4
EXPECTED_IMAGE_FILES = {"app.py", "seed.py", "physical_audit.csv", "inventory.db"}

ALLOWED_ACTIONS = {"click", "fill", "write_report", "done"}
RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
MAX_HTTP_RETRIES = 5
RETRY_BASE_SECONDS = 15.0


def sanitize_model_name(model: str) -> str:
    """Convert a model identifier (e.g. openrouter/free) into a safe filename stem."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", model.strip()).strip("_")
    return cleaned or "model"


def run_cmd(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command in BASE_DIR and capture stdout/stderr."""
    return subprocess.run(
        cmd,
        cwd=BASE_DIR,
        text=True,
        capture_output=True,
        check=check,
    )


def ensure_image_isolated() -> None:
    """Ensure task-002 image exists and excludes verify.py and prompt.md."""
    inspect_proc = run_cmd(["docker", "image", "inspect", IMAGE_NAME], check=False)
    if inspect_proc.returncode != 0:
        run_cmd(["docker", "build", "-t", IMAGE_NAME, "."])

    ls_proc = run_cmd(
        ["docker", "run", "--rm", "--entrypoint", "ls", IMAGE_NAME, "-A", "/app"]
    )
    actual_files = {line.strip() for line in ls_proc.stdout.splitlines() if line.strip()}
    if "verify.py" in actual_files or "prompt.md" in actual_files:
        raise RuntimeError(
            f"Image {IMAGE_NAME} is not isolated; forbidden files found in /app: {sorted(actual_files)}"
        )
    if actual_files != EXPECTED_IMAGE_FILES:
        raise RuntimeError(
            f"Image {IMAGE_NAME} /app mismatch: expected {sorted(EXPECTED_IMAGE_FILES)}, "
            f"found {sorted(actual_files)}."
        )


def remove_container_if_exists() -> None:
    """Force-remove the benchmark container if it exists."""
    run_cmd(["docker", "rm", "-f", CONTAINER_NAME], check=False)


def wait_for_server(base_url: str, timeout_seconds: float = 20.0) -> None:
    """Wait until the containerized Flask server responds HTTP 200 on /health."""
    health_url = f"{base_url.rstrip('/')}/health"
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
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {health_url}: {last_error}")


def start_fresh_container(base_url: str) -> None:
    """Start a clean task-002 container on port 5000 and wait for readiness."""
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
    wait_for_server(base_url)


def build_system_prompt() -> str:
    """Build strict blind action schema prompt with zero task-specific hints."""
    return (
        "You are an autonomous GUI agent operating a web browser via Playwright.\n"
        "You must solve the user's task using ONLY the task prompt, the physical audit CSV, "
        "the current page ARIA accessibility snapshot, and your prior action history.\n\n"
        "Respond with a SINGLE valid JSON object (no markdown fences or extra text) matching this exact schema:\n"
        "{\n"
        '  "thought": "<concise reasoning for your next step>",\n'
        '  "notes": "<persistent scratchpad: record rules learned, SKUs already updated, and remaining work>",\n'
        '  "action": "click" | "fill" | "write_report" | "done",\n'
        '  "selector": "<Playwright selector string for click or fill, otherwise null>",\n'
        '  "value": "<string value for fill, otherwise null>",\n'
        '  "csv_text": "<complete CSV file text for write_report, otherwise null>"\n'
        "}\n\n"
        "Allowed actions:\n"
        '- click: click the single element matched by "selector".\n'
        '- fill: fill the single input matched by "selector" with "value".\n'
        '- write_report: write discrepancy_report.csv using the exact CSV content in "csv_text".\n'
        "- done: finish once all portal updates are saved and discrepancy_report.csv is written.\n"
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
    audit_text: str,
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
    return (
        f"{modal_notice}"
        f"=== CURRENT STEP ===\n"
        f"Step {step} of {max_steps} | URL: {current_url}\n\n"
        f"=== PERSISTENT SCRATCHPAD (notes) ===\n{notes_block}\n\n"
        f"=== COMPACT ACTION LOG (all past steps) ===\n{history_block}\n\n"
        f"=== TASK INSTRUCTIONS (prompt.md) ===\n{prompt_text.strip()}\n\n"
        f"=== GROUND TRUTH AUDIT (physical_audit.csv) ===\n{audit_text.strip()}\n\n"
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


def call_openrouter(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    user_message: str,
) -> tuple[str, str | None]:
    """Call OpenRouter chat completions; return (content, resolved_model)."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    base_payload: dict[str, object] = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
    }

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


def write_report_to_container(csv_text: str) -> None:
    """Copy the model-generated discrepancy_report.csv into /app inside the running container."""
    content = csv_text if csv_text.endswith("\n") else csv_text + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".csv", delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        run_cmd(["docker", "cp", str(tmp_path), f"{CONTAINER_NAME}:/app/discrepancy_report.csv"])
    finally:
        tmp_path.unlink(missing_ok=True)


def execute_action(page: Page, action: dict[str, object]) -> None:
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
        write_report_to_container(str(action["csv_text"]))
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


def run_verifier_in_container() -> tuple[bool, list[str], str]:
    """Inject verify.py into /app via docker cp, execute it, and return status + failures."""
    run_cmd(["docker", "cp", str(VERIFY_PATH), f"{CONTAINER_NAME}:/app/verify.py"])
    proc = run_cmd(
        ["docker", "exec", CONTAINER_NAME, "python3", "/app/verify.py"],
        check=False,
    )
    output = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
    passed = proc.returncode == 0
    failures = parse_verifier_failures(output, proc.returncode)
    return passed, failures, output


def run_benchmark(
    *,
    model: str,
    max_steps: int,
    run_id: str,
    base_url: str,
) -> dict[str, object]:
    """Run the full blind evaluation loop and return the summary report dictionary."""
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY environment variable is missing or empty. "
            "Export OPENROUTER_API_KEY before running eval_agent.py."
        )

    prompt_text = PROMPT_PATH.read_text(encoding="utf-8")
    audit_text = AUDIT_PATH.read_text(encoding="utf-8")
    system_prompt = build_system_prompt()

    safe_model = sanitize_model_name(model)
    trace_rel = f"failure_traces/{safe_model}_run_{run_id}.jsonl"
    trace_path = BASE_DIR / trace_rel
    frames_rel_dir = f"failure_traces/{safe_model}_run_{run_id}_frames"
    frames_dir = BASE_DIR / frames_rel_dir

    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    for stale_png in frames_dir.glob("*.png"):
        stale_png.unlink()
    if trace_path.exists():
        trace_path.unlink()

    ensure_image_isolated()
    steps_taken = 0
    passed = False
    verifier_failures: list[str] = []
    resolved_models: list[str] = []
    infra_error: str | None = None

    try:
        start_fresh_container(base_url)
        history: list[str] = []
        latest_notes = ""

        with sync_playwright() as playwright, trace_path.open("w", encoding="utf-8") as trace_file:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(viewport=VIEWPORT)
            page = context.new_page()
            page.set_default_timeout(5000)

            try:
                page.goto(base_url, wait_until="load")
                page.locator("body").wait_for(state="visible")

                for step in range(1, max_steps + 1):
                    steps_taken = step
                    frame_rel = f"{frames_rel_dir}/step_{step:03d}.png"
                    frame_abs = BASE_DIR / frame_rel
                    page.screenshot(path=str(frame_abs), full_page=False)
                    dom_summary = page.locator("body").aria_snapshot()
                    modal_notice = extract_visible_modal_notice(page)
                    current_url = page.url

                    user_message = build_step_message(
                        prompt_text=prompt_text,
                        audit_text=audit_text,
                        step=step,
                        max_steps=max_steps,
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
                        )
                        if resolved_model and resolved_model not in resolved_models:
                            resolved_models.append(resolved_model)
                        thought, step_notes, chosen_action = parse_and_validate_action(raw_response)
                        if step_notes is not None:
                            latest_notes = step_notes
                        execute_action(page, chosen_action)
                    except (PlaywrightError, ValueError) as exc:
                        selector_error = str(exc)
                    except Exception as exc:
                        infra_error = str(exc)

                    trace_entry = {
                        "step": step,
                        "timestamp_ms": int(time.time() * 1000),
                        "url": current_url,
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
                        print(f"[step {step:02d}/{max_steps}] INFRA ERROR: {infra_error}", file=sys.stderr)
                        break

                    if selector_error:
                        action_desc = json.dumps(chosen_action) if chosen_action else raw_response[:160]
                        compact_error = selector_error.splitlines()[0][:220]
                        history.append(f"Step {step}: {action_desc} -> ERROR: {compact_error}")
                        print(f"[step {step:02d}/{max_steps}] ERROR: {selector_error}")
                    else:
                        assert chosen_action is not None
                        kind = chosen_action["action"]
                        if kind == "click":
                            summary = f"click({chosen_action['selector']!r})"
                        elif kind == "fill":
                            summary = f"fill({chosen_action['selector']!r}, {chosen_action['value']!r})"
                        elif kind == "write_report":
                            summary = "write_report(<discrepancy_report.csv>)"
                        else:
                            summary = "done()"
                        history.append(f"Step {step}: {summary} -> OK")
                        print(f"[step {step:02d}/{max_steps}] {summary}")

                        if kind == "done":
                            break

                    if step < max_steps:
                        time.sleep(STEP_DELAY_SECONDS)
            finally:
                context.close()
                browser.close()

        passed, verifier_failures, verify_output = run_verifier_in_container()
        print("\n" + verify_output)
        if infra_error:
            passed = False
    finally:
        remove_container_if_exists()

    report = {
        "model": model,
        "resolved_models": resolved_models,
        "passed": passed,
        "steps_taken": steps_taken,
        "verifier_failures": verifier_failures,
        "infra_error": infra_error,
        "trace_path": trace_rel,
    }
    REPORT_JSON_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Run a blind OpenRouter GUI benchmark against task_002_erp_hard."
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenRouter model ID (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=MAX_STEPS_DEFAULT,
        help=f"Maximum agent steps before stopping (default: {MAX_STEPS_DEFAULT}).",
    )
    parser.add_argument(
        "--run-id",
        default="01",
        help="Run identifier suffix for trace filename (default: 01).",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help=f"Target URL for containerized app (default: {DEFAULT_URL}).",
    )
    return parser.parse_args()


def main() -> int:
    """Run benchmark and exit 0 on pass or 1 on fail/error."""
    args = parse_args()
    try:
        report = run_benchmark(
            model=args.model,
            max_steps=args.max_steps,
            run_id=args.run_id,
            base_url=args.url,
        )
    except Exception as exc:
        print(f"Benchmark error: {exc}", file=sys.stderr)
        return 1

    print(
        f"\nSaved {REPORT_JSON_PATH.name}: model={report['model']} "
        f"passed={report['passed']} steps_taken={report['steps_taken']}"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
