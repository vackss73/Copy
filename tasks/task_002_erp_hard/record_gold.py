"""Playwright Vision + DOM gold trajectory recorder and solver for task_002_erp_hard."""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import re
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
EXPECTED_CHANGED_SKUS = {"SKU-03", "SKU-08", "SKU-14", "SKU-22", "SKU-28"}


def load_physical_audit(audit_path: Path = AUDIT_PATH) -> dict[str, tuple[str, int]]:
    """Load product names and physical counts from physical_audit.csv."""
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
    """Capture pre-action screenshot, pixel coordinates, and ARIA summary."""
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


def parse_ops_notices(page: Page) -> tuple[set[str], dict[str, int]]:
    """Read active memos from the /notices page and extract SKU holds and offsets."""
    hold_skus: set[str] = set()
    offset_by_sku: dict[str, int] = {}

    cards = page.locator(".notice-card")
    count = cards.count()
    for idx in range(count):
        text = cards.nth(idx).inner_text()
        sku_match = re.search(r"\b(SKU-\d+)\b", text)
        if not sku_match:
            continue
        sku = sku_match.group(1)
        lowered = text.lower()
        if "in transit" in lowered and "do not adjust" in lowered:
            hold_skus.add(sku)
            continue
        add_match = re.search(r"add\s+(\d+)\s+to\s+its\s+physical_audit\.csv", lowered)
        if add_match:
            offset_by_sku[sku] = int(add_match.group(1))

    if not hold_skus or not offset_by_sku:
        raise RuntimeError(
            f"Failed to parse expected Ops Notices (holds={hold_skus}, offsets={offset_by_sku})."
        )
    return hold_skus, offset_by_sku


def read_visible_page_quantities(page: Page) -> list[tuple[str, int]]:
    """Read (sku, quantity) pairs currently displayed on the active inventory page."""
    rows = page.locator("tbody tr[data-sku]")
    count = rows.count()
    visible: list[tuple[str, int]] = []
    for idx in range(count):
        row = rows.nth(idx)
        sku = row.get_attribute("data-sku")
        if not sku:
            continue
        qty = int(row.locator(f"#qty-{sku}").input_value().strip())
        visible.append((sku, qty))
    return visible


def write_discrepancy_report(
    discrepancies: list[tuple[str, int, int]],
    report_path: Path = REPORT_PATH,
) -> None:
    """Write discrepancy_report.csv sorted by SKU for only changed SKUs."""
    with report_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sku", "old_qty", "new_qty", "difference"])
        for sku, old_qty, new_qty in sorted(discrepancies, key=lambda item: item[0]):
            writer.writerow([sku, old_qty, new_qty, new_qty - old_qty])


def solve_and_record(
    base_url: str = DEFAULT_URL,
    viewport: dict[str, int] | None = None,
) -> tuple[list[tuple[str, int, int]], int]:
    """Navigate /notices and all 3 pages, reconcile discrepancies, and save trajectory."""
    global VIEWPORT
    VIEWPORT = dict(viewport or DEFAULT_VIEWPORT)
    audit = load_physical_audit()
    prepare_output_dirs()
    trajectory_entries: list[dict[str, object]] = []
    discrepancies: list[tuple[str, int, int]] = []
    observed_skus: set[str] = set()
    step = 1

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport=VIEWPORT)
        page = context.new_page()

        try:
            page.goto(base_url, wait_until="load")
            page.locator("tbody tr[data-sku]").first.wait_for(state="visible")

            # Step 1: Open Ops Notices tab to check active exceptions before making any edits.
            notices_selector = 'a[href="/notices"]'
            notices_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector=notices_selector,
                value=None,
                rationale="Open Ops Notices tab to review active warehouse exceptions before editing stock.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                notices_loc.click()
            page.locator(".notice-card").first.wait_for(state="visible")
            hold_skus, offset_by_sku = parse_ops_notices(page)
            step += 1

            # Step 2: Return to Inventory tab (Page 1).
            inv_selector = 'a[href="/"]'
            inv_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector=inv_selector,
                value=None,
                rationale="Return to the Inventory dashboard tab after reading Ops Notices.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                inv_loc.click()
            page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
            step += 1

            # Traverse all paginated pages using the Next button.
            page_num = 1
            while True:
                visible_items = read_visible_page_quantities(page)
                for sku, old_qty in visible_items:
                    observed_skus.add(sku)
                    if sku not in audit:
                        raise RuntimeError(f"Unexpected SKU in dashboard: {sku}")
                    if sku in hold_skus:
                        continue

                    _, floor_qty = audit[sku]
                    target_qty = floor_qty + offset_by_sku.get(sku, 0)
                    if old_qty == target_qty:
                        continue

                    input_selector = f"#qty-{sku}"
                    input_loc = record_step(
                        step=step,
                        page=page,
                        action_type="fill",
                        selector=input_selector,
                        value=str(target_qty),
                        rationale=(
                            f"Update {sku} on Page {page_num} from {old_qty} to {target_qty} "
                            "based on physical_audit.csv and Ops Notices."
                        ),
                        trajectory_entries=trajectory_entries,
                    )
                    input_loc.fill(str(target_qty))
                    step += 1

                    save_selector = f'button.btn-save[data-sku="{sku}"]'
                    save_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector=save_selector,
                        value=None,
                        rationale=f"Click Save on {sku} row to open the confirmation modal.",
                        trajectory_entries=trajectory_entries,
                    )
                    save_loc.click()
                    page.locator("#modal-confirm-btn").wait_for(state="visible")
                    step += 1

                    confirm_selector = "#modal-confirm-btn"
                    confirm_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector=confirm_selector,
                        value=None,
                        rationale=f"Click Confirm Update in modal to persist {sku}={target_qty}.",
                        trajectory_entries=trajectory_entries,
                    )
                    with page.expect_navigation(wait_until="load"):
                        confirm_loc.click()
                    page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
                    step += 1

                    discrepancies.append((sku, old_qty, target_qty))

                next_link = page.locator("a#next-page")
                if next_link.count() == 0:
                    break

                next_loc = record_step(
                    step=step,
                    page=page,
                    action_type="click",
                    selector="a#next-page",
                    value=None,
                    rationale=f"Navigate from Page {page_num} to Page {page_num + 1} to inspect remaining SKUs.",
                    trajectory_entries=trajectory_entries,
                )
                with page.expect_navigation(wait_until="load"):
                    next_loc.click()
                page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
                page_num += 1
                step += 1

            if observed_skus != set(audit):
                raise RuntimeError(
                    f"Did not visit all audit SKUs; missing {sorted(set(audit) - observed_skus)}."
                )

            edited_skus = {sku for sku, _, _ in discrepancies}
            if edited_skus != EXPECTED_CHANGED_SKUS:
                raise RuntimeError(
                    f"Expected edits for {sorted(EXPECTED_CHANGED_SKUS)}, "
                    f"but edited {sorted(edited_skus)}."
                )
        finally:
            context.close()
            browser.close()

    with TRAJECTORY_PATH.open("w", encoding="utf-8") as handle:
        for entry in trajectory_entries:
            handle.write(json.dumps(entry) + "\n")

    write_discrepancy_report(discrepancies)
    return discrepancies, len(trajectory_entries)


def parse_args() -> argparse.Namespace:
    """Parse command-line options."""
    parser = argparse.ArgumentParser(
        description="Record Vision + DOM Playwright trajectory for task_002_erp_hard."
    )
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
    discrepancies, total_steps = solve_and_record(
        base_url=args.url,
        viewport={"width": args.viewport_width, "height": args.viewport_height},
    )
    print(
        f"Recorded gold trajectory ({total_steps} UI steps, {len(discrepancies)} SKUs updated) "
        f"to {TRAJECTORY_PATH} and wrote {REPORT_PATH.name}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
