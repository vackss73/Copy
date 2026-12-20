"""Playwright Vision + DOM gold trajectory recorder and solver for task_003_erp_frontier_hard."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import time

from playwright.sync_api import Locator, Page, sync_playwright

BASE_DIR = Path(__file__).resolve().parent
RECEIPT_PATH = BASE_DIR / "dock_receipt.csv"
GOLD_DIR = BASE_DIR / "gold_solution"
FRAMES_DIR = GOLD_DIR / "frames"
TRAJECTORY_PATH = GOLD_DIR / "trajectory.jsonl"
GOLD_SUMMARY_PATH = GOLD_DIR / "reconciliation_summary.csv"
DEFAULT_URL = "http://localhost:5000"
DEFAULT_VIEWPORT = {"width": 1280, "height": 720}
VIEWPORT = dict(DEFAULT_VIEWPORT)


def load_dock_receipt(receipt_path: Path = RECEIPT_PATH) -> list[dict[str, str]]:
    """Load incoming dock delivery rows from dock_receipt.csv."""
    with receipt_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        expected = [
            "po_id",
            "sku",
            "vendor",
            "lot_id",
            "delivered_qty",
            "damaged_qty",
            "invoice_unit_price",
        ]
        if reader.fieldnames != expected:
            raise ValueError(f"Unexpected columns in {receipt_path}: {reader.fieldnames}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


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
    """Capture pre-action 1280x720 screenshot, center pixel coordinates, and ARIA snapshot."""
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


def parse_ops_notices(page: Page) -> dict[str, object]:
    """Parse active operational rules, timestamps, and overrides from /notices."""
    cards = page.locator(".notice-card")
    parsed_memos: list[dict[str, object]] = []
    for idx in range(cards.count()):
        card = cards.nth(idx)
        notice_id = card.get_attribute("data-notice-id") or ""
        text = card.inner_text()
        dt_match = re.search(r"Posted:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s*UTC", text)
        posted_dt = (
            datetime.strptime(dt_match.group(1), "%Y-%m-%d %H:%M")
            if dt_match
            else datetime.min
        )
        parsed_memos.append(
            {
                "id": notice_id,
                "posted": posted_dt,
                "text": text,
                "lower": text.lower(),
            }
        )

    # Resolve timestamped memos in chronological order so newer superseding memos win.
    parsed_memos.sort(key=lambda m: m["posted"])  # type: ignore[arg-type]

    frozen_skus: set[str] = set()
    vendor_case_sizes: dict[str, int] = {}
    sku_overrides: dict[str, str] = {}
    price_variance_threshold: float | None = None
    recall_quarantine_all = False

    for memo in parsed_memos:
        text = str(memo["text"])
        lowered = str(memo["lower"])

        if "audit freeze" in lowered and "do not edit" in lowered:
            for sku in re.findall(r"\b(SKU-\d+)\b", text):
                frozen_skus.add(sku)

        case_match = re.search(
            r"vendor\s+([A-Za-z0-9 &.-]+?)\s+ships.*?cases of\s+(\d+)\s+individual units",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if case_match:
            vendor_case_sizes[case_match.group(1).strip()] = int(case_match.group(2))

        if "lot_id is marked recalled" in lowered and "100% of delivered units" in lowered:
            recall_quarantine_all = True

        var_match = re.search(r"strictly more than\s+(\d+(?:\.\d+)?)%", lowered)
        if var_match:
            price_variance_threshold = float(var_match.group(1))

        if "sku-014" in lowered:
            if "supersedes" in lowered or "do not restock" in lowered:
                sku_overrides["SKU-014"] = "QUARANTINE_ALL"
            elif "restock all intact units" in lowered:
                sku_overrides["SKU-014"] = "RESTOCK_INTACT"

    if (
        not frozen_skus
        or not vendor_case_sizes
        or not recall_quarantine_all
        or price_variance_threshold is None
        or sku_overrides.get("SKU-014") != "QUARANTINE_ALL"
    ):
        raise RuntimeError(
            "Failed to parse expected policy rules from /notices: "
            f"frozen={frozen_skus}, cases={vendor_case_sizes}, "
            f"recall={recall_quarantine_all}, var={price_variance_threshold}, overrides={sku_overrides}"
        )

    return {
        "frozen_skus": frozen_skus,
        "vendor_case_sizes": vendor_case_sizes,
        "sku_overrides": sku_overrides,
        "price_variance_threshold": price_variance_threshold,
        "recall_quarantine_all": recall_quarantine_all,
    }


def read_batches_table(page: Page) -> dict[str, str]:
    """Read lot_id -> status from the Batch & Lot Ledger table."""
    lot_status: dict[str, str] = {}
    rows = page.locator("tbody tr[data-lot-id]")
    for idx in range(rows.count()):
        row = rows.nth(idx)
        lot_id = row.get_attribute("data-lot-id")
        if not lot_id:
            continue
        status_text = row.locator("td").nth(3).inner_text().strip()
        lot_status[lot_id] = status_text
    return lot_status


def read_purchase_orders_table(page: Page) -> dict[str, dict[str, object]]:
    """Read po_id -> {sku, vendor, ordered_qty, po_unit_price, status} from /pos."""
    orders: dict[str, dict[str, object]] = {}
    rows = page.locator("tbody tr[data-po-id]")
    for idx in range(rows.count()):
        row = rows.nth(idx)
        po_id = row.get_attribute("data-po-id")
        if not po_id:
            continue
        cells = row.locator("td")
        orders[po_id] = {
            "sku": cells.nth(1).inner_text().strip(),
            "vendor": cells.nth(2).inner_text().strip(),
            "ordered_qty": int(cells.nth(3).inner_text().strip()),
            "po_unit_price": float(cells.nth(4).inner_text().strip()),
            "status": cells.nth(5).inner_text().strip(),
        }
    return orders


def compute_receipt_decisions(
    receipts: list[dict[str, str]],
    policies: dict[str, object],
    lot_status: dict[str, str],
    po_table: dict[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    """Compute exact Inventory and PO updates for all non-frozen receipt rows."""
    frozen_skus: set[str] = policies["frozen_skus"]  # type: ignore[assignment]
    vendor_case_sizes: dict[str, int] = policies["vendor_case_sizes"]  # type: ignore[assignment]
    sku_overrides: dict[str, str] = policies["sku_overrides"]  # type: ignore[assignment]
    var_threshold: float = policies["price_variance_threshold"]  # type: ignore[assignment]

    decisions: dict[str, dict[str, object]] = {}
    for row in receipts:
        po_id = row["po_id"]
        sku = row["sku"]
        vendor = row["vendor"]
        lot_id = row["lot_id"]

        if sku in frozen_skus:
            continue

        raw_delivered = int(row["delivered_qty"])
        raw_damaged = int(row["damaged_qty"])
        invoice_price = float(row["invoice_unit_price"])

        case_mult = vendor_case_sizes.get(vendor, 1)
        delivered_units = raw_delivered * case_mult
        damaged_units = raw_damaged * case_mult

        is_recalled_lot = lot_status.get(lot_id) == "Recalled"
        is_quarantine_override = sku_overrides.get(sku) == "QUARANTINE_ALL"

        if is_recalled_lot or is_quarantine_override:
            added_avail = 0
            added_quar = delivered_units
            reason_code = "LOT_RECALL"
        elif case_mult > 1:
            added_avail = delivered_units - damaged_units
            added_quar = damaged_units
            reason_code = "CASE_CONVERSION"
        elif damaged_units > 0:
            added_avail = delivered_units - damaged_units
            added_quar = damaged_units
            reason_code = "DAMAGE_SPLIT"
        else:
            added_avail = delivered_units
            added_quar = 0
            reason_code = "RECEIPT_OK"

        po_info = po_table[po_id]
        ordered_qty = int(po_info["ordered_qty"])
        po_price = float(po_info["po_unit_price"])
        variance_pct = round(((invoice_price - po_price) / po_price) * 100.0, 2)
        dispute_flag = variance_pct > var_threshold

        if dispute_flag:
            final_po_status = "Disputed"
        elif delivered_units >= ordered_qty:
            final_po_status = "Closed"
        else:
            final_po_status = "Partial"

        decisions[sku] = {
            "po_id": po_id,
            "sku": sku,
            "added_available": added_avail,
            "added_quarantine": added_quar,
            "final_po_status": final_po_status,
            "price_variance_pct": variance_pct,
            "dispute_flag": dispute_flag,
            "reason_code": reason_code,
        }
    return decisions


def write_summary_csv(
    decisions: dict[str, dict[str, object]],
    summary_path: Path = GOLD_SUMMARY_PATH,
) -> None:
    """Write reconciliation_summary.csv sorted by po_id with 2-decimal floats."""
    rows = sorted(decisions.values(), key=lambda item: str(item["po_id"]))
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "po_id",
                "sku",
                "added_available",
                "added_quarantine",
                "final_po_status",
                "price_variance_pct",
                "dispute_flag",
                "reason_code",
            ]
        )
        for item in rows:
            writer.writerow(
                [
                    item["po_id"],
                    item["sku"],
                    item["added_available"],
                    item["added_quarantine"],
                    item["final_po_status"],
                    f"{float(item['price_variance_pct']):.2f}",
                    "true" if item["dispute_flag"] else "false",
                    item["reason_code"],
                ]
            )


def solve_and_record(
    base_url: str = DEFAULT_URL,
    viewport: dict[str, int] | None = None,
) -> tuple[dict[str, dict[str, object]], int]:
    """Navigate all 4 ERP tabs, reconcile Inventory and POs, and record gold trajectory."""
    global VIEWPORT
    VIEWPORT = dict(viewport or DEFAULT_VIEWPORT)
    receipts = load_dock_receipt()
    prepare_output_dirs()
    trajectory_entries: list[dict[str, object]] = []
    step = 1

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport=VIEWPORT)
        page = context.new_page()

        try:
            page.goto(base_url, wait_until="load")
            page.locator("tbody tr[data-sku]").first.wait_for(state="visible")

            # Step 1: Open Ops Notices tab first to parse all policy rules & overrides.
            notices_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector='a[href="/notices"]',
                value=None,
                rationale="Open Ops Notices tab to read active operational memos and exception rules.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                notices_loc.click()
            page.locator(".notice-card").first.wait_for(state="visible")
            policies = parse_ops_notices(page)
            step += 1

            # Step 2: Open Batch & Lot Ledger tab to identify Recalled lots.
            batches_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector='a[href="/batches"]',
                value=None,
                rationale="Open Batch & Lot Ledger tab to check lot_id statuses against recall policy.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                batches_loc.click()
            page.locator("tbody tr[data-lot-id]").first.wait_for(state="visible")
            lot_status = read_batches_table(page)
            step += 1

            # Step 3: Open Purchase Orders tab to read PO quantities/prices and update PO statuses.
            pos_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector='a[href="/pos"]',
                value=None,
                rationale="Open Purchase Orders tab to inspect PO prices/quantities and update statuses.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                pos_loc.click()
            page.locator("tbody tr[data-po-id]").first.wait_for(state="visible")
            po_table = read_purchase_orders_table(page)
            step += 1

            decisions = compute_receipt_decisions(receipts, policies, lot_status, po_table)

            for item in sorted(decisions.values(), key=lambda x: str(x["po_id"])):
                po_id = str(item["po_id"])
                target_status = str(item["final_po_status"])
                btn_selector = f"#po-{po_id}-{target_status}"
                btn_loc = record_step(
                    step=step,
                    page=page,
                    action_type="click",
                    selector=btn_selector,
                    value=None,
                    rationale=(
                        f"Set {po_id} ({item['sku']}) status to {target_status} "
                        f"(variance={float(item['price_variance_pct']):.2f}%)."
                    ),
                    trajectory_entries=trajectory_entries,
                )
                with page.expect_navigation(wait_until="load"):
                    btn_loc.click()
                page.locator("tbody tr[data-po-id]").first.wait_for(state="visible")
                step += 1

            # Return to Inventory tab to apply quantity updates with modal reason codes.
            inv_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector='a[href="/"]',
                value=None,
                rationale="Return to Inventory tab to apply stock additions and audit reason codes.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                inv_loc.click()
            page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
            step += 1

            remaining_skus = set(decisions)
            page_num = 1
            while remaining_skus:
                rows = page.locator("tbody tr[data-sku]")
                visible_skus = [
                    rows.nth(idx).get_attribute("data-sku")
                    for idx in range(rows.count())
                ]
                for sku in visible_skus:
                    if not sku or sku not in remaining_skus:
                        continue

                    item = decisions[sku]
                    added_avail = int(item["added_available"])
                    added_quar = int(item["added_quarantine"])
                    reason_code = str(item["reason_code"])

                    old_avail = int(page.locator(f"#avail-{sku}").input_value().strip())
                    old_quar = int(page.locator(f"#quar-{sku}").input_value().strip())
                    new_avail = old_avail + added_avail
                    new_quar = old_quar + added_quar

                    if new_avail != old_avail:
                        avail_sel = f"#avail-{sku}"
                        avail_loc = record_step(
                            step=step,
                            page=page,
                            action_type="fill",
                            selector=avail_sel,
                            value=str(new_avail),
                            rationale=(
                                f"Add {added_avail} available units to {sku} on Page {page_num} "
                                f"({old_avail} -> {new_avail})."
                            ),
                            trajectory_entries=trajectory_entries,
                        )
                        avail_loc.fill(str(new_avail))
                        step += 1

                    if new_quar != old_quar:
                        quar_sel = f"#quar-{sku}"
                        quar_loc = record_step(
                            step=step,
                            page=page,
                            action_type="fill",
                            selector=quar_sel,
                            value=str(new_quar),
                            rationale=(
                                f"Add {added_quar} quarantine units to {sku} on Page {page_num} "
                                f"({old_quar} -> {new_quar})."
                            ),
                            trajectory_entries=trajectory_entries,
                        )
                        quar_loc.fill(str(new_quar))
                        step += 1

                    save_sel = f"#save-{sku}"
                    save_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector=save_sel,
                        value=None,
                        rationale=f"Click Save on {sku} row to open confirmation modal.",
                        trajectory_entries=trajectory_entries,
                    )
                    save_loc.click()
                    page.locator("#confirm-modal").wait_for(state="visible")
                    step += 1

                    reason_sel = f"#reason-{reason_code}"
                    reason_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector=reason_sel,
                        value=None,
                        rationale=f"Select audit reason button {reason_code} for {sku}.",
                        trajectory_entries=trajectory_entries,
                    )
                    reason_loc.click()
                    step += 1

                    confirm_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector="#modal-confirm-btn",
                        value=None,
                        rationale=f"Confirm modal update for {sku} ({reason_code}).",
                        trajectory_entries=trajectory_entries,
                    )
                    with page.expect_navigation(wait_until="load"):
                        confirm_loc.click()
                    page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
                    step += 1

                    remaining_skus.remove(sku)

                if not remaining_skus:
                    break

                next_link = page.locator("a#next-page")
                if next_link.count() == 0:
                    raise RuntimeError(
                        f"Reached end of pagination with remaining SKUs unupdated: {sorted(remaining_skus)}"
                    )
                next_loc = record_step(
                    step=step,
                    page=page,
                    action_type="click",
                    selector="a#next-page",
                    value=None,
                    rationale=f"Navigate from Page {page_num} to Page {page_num + 1}.",
                    trajectory_entries=trajectory_entries,
                )
                with page.expect_navigation(wait_until="load"):
                    next_loc.click()
                page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
                page_num += 1
                step += 1
        finally:
            context.close()
            browser.close()

    with TRAJECTORY_PATH.open("w", encoding="utf-8") as handle:
        for entry in trajectory_entries:
            handle.write(json.dumps(entry) + "\n")

    write_summary_csv(decisions)
    return decisions, len(trajectory_entries)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Record Playwright gold trajectory for task_003_erp_frontier_hard."
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("ERP_URL", DEFAULT_URL),
        help="Base URL of the running ERP Portal.",
    )
    parser.add_argument(
        "--viewport-width",
        type=int,
        default=DEFAULT_VIEWPORT["width"],
        help="Playwright viewport width (default: 1280).",
    )
    parser.add_argument(
        "--viewport-height",
        type=int,
        default=DEFAULT_VIEWPORT["height"],
        help="Playwright viewport height (default: 720).",
    )
    return parser.parse_args()


def main() -> int:
    """Run gold trajectory recording and print summary."""
    args = parse_args()
    decisions, total_steps = solve_and_record(
        base_url=args.url,
        viewport={"width": args.viewport_width, "height": args.viewport_height},
    )
    print(
        f"Recorded gold trajectory ({total_steps} UI steps, {len(decisions)} receipts processed) "
        f"to {TRAJECTORY_PATH} and wrote {GOLD_SUMMARY_PATH.relative_to(BASE_DIR)}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
