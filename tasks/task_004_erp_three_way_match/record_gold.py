"""Blind Playwright Vision + DOM gold trajectory recorder and solver for task_004_erp_three_way_match."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import sys
import time

from playwright.sync_api import Locator, Page, sync_playwright

BASE_DIR = Path(__file__).resolve().parent
INVOICE_CSV_PATH = BASE_DIR / "vendor_invoices.csv"
GOLD_DIR = BASE_DIR / "gold_solution"
FRAMES_DIR = GOLD_DIR / "frames"
TRAJECTORY_PATH = GOLD_DIR / "trajectory.jsonl"
GOLD_SUMMARY_PATH = GOLD_DIR / "reconciliation_summary.csv"
DEFAULT_URL = "http://localhost:5000"
DEFAULT_VIEWPORT = {"width": 1280, "height": 720}
VIEWPORT = dict(DEFAULT_VIEWPORT)

EXPECTED_INVOICE_HEADERS = [
    "invoice_id",
    "po_id",
    "grn_id",
    "sku",
    "vendor",
    "billed_qty",
    "invoice_unit_price",
    "currency",
]
SUMMARY_HEADERS = [
    "invoice_id",
    "po_id",
    "sku",
    "added_available",
    "added_quarantine",
    "final_po_status",
    "final_invoice_status",
    "net_payable_amount",
    "price_variance_pct",
    "dispute_flag",
    "reason_code",
]


def round_money(value: Decimal) -> Decimal:
    """Round a Decimal to 2 decimal places using half-up rounding."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def load_vendor_invoices(csv_path: Path = INVOICE_CSV_PATH) -> list[dict[str, str]]:
    """Load incoming vendor invoice rows from vendor_invoices.csv."""
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != EXPECTED_INVOICE_HEADERS:
            raise ValueError(f"Unexpected columns in {csv_path}: {reader.fieldnames}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def prepare_output_dirs() -> None:
    """Create gold_solution/frames and remove stale PNG screenshots from prior runs."""
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)
    for stale_png in FRAMES_DIR.glob("*.png"):
        stale_png.unlink()


def compute_center_coordinates(locator: Locator, selector: str) -> dict[str, int]:
    """Scroll element into view and return viewport-relative integer center coordinates."""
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
    """Capture pre-action 1280x720 screenshot, center coordinates, and ARIA snapshot."""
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
    """Parse all policy parameters and temporal overrides purely from rendered /notices cards."""
    cards = page.locator(".notice-card")
    parsed_memos: list[dict[str, object]] = []
    for idx in range(cards.count()):
        card = cards.nth(idx)
        text = card.inner_text()
        dt_match = re.search(r"Posted:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s*UTC", text)
        posted_dt = (
            datetime.strptime(dt_match.group(1), "%Y-%m-%d %H:%M")
            if dt_match
            else datetime.min
        )
        body_text = card.locator(".notice-body").inner_text().strip()
        parsed_memos.append(
            {
                "posted": posted_dt,
                "body": body_text,
                "lower": body_text.lower(),
            }
        )

    parsed_memos.sort(key=lambda m: m["posted"])  # type: ignore[arg-type]

    fx_rates: dict[str, Decimal] = {"USD": Decimal("1.00")}
    vendor_case_sizes: dict[str, int] = {}
    sku_overrides: dict[str, str] = {}
    frozen_skus: set[str] = set()
    frozen_pos: set[str] = set()
    var_threshold: Decimal | None = None
    escalation_threshold: Decimal | None = None

    for memo in parsed_memos:
        body = str(memo["body"])
        lowered = str(memo["lower"])

        if "baseline rates:" in lowered:
            for ccy, rate_str in re.findall(r"1\s+([A-Z]{3})\s*=\s*(\d+\.\d{2})\s+USD", body):
                fx_rates[ccy] = Decimal(rate_str)

        if "supersedes the" in lowered and "rate in" in lowered:
            m_fx = re.search(r"1\s+([A-Z]{3})\s*=\s*(\d+\.\d{2})\s+USD", body)
            if m_fx:
                fx_rates[m_fx.group(1)] = Decimal(m_fx.group(2))

        m_case_init = re.search(
            r"Vendor\s+(.+?)\s+logs Goods Receipts.*?cases of\s+(\d+)\s+individual units",
            body,
            flags=re.DOTALL,
        )
        if m_case_init:
            vendor_case_sizes[m_case_init.group(1).strip()] = int(m_case_init.group(2))

        m_case_upd = re.search(
            r"Vendor\s+(.+?)\s+revised its carton specification:.*?cases of\s+(\d+)\s+individual units",
            body,
            flags=re.DOTALL,
        )
        if m_case_upd:
            vendor_case_sizes[m_case_upd.group(1).strip()] = int(m_case_upd.group(2))

        if "price dispute threshold:" in lowered:
            mv = re.search(r"strictly greater than\s+(\d+(?:\.\d+)?)%", lowered)
            me = re.search(r"net_payable_amount\s*>=\s*(\d+(?:\.\d+)?)\s*usd", lowered)
            if mv:
                var_threshold = Decimal(mv.group(1))
            if me:
                escalation_threshold = Decimal(me.group(1))

        if "supersedes only the price variance dispute threshold" in lowered:
            mv = re.search(r"strictly greater than\s+(\d+(?:\.\d+)?)%", lowered)
            if mv:
                var_threshold = Decimal(mv.group(1))

        if "active financial audit freeze" in lowered:
            for sku in re.findall(r"\b(SKU-\d+)\b", body):
                frozen_skus.add(sku)
            for po in re.findall(r"\b(PO-\d{4}-\d{2})\b", body):
                frozen_pos.add(po)

        sku_matches = sorted(set(re.findall(r"\b(SKU-\d+)\b", body)))
        if len(sku_matches) == 1 and "audit freeze" not in lowered and "cycle count" not in lowered:
            target_sku = sku_matches[0]
            if "route 100% of" in lowered or "do not restock" in lowered:
                sku_overrides[target_sku] = "QUARANTINE_ALL"
            elif "resume standard receiving" in lowered or "standard receiving:" in lowered:
                sku_overrides[target_sku] = "RESTOCK_INTACT"

    if var_threshold is None or escalation_threshold is None or not frozen_skus or not vendor_case_sizes:
        raise RuntimeError(
            "Failed to parse expected policy rules from /notices: "
            f"var={var_threshold}, esc={escalation_threshold}, frozen={frozen_skus}, "
            f"cases={vendor_case_sizes}, fx={fx_rates}, sku_ovr={sku_overrides}"
        )

    return {
        "fx_rates": fx_rates,
        "vendor_case_sizes": vendor_case_sizes,
        "sku_overrides": sku_overrides,
        "frozen_skus": frozen_skus,
        "frozen_pos": frozen_pos,
        "var_threshold": var_threshold,
        "escalation_threshold": escalation_threshold,
    }


def read_grns_table(page: Page) -> dict[str, dict[str, object]]:
    """Read grn_id -> metadata from /grns."""
    grns: dict[str, dict[str, object]] = {}
    rows = page.locator("tbody tr[data-grn-id]")
    for idx in range(rows.count()):
        row = rows.nth(idx)
        grn_id = row.get_attribute("data-grn-id")
        if not grn_id:
            continue
        cells = row.locator("td")
        grns[grn_id] = {
            "po_id": cells.nth(1).inner_text().strip(),
            "sku": cells.nth(2).inner_text().strip(),
            "vendor": cells.nth(3).inner_text().strip(),
            "lot_id": cells.nth(4).inner_text().strip(),
            "received_qty": int(cells.nth(5).inner_text().strip()),
            "damaged_qty": int(cells.nth(6).inner_text().strip()),
            "lot_status": cells.nth(7).inner_text().strip(),
            "receipt_type": cells.nth(8).inner_text().strip(),
        }
    return grns


def read_pos_table(page: Page) -> dict[str, dict[str, object]]:
    """Read po_id -> metadata from /pos."""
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
            "po_unit_price": Decimal(cells.nth(4).inner_text().strip()),
            "currency": cells.nth(5).inner_text().strip(),
            "status": cells.nth(6).inner_text().strip(),
        }
    return orders


def read_invoices_table(page: Page) -> dict[str, dict[str, object]]:
    """Read invoice_id -> {record_type, approval_status} from /invoices."""
    invs: dict[str, dict[str, object]] = {}
    rows = page.locator("tbody tr[data-invoice-id]")
    for idx in range(rows.count()):
        row = rows.nth(idx)
        inv_id = row.get_attribute("data-invoice-id")
        if not inv_id:
            continue
        cells = row.locator("td")
        invs[inv_id] = {
            "record_type": cells.nth(5).inner_text().strip(),
            "approval_status": cells.nth(6).locator(".badge").inner_text().strip(),
        }
    return invs


def compute_decisions(
    csv_invoices: list[dict[str, str]],
    policies: dict[str, object],
    grn_table: dict[str, dict[str, object]],
    po_table: dict[str, dict[str, object]],
    inv_table: dict[str, dict[str, object]],
) -> tuple[list[dict[str, object]], dict[str, dict[str, object]]]:
    """Compute exact 3-way match decisions from live UI state + vendor_invoices.csv."""
    fx_rates: dict[str, Decimal] = policies["fx_rates"]  # type: ignore[assignment]
    vendor_case_sizes: dict[str, int] = policies["vendor_case_sizes"]  # type: ignore[assignment]
    sku_overrides: dict[str, str] = policies["sku_overrides"]  # type: ignore[assignment]
    frozen_skus: set[str] = policies["frozen_skus"]  # type: ignore[assignment]
    frozen_pos: set[str] = policies["frozen_pos"]  # type: ignore[assignment]
    var_threshold: Decimal = policies["var_threshold"]  # type: ignore[assignment]
    escalation_threshold: Decimal = policies["escalation_threshold"]  # type: ignore[assignment]

    summary_decisions: list[dict[str, object]] = []
    sku_decisions: dict[str, dict[str, object]] = {}

    for row in sorted(csv_invoices, key=lambda r: r["invoice_id"]):
        inv_id = row["invoice_id"]
        po_id = row["po_id"]
        grn_id = row["grn_id"]
        sku = row["sku"]
        vendor = row["vendor"]
        billed_qty = int(row["billed_qty"])
        inv_price_raw = Decimal(row["invoice_unit_price"])
        inv_curr = row["currency"]

        if sku in frozen_skus or po_id in frozen_pos:
            continue
        if inv_table[inv_id]["record_type"] == "DuplicateDecoy":
            continue

        po_info = po_table[po_id]
        grn_info = grn_table[grn_id]
        po_price_raw: Decimal = po_info["po_unit_price"]  # type: ignore[assignment]
        po_curr = str(po_info["currency"])
        ordered_qty = int(po_info["ordered_qty"])

        po_usd = round_money(po_price_raw * fx_rates[po_curr])
        inv_usd = round_money(inv_price_raw * fx_rates[inv_curr])
        price_variance_pct = round_money(((inv_usd - po_usd) / po_usd) * Decimal("100"))

        if grn_info["receipt_type"] == "Rollback":
            summary_decisions.append(
                {
                    "invoice_id": inv_id,
                    "po_id": po_id,
                    "sku": sku,
                    "added_available": 0,
                    "added_quarantine": 0,
                    "final_po_status": "OnHold",
                    "final_invoice_status": "Rejected",
                    "net_payable_amount": Decimal("0.00"),
                    "price_variance_pct": price_variance_pct,
                    "dispute_flag": False,
                    "reason_code": "ROLLBACK_REVERSAL",
                    "skip_inventory": True,
                }
            )
            continue

        case_mult = vendor_case_sizes.get(vendor, 1)
        received_units = int(grn_info["received_qty"]) * case_mult
        damaged_units = int(grn_info["damaged_qty"]) * case_mult
        intact_units = received_units - damaged_units

        is_recalled = grn_info["lot_status"] == "Recalled"
        is_quar_override = sku_overrides.get(sku) == "QUARANTINE_ALL"
        is_quarantined = is_recalled or is_quar_override

        if is_quarantined:
            added_avail = 0
            added_quar = received_units
            reason_code = "LOT_RECALL"
        else:
            added_avail = intact_units
            added_quar = damaged_units
            if case_mult > 1:
                reason_code = "CASE_CONVERSION"
            elif damaged_units > 0:
                reason_code = "DAMAGE_SPLIT"
            elif received_units < ordered_qty:
                reason_code = "SHORT_SHIP_HOLD"
            else:
                reason_code = "RECEIPT_OK"

        is_overbilled = billed_qty > received_units
        is_price_dispute = price_variance_pct > var_threshold
        dispute_flag = is_price_dispute or is_overbilled

        if dispute_flag:
            final_po_status = "Disputed"
        elif received_units >= ordered_qty:
            final_po_status = "Closed"
        else:
            final_po_status = "Partial"

        if is_quarantined:
            net_payable = Decimal("0.00")
        else:
            billable_units = min(billed_qty, intact_units)
            net_payable = round_money(Decimal(billable_units) * inv_usd)

        if dispute_flag or net_payable >= escalation_threshold:
            final_invoice_status = "Escalated"
        elif is_quarantined:
            final_invoice_status = "Quarantined"
        else:
            final_invoice_status = "Approved"

        decision = {
            "invoice_id": inv_id,
            "po_id": po_id,
            "sku": sku,
            "added_available": added_avail,
            "added_quarantine": added_quar,
            "final_po_status": final_po_status,
            "final_invoice_status": final_invoice_status,
            "net_payable_amount": net_payable,
            "price_variance_pct": price_variance_pct,
            "dispute_flag": dispute_flag,
            "reason_code": reason_code,
            "skip_inventory": False,
        }
        summary_decisions.append(decision)
        sku_decisions[sku] = decision

    return summary_decisions, sku_decisions


def write_summary_csv(
    decisions: list[dict[str, object]], summary_path: Path = GOLD_SUMMARY_PATH
) -> None:
    """Write reconciliation_summary.csv sorted ascending by invoice_id."""
    rows = sorted(decisions, key=lambda d: str(d["invoice_id"]))
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(SUMMARY_HEADERS)
        for item in rows:
            writer.writerow(
                [
                    item["invoice_id"],
                    item["po_id"],
                    item["sku"],
                    item["added_available"],
                    item["added_quarantine"],
                    item["final_po_status"],
                    item["final_invoice_status"],
                    f"{Decimal(str(item['net_payable_amount'])):.2f}",
                    f"{Decimal(str(item['price_variance_pct'])):.2f}",
                    "true" if item["dispute_flag"] else "false",
                    item["reason_code"],
                ]
            )


def solve_and_record(
    base_url: str = DEFAULT_URL,
    viewport: dict[str, int] | None = None,
) -> tuple[list[dict[str, object]], int]:
    """Navigate all 5 ERP tabs, reconcile POs/Invoices/Inventory, and record gold trajectory."""
    global VIEWPORT
    VIEWPORT = dict(viewport or DEFAULT_VIEWPORT)
    csv_invoices = load_vendor_invoices()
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

            # 1. Ops Notices
            notices_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector="#nav-notices",
                value=None,
                rationale="Open Ops Notices tab to read timestamped memos and resolve override chains.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                notices_loc.click()
            page.locator(".notice-card").first.wait_for(state="visible")
            policies = parse_ops_notices(page)
            step += 1

            # 2. Goods Receipts
            grns_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector="#nav-grns",
                value=None,
                rationale="Open Goods Receipts tab to inspect received/damaged qty, lot_status, and receipt_type.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                grns_loc.click()
            page.locator("tbody tr[data-grn-id]").first.wait_for(state="visible")
            grn_table = read_grns_table(page)
            step += 1

            # 3. Vendor Invoices (inspect record_type before computing decisions!)
            invs_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector="#nav-invoices",
                value=None,
                rationale="Open Vendor Invoices tab to inspect record_type (Active vs DuplicateDecoy) and approval statuses.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                invs_loc.click()
            page.locator("tbody tr[data-invoice-id]").first.wait_for(state="visible")
            inv_table = read_invoices_table(page)
            step += 1

            # 4. Purchase Orders (inspect PO terms, compute decisions, update PO statuses!)
            pos_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector="#nav-pos",
                value=None,
                rationale="Open Purchase Orders tab to inspect ordered_qty, po_unit_price, and currency.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                pos_loc.click()
            page.locator("tbody tr[data-po-id]").first.wait_for(state="visible")
            po_table = read_pos_table(page)
            step += 1

            summary_decisions, sku_decisions = compute_decisions(
                csv_invoices, policies, grn_table, po_table, inv_table
            )

            # Update PO statuses on /pos.
            for item in sorted(summary_decisions, key=lambda x: str(x["po_id"])):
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
                        f"(variance={Decimal(str(item['price_variance_pct'])):.2f}%, reason={item['reason_code']})."
                    ),
                    trajectory_entries=trajectory_entries,
                )
                with page.expect_navigation(wait_until="load"):
                    btn_loc.click()
                page.locator("tbody tr[data-po-id]").first.wait_for(state="visible")
                step += 1

            # Return to /invoices and update approval statuses.
            invs_loc2 = record_step(
                step=step,
                page=page,
                action_type="click",
                selector="#nav-invoices",
                value=None,
                rationale="Open Vendor Invoices tab to apply approval status updates.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                invs_loc2.click()
            page.locator("tbody tr[data-invoice-id]").first.wait_for(state="visible")
            step += 1

            for item in sorted(summary_decisions, key=lambda x: str(x["invoice_id"])):
                inv_id = str(item["invoice_id"])
                target_status = str(item["final_invoice_status"])
                btn_selector = f"#inv-{inv_id}-{target_status}"
                btn_loc = record_step(
                    step=step,
                    page=page,
                    action_type="click",
                    selector=btn_selector,
                    value=None,
                    rationale=(
                        f"Set {inv_id} ({item['po_id']}) approval status to {target_status} "
                        f"(payable=${Decimal(str(item['net_payable_amount'])):.2f})."
                    ),
                    trajectory_entries=trajectory_entries,
                )
                with page.expect_navigation(wait_until="load"):
                    btn_loc.click()
                page.locator("tbody tr[data-invoice-id]").first.wait_for(state="visible")
                step += 1

            # Return to Inventory tab to apply quantity updates via #confirm-modal.
            inv_tab_loc = record_step(
                step=step,
                page=page,
                action_type="click",
                selector="#nav-inventory",
                value=None,
                rationale="Return to Inventory tab to apply stock additions and audit reason codes.",
                trajectory_entries=trajectory_entries,
            )
            with page.expect_navigation(wait_until="load"):
                inv_tab_loc.click()
            page.locator("tbody tr[data-sku]").first.wait_for(state="visible")
            step += 1

            remaining_skus = set(sku_decisions)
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
                    item = sku_decisions[sku]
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

                    save_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector=f"#save-{sku}",
                        value=None,
                        rationale=f"Click Save on {sku} row to open confirmation modal.",
                        trajectory_entries=trajectory_entries,
                    )
                    save_loc.click()
                    page.locator("#confirm-modal").wait_for(state="visible")
                    step += 1

                    reason_loc = record_step(
                        step=step,
                        page=page,
                        action_type="click",
                        selector=f"#reason-{reason_code}",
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

    write_summary_csv(summary_decisions)
    return summary_decisions, len(trajectory_entries)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Record Playwright gold trajectory for task_004_erp_three_way_match."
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
        f"Recorded gold trajectory ({total_steps} UI steps, {len(decisions)} invoices reconciled) "
        f"to {TRAJECTORY_PATH} and wrote {GOLD_SUMMARY_PATH.relative_to(BASE_DIR)}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
