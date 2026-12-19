"""Playwright gold trajectory recorder and solver for task_001_inventory."""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import sys
import time

from playwright.sync_api import Locator, Page, sync_playwright

BASE_DIR = Path(__file__).resolve().parent
AUDIT_PATH = BASE_DIR / "physical_audit.csv"
REPORT_PATH = BASE_DIR / "discrepancy_report.csv"
GOLD_DIR = BASE_DIR / "gold_solution"
FRAMES_DIR = GOLD_DIR / "frames"
TRAJECTORY_PATH = GOLD_DIR / "trajectory.jsonl"
DEFAULT_URL = "http://localhost:5000"
DEFAULT_VIEWPORT = {"width": 1280, "height": 720}
VIEWPORT = dict(DEFAULT_VIEWPORT)
EXPECTED_DISCREPANCY_SKUS = {"SKU-A", "SKU-X", "SKU-Y"}


def load_physical_audit(audit_path: Path = AUDIT_PATH) -> dict[str, tuple[str, int]]:
    """Load expected product names and physical quantities from physical_audit.csv."""
    audit: dict[str, tuple[str, int]] = {}
    with audit_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != ["sku", "name", "physical_qty"]:
            raise ValueError(f"Unexpected columns in {audit_path}: {reader.fieldnames}")
        for row in reader:
            sku = (row["sku"] or "").strip()
            name = (row["name"] or "").strip()
            qty = int((row["physical_qty"] or "").strip())
            audit[sku] = (name, qty)
    return audit


def prepare_output_dirs() -> None:
    """Create gold_solution/frames and remove stale PNG screenshots from prior runs."""
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)
    for stale_png in FRAMES_DIR.glob("*.png"):
        stale_png.unlink()


def read_dashboard_quantities(page: Page) -> dict[str, int]:
    """Read current stock quantity input values for every SKU row in the web UI."""
    quantities: dict[str, int] = {}
    rows = page.locator("tbody tr[data-sku]")
    count = rows.count()
    for idx in range(count):
        row = rows.nth(idx)
        sku = row.get_attribute("data-sku")
        if not sku:
            continue
        raw_val = row.locator(f"#qty-{sku}").input_value().strip()
        quantities[sku] = int(raw_val)
    return quantities


def compute_center_coordinates(locator: Locator, selector: str) -> dict[str, int]:
    """Scroll an element into view and return its viewport-relative pixel center."""
    locator.wait_for(state="visible")
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if box is None:
        raise RuntimeError(f"Element {selector!r} has no bounding box.")
    cx = int(round(box["x"] + box["width"] / 2.0))
    cy = int(round(box["y"] + box["height"] / 2.0))
    if not (0 <= cx < VIEWPORT["width"] and 0 <= cy < VIEWPORT["height"]):
        raise RuntimeError(
            f"Element {selector!r} center ({cx}, {cy}) is outside viewport {VIEWPORT}."
        )
    return {"x": cx, "y": cy}


def record_step(
    *,
    step: int,
    page: Page,
    action_type: str,
    selector: str,
    value: str | None,
    rationale: str,
    trajectory_entries: list[dict[str, object]],
) -> Locator:
    """Capture a pre-action 1280x720 screenshot, center coordinates, and DOM summary."""
    locator = page.locator(selector).first
    coordinates = compute_center_coordinates(locator, selector)

    frame_rel_path = f"gold_solution/frames/step_{step:03d}.png"
    frame_abs_path = BASE_DIR / frame_rel_path
    page.screenshot(path=str(frame_abs_path), full_page=False)
    dom_summary = page.locator("body").aria_snapshot()

    trajectory_entries.append(
        {
            "step": step,
            "timestamp_ms": int(time.time() * 1000),
            "screenshot_path": frame_rel_path,
            "action": {
                "type": action_type,
                "selector": selector,
                "coordinates": coordinates,
                "value": value,
            },
            "dom_summary": dom_summary,
            "rationale": rationale,
        }
    )
    return locator


def write_discrepancy_report(
    discrepancies: list[tuple[str, int, int]],
    report_path: Path = REPORT_PATH,
) -> None:
    """Write discrepancy_report.csv for only the changed SKUs."""
    with report_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sku", "old_qty", "new_qty", "difference"])
        for sku, old_qty, new_qty in discrepancies:
            writer.writerow([sku, old_qty, new_qty, new_qty - old_qty])


def solve_and_record(
    base_url: str = DEFAULT_URL,
    viewport: dict[str, int] | None = None,
) -> list[tuple[str, int, int]]:
    """Connect to the ERP dashboard via Playwright, solve reconciliation, and record trajectory."""
    global VIEWPORT
    VIEWPORT = dict(viewport or DEFAULT_VIEWPORT)
    audit = load_physical_audit()
    prepare_output_dirs()
    trajectory_entries: list[dict[str, object]] = []
    discrepancies: list[tuple[str, int, int]] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport=VIEWPORT)
        page = context.new_page()

        try:
            page.goto(base_url, wait_until="load")
            page.locator("tbody tr[data-sku]").first.wait_for(state="visible")

            ui_quantities = read_dashboard_quantities(page)
            if set(ui_quantities) != set(audit):
                raise RuntimeError(
                    f"SKU mismatch between UI ({sorted(ui_quantities)}) and audit ({sorted(audit)})."
                )

            for sku in sorted(audit):
                _, physical_qty = audit[sku]
                old_qty = ui_quantities[sku]
                if old_qty != physical_qty:
                    discrepancies.append((sku, old_qty, physical_qty))

            mismatched_skus = {sku for sku, _, _ in discrepancies}
            if mismatched_skus != EXPECTED_DISCREPANCY_SKUS:
                raise RuntimeError(
                    f"Expected discrepancies for {sorted(EXPECTED_DISCREPANCY_SKUS)}, "
                    f"but detected {sorted(mismatched_skus)}."
                )

            step = 1
            for sku, old_qty, new_qty in discrepancies:
                input_selector = f"#qty-{sku}"
                input_loc = record_step(
                    step=step,
                    page=page,
                    action_type="fill",
                    selector=input_selector,
                    value=str(new_qty),
                    rationale=(
                        f"Set {sku} stock quantity from {old_qty} to {new_qty} "
                        "to match physical_audit.csv."
                    ),
                    trajectory_entries=trajectory_entries,
                )
                input_loc.fill(str(new_qty))
                step += 1

                save_btn_selector = f'button[name="save_sku"][value="{sku}"]'
                save_loc = record_step(
                    step=step,
                    page=page,
                    action_type="click",
                    selector=save_btn_selector,
                    value=None,
                    rationale=f"Click Save button on {sku} row to persist updated stock quantity ({new_qty}).",
                    trajectory_entries=trajectory_entries,
                )
                with page.expect_navigation(wait_until="load"):
                    save_loc.click()
                page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
                step += 1

            final_quantities = read_dashboard_quantities(page)
            expected_final = {sku: qty for sku, (_, qty) in audit.items()}
            if final_quantities != expected_final:
                raise RuntimeError(
                    f"Post-save UI quantities mismatch: expected {expected_final}, got {final_quantities}."
                )
        finally:
            context.close()
            browser.close()

    with TRAJECTORY_PATH.open("w", encoding="utf-8") as handle:
        for entry in trajectory_entries:
            handle.write(json.dumps(entry) + "\n")

    write_discrepancy_report(discrepancies)
    return discrepancies


def parse_args() -> argparse.Namespace:
    """Parse command-line options."""
    parser = argparse.ArgumentParser(description="Record gold Playwright trajectory for task_001_inventory.")
    parser.add_argument(
        "--url",
        default=os.environ.get("ERP_URL", DEFAULT_URL),
        help="Base URL of the running ERP Inventory Dashboard.",
    )
    parser.add_argument(
        "--viewport-width",
        type=int,
        default=DEFAULT_VIEWPORT["width"],
        help="Playwright browser viewport width (default: 1280).",
    )
    parser.add_argument(
        "--viewport-height",
        type=int,
        default=DEFAULT_VIEWPORT["height"],
        help="Playwright browser viewport height (default: 720).",
    )
    return parser.parse_args()


def main() -> int:
    """Run gold trajectory recording and print summary."""
    args = parse_args()
    discrepancies = solve_and_record(
        base_url=args.url,
        viewport={"width": args.viewport_width, "height": args.viewport_height},
    )
    print(
        f"Recorded gold trajectory ({len(discrepancies) * 2} UI steps) to {TRAJECTORY_PATH} "
        f"and wrote {REPORT_PATH.name}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
