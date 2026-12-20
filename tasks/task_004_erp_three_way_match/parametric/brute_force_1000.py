"""Exhaustive 1,000-seed in-memory brute-force validator and hardness ranker for task_004_erp_three_way_match."""

from __future__ import annotations

import argparse
from contextlib import closing
import csv
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from typing import Any

TASK_DIR = Path(__file__).resolve().parent.parent
if str(TASK_DIR) not in sys.path:
    sys.path.insert(0, str(TASK_DIR))

from parametric import generator  # noqa: E402
import seed as seeder  # noqa: E402
import verify as verifier  # noqa: E402

REPORT_PATH = Path(__file__).resolve().parent / "brute_force_1000_report.json"
TS = "2026-12-19 12:00:00"
VALID_REASONS = list(generator.REASON_CODES)
LOOKALIKE_SKUS = ("SKU-140", "SKU-270", "SKU-310")


class _MemFile:
    """In-memory file-like object supporting the minimal Path interface used by verify.py."""

    def __init__(self, name: str, data: str | None = None) -> None:
        self.name = name
        self._data = data

    def is_file(self) -> bool:
        return self._data is not None

    def read_bytes(self) -> bytes:
        if self._data is None:
            raise FileNotFoundError(self.name)
        return self._data.encode("utf-8")

    def open(self, mode: str = "r", encoding: str | None = None, newline: str | None = None) -> io.StringIO:
        if self._data is None:
            raise FileNotFoundError(self.name)
        return io.StringIO(self._data, newline=newline)


class _MemDir:
    """In-memory directory mapping filenames to text contents for zero-disk verification."""

    def __init__(self, files: dict[str, str]) -> None:
        self._files = files

    def __truediv__(self, filename: str) -> _MemFile:
        return _MemFile(filename, self._files.get(filename))


def render_summary_csv(rows: list[dict[str, Any]]) -> str:
    """Serialize reconciliation_summary.csv rows in memory preserving exact string formatting."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(generator.SUMMARY_CSV_HEADERS)
    for item in rows:
        raw_avail = item["added_available"]
        raw_quar = item["added_quarantine"]
        avail_out = raw_avail if isinstance(raw_avail, str) else str(int(raw_avail))
        quar_out = raw_quar if isinstance(raw_quar, str) else str(int(raw_quar))

        raw_payable = item["net_payable_amount"]
        payable_out = (
            raw_payable if isinstance(raw_payable, str) else f"{Decimal(str(raw_payable)):.2f}"
        )
        raw_var = item["price_variance_pct"]
        var_out = raw_var if isinstance(raw_var, str) else f"{Decimal(str(raw_var)):.2f}"

        raw_disp = item["dispute_flag"]
        disp_out = raw_disp if isinstance(raw_disp, str) else ("true" if bool(raw_disp) else "false")

        writer.writerow(
            [
                item["invoice_id"],
                item["po_id"],
                item["sku"],
                avail_out,
                quar_out,
                item["final_po_status"],
                item["final_invoice_status"],
                payable_out,
                var_out,
                disp_out,
                item["reason_code"],
            ]
        )
    return buf.getvalue()


def render_vendor_invoices_csv(csv_rows: list[dict[str, Any]]) -> str:
    """Serialize vendor_invoices.csv sorted ascending by invoice_id in memory."""
    ordered = sorted(csv_rows, key=lambda r: r["invoice_id"])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(generator.INVOICE_CSV_HEADERS)
    for row in ordered:
        writer.writerow(
            [
                row["invoice_id"],
                row["po_id"],
                row["grn_id"],
                row["sku"],
                row["vendor"],
                int(row["billed_qty"]),
                f"{Decimal(str(row['invoice_unit_price'])):.2f}",
                row["currency"],
            ]
        )
    return buf.getvalue()


def write_summary_csv(rows: list[dict[str, Any]], path: Path) -> None:
    """Write reconciliation_summary.csv to disk (used for finalist checks if needed)."""
    path.write_text(render_summary_csv(rows), encoding="utf-8", newline="")


def build_mem_zero_db(seed_data: dict[str, Any]) -> dict[str, Any]:
    """Construct an in-memory DB dict matching verify.load_database()'s exact schema and types."""
    return {
        "inventory": {
            r["sku"]: {
                "sku": r["sku"],
                "name": r["name"],
                "available_qty": int(r["available_qty"]),
                "quarantine_qty": int(r["quarantine_qty"]),
                "edit_count": 0,
                "updated_at": None,
            }
            for r in seed_data["inventory"]
        },
        "audit_log": [],
        "purchase_orders": {
            r["po_id"]: {
                "po_id": r["po_id"],
                "sku": r["sku"],
                "vendor": r["vendor"],
                "ordered_qty": int(r["ordered_qty"]),
                "po_unit_price": float(r["po_unit_price"]),
                "currency": r["currency"],
                "status": r["status"],
                "edit_count": 0,
                "updated_at": None,
            }
            for r in seed_data["purchase_orders"]
        },
        "grns": {
            r["grn_id"]: {
                "grn_id": r["grn_id"],
                "po_id": r["po_id"],
                "sku": r["sku"],
                "vendor": r["vendor"],
                "lot_id": r["lot_id"],
                "received_qty": int(r["received_qty"]),
                "damaged_qty": int(r["damaged_qty"]),
                "lot_status": r["lot_status"],
                "receipt_type": r["receipt_type"],
            }
            for r in seed_data["grns"]
        },
        "invoices": {
            r["invoice_id"]: {
                "invoice_id": r["invoice_id"],
                "po_id": r["po_id"],
                "grn_id": r["grn_id"],
                "sku": r["sku"],
                "vendor": r["vendor"],
                "billed_qty": int(r["billed_qty"]),
                "invoice_unit_price": float(r["invoice_unit_price"]),
                "currency": r["currency"],
                "record_type": r["record_type"],
                "approval_status": r["approval_status"],
                "edit_count": 0,
                "updated_at": None,
            }
            for r in seed_data["invoices"]
        },
        "notices": [
            {
                "id": r["id"],
                "display_order": idx,
                "tag": r["tag"],
                "tag_class": r["tag_class"],
                "title": r["title"],
                "author": r["author"],
                "posted": r["posted"],
                "body": r["body"],
            }
            for idx, r in enumerate(seed_data["notices"])
        ],
        "meta": {
            "schema_version": "1.0",
            "module_count": "5",
            "per_page": "10",
        },
    }


def clone_mem_db(base_db: dict[str, Any]) -> dict[str, Any]:
    """Clone mutable tables of an in-memory DB dict so mutations stay completely isolated."""
    return {
        "inventory": {k: dict(v) for k, v in base_db["inventory"].items()},
        "audit_log": [dict(row) for row in base_db["audit_log"]],
        "purchase_orders": {k: dict(v) for k, v in base_db["purchase_orders"].items()},
        "grns": base_db["grns"],
        "invoices": {k: dict(v) for k, v in base_db["invoices"].items()},
        "notices": base_db["notices"],
        "meta": base_db["meta"],
    }


def apply_state_to_mem_db(
    db: dict[str, Any],
    seed_inv_map: dict[str, tuple[int, int]],
    sku_changes: dict[str, tuple[int, int, str]],
    po_updates: dict[str, str],
    inv_updates: dict[str, str],
) -> None:
    """Apply inventory/audit_log/PO/invoice updates to an in-memory DB dict."""
    next_audit_id = len(db["audit_log"]) + 1
    for sku, (add_a, add_q, reason) in sorted(sku_changes.items()):
        old_a, old_q = seed_inv_map[sku]
        new_a = old_a + int(add_a)
        new_q = old_q + int(add_q)
        inv_row = db["inventory"][sku]
        inv_row["available_qty"] = new_a
        inv_row["quarantine_qty"] = new_q
        inv_row["edit_count"] = 1
        inv_row["updated_at"] = TS
        db["audit_log"].append(
            {
                "id": next_audit_id,
                "sku": sku,
                "old_avail": old_a,
                "new_avail": new_a,
                "old_quar": old_q,
                "new_quar": new_q,
                "reason_code": reason,
                "created_at": TS,
            }
        )
        next_audit_id += 1
    for po_id, status in sorted(po_updates.items()):
        po_row = db["purchase_orders"][po_id]
        po_row["status"] = status
        po_row["edit_count"] = 1
        po_row["updated_at"] = TS
    for inv_id, ap_status in sorted(inv_updates.items()):
        inv_row = db["invoices"][inv_id]
        inv_row["approval_status"] = ap_status
        inv_row["edit_count"] = 1
        inv_row["updated_at"] = TS


def verify_in_memory(
    db: dict[str, Any],
    files: dict[str, str],
    expected_state: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Run the exact verify.py checks purely in memory with zero disk I/O."""
    mem_dir = _MemDir(files)
    csv_errors = verifier.verify_vendor_invoices_integrity(
        mem_dir / "vendor_invoices.csv", expected_state  # type: ignore[arg-type]
    )
    failures: list[str] = []
    failures.extend(verifier.check_a_inventory(db, [], expected_state))
    failures.extend(verifier.check_b_audit_log(db, [], expected_state))
    failures.extend(verifier.check_c_pos_grns_invoices_notices(db, [], expected_state))
    summary_errors, _ = verifier.check_d_summary_csv(
        mem_dir, csv_errors, expected_state  # type: ignore[arg-type]
    )
    failures.extend(summary_errors)
    return len(failures) == 0, failures


def compute_variant_outcomes(
    seed_data: dict[str, Any],
    policies: dict[str, Any],
    *,
    ignore_audit_freeze: bool = False,
    ignore_duplicate_decoy: bool = False,
    ignore_rollback: bool = False,
    ignore_lot_recall: bool = False,
    ignore_fx: bool = False,
    ignore_case_mult: bool = False,
    ignore_escalation: bool = False,
) -> tuple[dict[str, tuple[int, int, str]], dict[str, str], dict[str, str], list[dict[str, Any]]]:
    """Reconcile seed_data under custom policy/bug toggles to synthesize realistic adversarial baselines."""
    fx_rates: dict[str, Decimal] = dict(policies["fx_rates"])
    vendor_case_sizes: dict[str, int] = dict(policies["vendor_case_sizes"])
    sku_overrides: dict[str, str] = dict(policies["sku_overrides"])
    frozen_skus: set[str] = set(policies["frozen_skus"])
    frozen_pos: set[str] = set(policies["frozen_pos"])
    var_threshold: Decimal = policies["var_threshold"]
    escalation_threshold: Decimal = policies["escalation_threshold"]

    po_by_id = {row["po_id"]: row for row in seed_data["purchase_orders"]}
    grn_by_id = {row["grn_id"]: row for row in seed_data["grns"]}
    inv_by_id = {row["invoice_id"]: row for row in seed_data["invoices"]}

    sku_changes: dict[str, tuple[int, int, str]] = {}
    po_updates: dict[str, str] = {}
    inv_updates: dict[str, str] = {}
    summary_rows: list[dict[str, Any]] = []

    for csv_row in sorted(seed_data["vendor_invoices_csv"], key=lambda r: r["invoice_id"]):
        inv_id = csv_row["invoice_id"]
        po_id = csv_row["po_id"]
        grn_id = csv_row["grn_id"]
        sku = csv_row["sku"]
        vendor = csv_row["vendor"]
        billed_qty = int(csv_row["billed_qty"])
        inv_price_raw = Decimal(str(csv_row["invoice_unit_price"])).quantize(Decimal("0.01"))
        inv_curr = str(csv_row["currency"])

        inv_rec = inv_by_id[inv_id]
        po_rec = po_by_id[po_id]
        grn_rec = grn_by_id[grn_id]

        if not ignore_audit_freeze and (sku in frozen_skus or po_id in frozen_pos):
            continue
        if not ignore_duplicate_decoy and inv_rec["record_type"] == "DuplicateDecoy":
            continue

        po_price_raw = Decimal(str(po_rec["po_unit_price"])).quantize(Decimal("0.01"))
        po_curr = str(po_rec["currency"])
        ordered_qty = int(po_rec["ordered_qty"])

        if ignore_fx:
            po_usd = po_price_raw
            inv_usd = inv_price_raw
        else:
            po_usd = generator.round_money(po_price_raw * fx_rates[po_curr])
            inv_usd = generator.round_money(inv_price_raw * fx_rates[inv_curr])
        price_var = generator.round_money(((inv_usd - po_usd) / po_usd) * Decimal("100"))

        if grn_rec["receipt_type"] == "Rollback" and not ignore_rollback:
            po_updates[po_id] = "OnHold"
            inv_updates[inv_id] = "Rejected"
            summary_rows.append(
                {
                    "invoice_id": inv_id,
                    "po_id": po_id,
                    "sku": sku,
                    "added_available": 0,
                    "added_quarantine": 0,
                    "final_po_status": "OnHold",
                    "final_invoice_status": "Rejected",
                    "net_payable_amount": "0.00",
                    "price_variance_pct": f"{price_var:.2f}",
                    "dispute_flag": False,
                    "reason_code": "ROLLBACK_REVERSAL",
                }
            )
            continue

        case_mult = 1 if ignore_case_mult else vendor_case_sizes.get(vendor, 1)
        received_units = int(grn_rec["received_qty"]) * case_mult
        damaged_units = int(grn_rec["damaged_qty"]) * case_mult
        intact_units = received_units - damaged_units

        is_recalled = (grn_rec["lot_status"] == "Recalled") and not ignore_lot_recall
        is_quar_ovr = sku_overrides.get(sku) == "QUARANTINE_ALL"
        is_quarantined = is_recalled or is_quar_ovr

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

        dispute_flag = (price_var > var_threshold) or (billed_qty > received_units)
        if dispute_flag:
            final_po_status = "Disputed"
        elif received_units >= ordered_qty:
            final_po_status = "Closed"
        else:
            final_po_status = "Partial"

        if is_quarantined:
            net_payable = Decimal("0.00")
        else:
            net_payable = generator.round_money(Decimal(min(billed_qty, intact_units)) * inv_usd)

        if dispute_flag or (not ignore_escalation and net_payable >= escalation_threshold):
            final_inv_status = "Escalated"
        elif is_quarantined:
            final_inv_status = "Quarantined"
        else:
            final_inv_status = "Approved"

        if not (ignore_duplicate_decoy and inv_rec["record_type"] == "DuplicateDecoy"):
            sku_changes[sku] = (added_avail, added_quar, reason_code)
            po_updates[po_id] = final_po_status
        inv_updates[inv_id] = final_inv_status
        summary_rows.append(
            {
                "invoice_id": inv_id,
                "po_id": po_id,
                "sku": sku,
                "added_available": added_avail,
                "added_quarantine": added_quar,
                "final_po_status": final_po_status,
                "final_invoice_status": final_inv_status,
                "net_payable_amount": f"{net_payable:.2f}",
                "price_variance_pct": f"{price_var:.2f}",
                "dispute_flag": dispute_flag,
                "reason_code": reason_code,
            }
        )

    return sku_changes, po_updates, inv_updates, summary_rows


def check_rounding_consistency(
    seed_data: dict[str, Any],
    active_policies: dict[str, Any],
    expected_state: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Verify zero divergence across ROUND_HALF_UP, ROUND_HALF_EVEN, float, and exact-vs-rounded thresholds."""
    fx_rates: dict[str, Decimal] = active_policies["fx_rates"]
    vendor_case_sizes: dict[str, int] = active_policies["vendor_case_sizes"]
    sku_overrides: dict[str, str] = active_policies["sku_overrides"]
    frozen_skus: set[str] = active_policies["frozen_skus"]
    frozen_pos: set[str] = active_policies["frozen_pos"]
    var_threshold: Decimal = active_policies["var_threshold"]

    po_by_id = {row["po_id"]: row for row in seed_data["purchase_orders"]}
    grn_by_id = {row["grn_id"]: row for row in seed_data["grns"]}
    inv_by_id = {row["invoice_id"]: row for row in seed_data["invoices"]}

    reasons: list[str] = []
    for csv_row in sorted(seed_data["vendor_invoices_csv"], key=lambda r: r["invoice_id"]):
        inv_id = csv_row["invoice_id"]
        po_id = csv_row["po_id"]
        grn_id = csv_row["grn_id"]
        sku = csv_row["sku"]
        vendor = csv_row["vendor"]
        billed_qty = int(csv_row["billed_qty"])

        inv_rec = inv_by_id[inv_id]
        po_rec = po_by_id[po_id]
        grn_rec = grn_by_id[grn_id]
        if sku in frozen_skus or po_id in frozen_pos or inv_rec["record_type"] == "DuplicateDecoy":
            continue

        po_raw = Decimal(str(po_rec["po_unit_price"])).quantize(Decimal("0.01"))
        inv_raw = Decimal(str(csv_row["invoice_unit_price"])).quantize(Decimal("0.01"))
        po_fx = fx_rates[str(po_rec["currency"])]
        inv_fx = fx_rates[str(csv_row["currency"])]

        po_prod = po_raw * po_fx
        inv_prod = inv_raw * inv_fx
        po_up = po_prod.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        po_even = po_prod.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        po_flt = f"{round(float(po_raw) * float(po_fx), 2):.2f}"
        if not (f"{po_up:.2f}" == f"{po_even:.2f}" == po_flt and po_prod == po_up):
            reasons.append(f"{inv_id}: po_usd rounding divergence (up={po_up}, even={po_even}, flt={po_flt}, exact={po_prod})")

        inv_up = inv_prod.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        inv_even = inv_prod.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        inv_flt = f"{round(float(inv_raw) * float(inv_fx), 2):.2f}"
        if not (f"{inv_up:.2f}" == f"{inv_even:.2f}" == inv_flt and inv_prod == inv_up):
            reasons.append(f"{inv_id}: inv_usd rounding divergence (up={inv_up}, even={inv_even}, flt={inv_flt}, exact={inv_prod})")

        exact_var = ((inv_up - po_up) / po_up) * Decimal("100")
        var_up = exact_var.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        var_even = exact_var.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
        var_flt = f"{round(((float(inv_up) - float(po_up)) / float(po_up)) * 100.0, 2):.2f}"
        if not (f"{var_up:.2f}" == f"{var_even:.2f}" == var_flt):
            reasons.append(f"{inv_id}: price_variance_pct divergence (up={var_up}, even={var_even}, flt={var_flt})")
        if var_up == var_threshold or exact_var == var_threshold:
            reasons.append(f"{inv_id}: exact tie on var_threshold ({var_threshold})")
        if (exact_var > var_threshold) != (var_up > var_threshold):
            reasons.append(f"{inv_id}: exact vs rounded threshold flip (exact={exact_var}, rounded={var_up}, thr={var_threshold})")

        if grn_rec["receipt_type"] == "Rollback":
            if expected_state["expected_summary_rows"][inv_id]["price_variance_pct"] == "0.00":
                reasons.append(f"{inv_id}: rollback_grn has zero price_variance_pct")
            continue

        case_mult = vendor_case_sizes.get(vendor, 1)
        received_units = int(grn_rec["received_qty"]) * case_mult
        damaged_units = int(grn_rec["damaged_qty"]) * case_mult
        intact_units = received_units - damaged_units
        is_quarantined = (grn_rec["lot_status"] == "Recalled") or (sku_overrides.get(sku) == "QUARANTINE_ALL")
        if not is_quarantined:
            billable = min(billed_qty, intact_units)
            pay_prod = Decimal(billable) * inv_up
            pay_up = pay_prod.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            pay_even = pay_prod.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
            pay_flt = f"{round(billable * float(inv_up), 2):.2f}"
            if not (f"{pay_up:.2f}" == f"{pay_even:.2f}" == pay_flt and pay_prod == pay_up):
                reasons.append(f"{inv_id}: net_payable divergence (up={pay_up}, even={pay_even}, flt={pay_flt})")

    return len(reasons) == 0, reasons


def extract_hardness_metrics(
    seed_data: dict[str, Any],
    expected_state: dict[str, Any],
    *,
    stale_fx_flips_status: bool,
    stale_var_flips_status: bool,
) -> dict[str, Any]:
    """Compute composite hardness score and detailed structural/boundary metrics for a valid seed."""
    base = generator.score_seed_complexity(seed_data)
    active_policies = expected_state["active_policies"]
    var_final = Decimal(active_policies["var_threshold"])
    esc_threshold = Decimal(active_policies["escalation_threshold"])

    earliest_notices = [
        n
        for n in seed_data["notices"]
        if "supersedes" not in n["body"].lower() and n["id"] != "OPS-2026-102"
    ]
    stale_policies = generator.parse_policies_from_notices(earliest_notices)
    var_old: Decimal = stale_policies["var_threshold"]
    fx_old_map: dict[str, Decimal] = stale_policies["fx_rates"]
    fx_final_map = {k: Decimal(v) for k, v in active_policies["fx_rates"].items()}
    case_old_map: dict[str, int] = stale_policies["vendor_case_sizes"]
    case_final_map: dict[str, int] = active_policies["vendor_case_sizes"]

    fx_changed_ccy = next(
        ccy for ccy in ("EUR", "GBP", "CAD") if fx_old_map[ccy] != fx_final_map[ccy]
    )
    fx_delta = fx_final_map[fx_changed_ccy] - fx_old_map[fx_changed_ccy]

    po_by_id = {r["po_id"]: r for r in seed_data["purchase_orders"]}
    grn_by_id = {r["grn_id"]: r for r in seed_data["grns"]}

    var_gaps: list[Decimal] = []
    in_trap_zone = 0
    lo_thr = min(var_old, var_final)
    hi_thr = max(var_old, var_final)
    rollback_variance_pct = "0.00"
    min_esc_gap = Decimal("99999.99")

    for row in expected_state["expected_summary_rows"].values():
        vp = Decimal(row["price_variance_pct"])
        if row["reason_code"] == "ROLLBACK_REVERSAL":
            rollback_variance_pct = row["price_variance_pct"]
        else:
            if vp != Decimal("0.00"):
                var_gaps.append(abs(vp - var_final))
            if lo_thr < vp < hi_thr:
                in_trap_zone += 1
        payable = Decimal(row["net_payable_amount"])
        if payable > Decimal("0.00"):
            esc_gap = abs(payable - esc_threshold)
            if esc_gap < min_esc_gap:
                min_esc_gap = esc_gap

    var_gaps.sort()
    min_var_gap = var_gaps[0] if var_gaps else Decimal("9.99")
    second_var_gap = var_gaps[1] if len(var_gaps) > 1 else min_var_gap
    near_escalation_threshold = min_esc_gap <= Decimal("150.00")
    rollback_nonzero_variance = Decimal(rollback_variance_pct) != Decimal("0.00")

    case_vendor = next(iter(case_final_map))
    case_grn = next(g for g in seed_data["grns"] if g["vendor"] == case_vendor and g["po_id"] != "PO-2026-12")
    case_has_damage = int(case_grn["damaged_qty"]) > 0

    recalled_grn = next(g for g in seed_data["grns"] if g["lot_status"] == "Recalled" and g["po_id"] != "PO-2026-12")
    recalled_po = po_by_id[recalled_grn["po_id"]]
    recalled_inv_csv = next(r for r in seed_data["vendor_invoices_csv"] if r["po_id"] == recalled_po["po_id"])
    fx_on_invoice = recalled_inv_csv["currency"] != "USD"

    dup_inv = next(r for r in seed_data["invoices"] if r["record_type"] == "DuplicateDecoy")
    dup_po = po_by_id[dup_inv["po_id"]]
    dup_grn = grn_by_id[dup_inv["grn_id"]]
    if dup_grn["damaged_qty"] > 0:
        dup_source_role = "damage_short"
    elif Decimal(str(dup_po["ordered_qty"])) * Decimal(str(dup_po["po_unit_price"])) >= esc_threshold:
        dup_source_role = "high_value_escalation"
    else:
        dup_source_role = "clean_ok"

    base_score = float(base["complexity_score"])
    cross_view_score = float(base["cross_view_hops"] * 4 + base["max_override_depth"] * 5)
    tightness_score = round(
        (1.0 - min(float(min_var_gap), 1.0)) * 20.0
        + (1.0 - min(float(second_var_gap), 1.0)) * 10.0,
        2,
    )
    polarity_bonus = 10.0 if base["quarantine_3hop_final"] == "QUARANTINE_ALL" else 0.0
    coupling_bonus = (
        (6.0 if case_has_damage else 0.0)
        + (4.0 if fx_on_invoice else 0.0)
        + (2.0 if dup_source_role != "clean_ok" else 0.0)
        + (3.0 * in_trap_zone)
    )
    override_cascade_bonus = (
        (20.0 if stale_fx_flips_status else 0.0)
        + (5.0 if stale_var_flips_status else 0.0)
        + (10.0 if near_escalation_threshold else 0.0)
        + (5.0 if rollback_nonzero_variance else 0.0)
    )
    non_usd_total = (
        sum(1 for r in seed_data["vendor_invoices_csv"] if r["currency"] != "USD")
        + sum(1 for r in seed_data["purchase_orders"] if r["currency"] != "USD")
    )

    composite_score = round(
        base_score
        + cross_view_score
        + tightness_score
        + polarity_bonus
        + coupling_bonus
        + override_cascade_bonus,
        2,
    )

    assert len(expected_state["expected_sku_changes"]) == 7

    return {
        "seed_id": seed_data["seed_id"],
        "composite_score": composite_score,
        "score_breakdown": {
            "base_complexity_score": base_score,
            "cross_view_and_depth_score": cross_view_score,
            "variance_tightness_score": tightness_score,
            "polarity_bonus": polarity_bonus,
            "coupling_bonus": coupling_bonus,
            "override_cascade_bonus": override_cascade_bonus,
        },
        "complexity_score": base["complexity_score"],
        "trap_families_present": base["trap_families_present"],
        "override_memos": base["override_memos"],
        "max_override_depth": base["max_override_depth"],
        "cross_view_hops": base["cross_view_hops"],
        "near_boundary_variances": base["near_boundary_variances"],
        "min_var_gap_pct": f"{min_var_gap:.2f}",
        "second_var_gap_pct": f"{second_var_gap:.2f}",
        "in_trap_zone_count": in_trap_zone,
        "var_old": f"{var_old:.1f}",
        "var_threshold": base["var_threshold"],
        "threshold_direction": "tighten" if var_final < var_old else "loosen",
        "escalation_threshold": base["escalation_threshold"],
        "min_escalation_gap_usd": f"{min_esc_gap:.2f}",
        "near_escalation_threshold": near_escalation_threshold,
        "stale_fx_flips_status": stale_fx_flips_status,
        "stale_var_flips_status": stale_var_flips_status,
        "rollback_variance_pct": rollback_variance_pct,
        "rollback_nonzero_variance": rollback_nonzero_variance,
        "quarantine_3hop_final": base["quarantine_3hop_final"],
        "case_vendor": case_vendor,
        "case_mult_old": case_old_map[case_vendor],
        "case_mult_final": case_final_map[case_vendor],
        "case_conversion_has_damage": case_has_damage,
        "fx_currency": fx_changed_ccy,
        "fx_old": f"{fx_old_map[fx_changed_ccy]:.2f}",
        "fx_final": f"{fx_final_map[fx_changed_ccy]:.2f}",
        "fx_delta": f"{fx_delta:+.2f}",
        "fx_on_invoice": fx_on_invoice,
        "non_usd_record_count": non_usd_total,
        "dup_source_role": dup_source_role,
        "distinct_reason_codes": base["distinct_reason_codes"],
        "decoy_records": base["decoy_records"],
        "optimal_gui_steps": base["optimal_gui_steps"],
        "max_inventory_page": base["max_inventory_page"],
        "frozen_skus": active_policies["frozen_skus"],
        "frozen_pos": active_policies["frozen_pos"],
    }


def export_top5_and_sqlite_sanity(top5_records: list[dict[str, Any]], export_dir: Path) -> None:
    """Export top-5 seed bundles (raw inputs + out-of-band expected_state.json) and verify via real SQLite."""
    expected_raw_keys = {
        "seed_id",
        "inventory",
        "purchase_orders",
        "grns",
        "invoices",
        "vendor_invoices_csv",
        "notices",
    }
    export_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="task004_top5_sqlite_") as tmp_str:
        tmp_dir = Path(tmp_str)
        for rec in top5_records:
            sid = int(rec["seed_id"])
            seed_data = generator.generate_seed_data(sid)
            expected_state = generator.compute_expected_state(seed_data)
            if set(seed_data.keys()) != expected_raw_keys:
                raise RuntimeError(f"seed_data.json for seed {sid} has unexpected keys: {sorted(seed_data.keys())}")

            bundle_dir = export_dir / f"seed_{sid}"
            bundle_dir.mkdir(parents=True, exist_ok=True)
            seed_path = bundle_dir / "seed_data.json"
            csv_path = bundle_dir / "vendor_invoices.csv"
            exp_path = bundle_dir / "expected_state.json"

            seed_path.write_text(json.dumps(seed_data, indent=2) + "\n", encoding="utf-8")
            generator.write_vendor_invoices_csv(seed_data["vendor_invoices_csv"], csv_path)
            exp_path.write_text(json.dumps(expected_state, indent=2, sort_keys=True) + "\n", encoding="utf-8")

            # Verify load_runtime_expected_state() compatibility via env var.
            prev_env = os.environ.get("VERIFY_EXPECTED_STATE_PATH")
            os.environ["VERIFY_EXPECTED_STATE_PATH"] = str(exp_path)
            try:
                loaded_exp, load_err = verifier.load_runtime_expected_state()
            finally:
                if prev_env is None:
                    os.environ.pop("VERIFY_EXPECTED_STATE_PATH", None)
                else:
                    os.environ["VERIFY_EXPECTED_STATE_PATH"] = prev_env
            if load_err or loaded_exp != expected_state:
                raise RuntimeError(f"load_runtime_expected_state mismatch for seed {sid}: {load_err}")

            # Real SQLite round-trip checks: zero_action fails, gold passes, SQLite 'NaN' and Inf fail.
            work_dir = tmp_dir / f"seed_{sid}"
            work_dir.mkdir(parents=True, exist_ok=True)
            db_path = work_dir / "inventory.db"
            work_csv = work_dir / "vendor_invoices.csv"
            seeder.reset_database(db_path=db_path, seed_path=seed_path)
            work_csv.write_text(csv_path.read_text(encoding="utf-8"), encoding="utf-8")

            ok_zero, _ = verifier.verify_directory(work_dir, loaded_exp)
            if ok_zero:
                raise RuntimeError(f"SQLite sanity: zero_action unexpectedly passed for seed {sid}")

            seed_inv_map = {
                sku: (int(av), int(qr))
                for sku, (_, av, qr) in loaded_exp["expected_seed_inventory"].items()
            }
            gold_sku_changes = {
                sku: (int(v[0]), int(v[1]), str(v[2]))
                for sku, v in loaded_exp["expected_sku_changes"].items()
            }
            gold_summary_rows = [
                loaded_exp["expected_summary_rows"][k]
                for k in sorted(loaded_exp["expected_summary_rows"])
            ]
            with closing(sqlite3.connect(db_path)) as conn:
                for sku, (add_a, add_q, reason) in sorted(gold_sku_changes.items()):
                    old_a, old_q = seed_inv_map[sku]
                    conn.execute(
                        "UPDATE inventory SET available_qty = ?, quarantine_qty = ?, edit_count = 1, updated_at = ? WHERE sku = ?",
                        (old_a + add_a, old_q + add_q, TS, sku),
                    )
                    conn.execute(
                        "INSERT INTO audit_log (sku, old_avail, new_avail, old_quar, new_quar, reason_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (sku, old_a, old_a + add_a, old_q, old_q + add_q, reason, TS),
                    )
                for po_id, status in sorted(loaded_exp["expected_po_updates"].items()):
                    conn.execute(
                        "UPDATE purchase_orders SET status = ?, edit_count = 1, updated_at = ? WHERE po_id = ?",
                        (status, TS, po_id),
                    )
                for inv_id, ap_status in sorted(loaded_exp["expected_invoice_updates"].items()):
                    conn.execute(
                        "UPDATE invoices SET approval_status = ?, edit_count = 1, updated_at = ? WHERE invoice_id = ?",
                        (ap_status, TS, inv_id),
                    )
                conn.commit()
            write_summary_csv(gold_summary_rows, work_dir / "reconciliation_summary.csv")
            ok_gold, gold_reasons = verifier.verify_directory(work_dir, loaded_exp)
            if not ok_gold:
                raise RuntimeError(f"SQLite sanity: gold failed for seed {sid}: {gold_reasons}")

            # Verify SQLite text 'NaN' and IEEE Inf (9e999) both fail verify_directory.
            target_po = sorted(loaded_exp["expected_po_updates"])[0]
            for bad_expr in ("'NaN'", "9e999"):
                with closing(sqlite3.connect(db_path)) as conn:
                    conn.execute(f"UPDATE purchase_orders SET po_unit_price = {bad_expr} WHERE po_id = ?", (target_po,))
                    conn.commit()
                ok_bad, _ = verifier.verify_directory(work_dir, loaded_exp)
                if ok_bad:
                    raise RuntimeError(f"SQLite sanity: {bad_expr} unexpectedly passed for seed {sid}")
            print(f"[export+sqlite-sanity] seed_{sid} OK -> {bundle_dir}", flush=True)


def run_sweep(seed_count: int, output_path: Path, export_top5_dir: Path | None = None) -> int:
    """In-memory brute-force validation of seed_id in range(seed_count) against all checks."""
    t0 = time.perf_counter()

    check_specs: list[tuple[str, bool]] = [
        ("zero_action", False),
        ("gold_valid", True),
        ("rounding_consistency", True),
        ("ignore_all_memos_stale_rules", False),
        ("single_hop_earliest_memo", False),
        ("stale_3hop_mid_memo", False),
        ("stale_fx_rate_only", False),
        ("stale_case_mult_only", False),
        ("stale_var_threshold_only", False),
        ("ignore_audit_freeze", False),
        ("ignore_duplicate_decoy", False),
        ("ignore_rollback_adds_stock", False),
        ("rollback_zero_variance_hardcode", False),
        ("ignore_lot_recall", False),
        ("ignore_fx_conversion", False),
        ("ignore_case_conversion", False),
        ("ignore_escalation_threshold", False),
        ("wrong_payable_billed_qty", False),
        ("wrong_payable_including_damaged", False),
        ("wrong_payable_recalled_nonzero", False),
        ("wrong_reason_precedence", False),
        ("direct_sqlite_no_audit", False),
        ("partial_missing_one_invoice", False),
        ("edit_and_revert_frozen_sku", False),
        ("noop_audit_log_row", False),
        ("whitespace_updated_at", False),
        ("invalid_timestamp_garbage", False),
        ("audit_log_timestamp_mismatch", False),
        ("nan_sqlite_price", False),
        ("plus_prefix_int", False),
        ("signed_zero_csv", False),
        ("dispute_flag_uppercase", False),
        ("tamper_vendor_invoices_csv", False),
        ("unsorted_summary_csv", False),
        ("wrong_reason_code", False),
        ("dual_csv_conflict", False),
        ("lookalike_sku_mutated", False),
    ]

    per_check_stats: dict[str, dict[str, Any]] = {
        name: {
            "expected_pass": exp_pass,
            "passed": 0,
            "failed": 0,
            "unexpected_count": 0,
            "sample_failure_reason": None,
        }
        for name, exp_pass in check_specs
    }

    exploits_found: list[dict[str, Any]] = []
    valid_records: list[dict[str, Any]] = []
    rejected_seed_ids: list[int] = []
    total_checks_run = 0

    dist_quarantine_polarity: dict[str, int] = {}
    dist_var_threshold: dict[str, int] = {}
    dist_fx_ccy: dict[str, int] = {}
    dist_near_boundary: dict[str, int] = {}
    dist_max_page: dict[str, int] = {}
    dist_case_damage = 0
    dist_fx_on_invoice = 0
    dist_stale_fx_flips = 0
    dist_stale_var_flips = 0
    dist_near_esc = 0
    dist_rb_neg = 0
    dist_rb_pos = 0
    dist_rb_zero = 0
    dist_steps: list[int] = []
    dist_min_gaps: list[Decimal] = []

    for seed_id in range(seed_count):
        seed_data = generator.generate_seed_data(seed_id)
        expected_state = generator.compute_expected_state(seed_data)
        active_policies_parsed = generator.parse_policies_from_notices(seed_data["notices"])

        base_zero_db = build_mem_zero_db(seed_data)
        base_csv_text = render_vendor_invoices_csv(seed_data["vendor_invoices_csv"])

        seed_inv_map = {
            sku: (int(av), int(qr))
            for sku, (_, av, qr) in expected_state["expected_seed_inventory"].items()
        }
        gold_sku_changes = {
            sku: (int(v[0]), int(v[1]), str(v[2]))
            for sku, v in expected_state["expected_sku_changes"].items()
        }
        gold_po_updates = dict(expected_state["expected_po_updates"])
        gold_inv_updates = dict(expected_state["expected_invoice_updates"])
        gold_summary_rows = [
            expected_state["expected_summary_rows"][k]
            for k in sorted(expected_state["expected_summary_rows"])
        ]
        gold_summary_csv_text = render_summary_csv(gold_summary_rows)

        base_gold_db = clone_mem_db(base_zero_db)
        apply_state_to_mem_db(
            base_gold_db, seed_inv_map, gold_sku_changes, gold_po_updates, gold_inv_updates
        )

        # Policy subsets for memo-override ablations.
        no_override_notices = [
            n
            for n in seed_data["notices"]
            if "supersedes" not in n["body"].lower() and n["id"] != "OPS-2026-102"
        ]
        earliest_chain_notices = [
            n for n in seed_data["notices"] if "supersedes" not in n["body"].lower()
        ]
        drop_hop3_notices = [n for n in seed_data["notices"] if n["id"] != "OPS-2026-112"]
        drop_fx_notices = [n for n in seed_data["notices"] if n["id"] != "OPS-2026-110"]
        drop_case_notices = [n for n in seed_data["notices"] if n["id"] != "OPS-2026-109"]
        drop_var_notices = [n for n in seed_data["notices"] if n["id"] != "OPS-2026-111"]

        policies_ignore_all = generator.parse_policies_from_notices(no_override_notices)
        policies_single_hop = generator.parse_policies_from_notices(earliest_chain_notices)
        policies_mid_hop3 = generator.parse_policies_from_notices(drop_hop3_notices)
        policies_stale_fx = generator.parse_policies_from_notices(drop_fx_notices)
        policies_stale_case = generator.parse_policies_from_notices(drop_case_notices)
        policies_stale_var = generator.parse_policies_from_notices(drop_var_notices)

        # Check cascade status flips for stale FX / stale variance overrides.
        _, fx_po_upd, fx_inv_upd, _ = compute_variant_outcomes(seed_data, policies_stale_fx)
        stale_fx_flips_status = (fx_po_upd != gold_po_updates) or (fx_inv_upd != gold_inv_updates)

        _, var_po_upd, var_inv_upd, _ = compute_variant_outcomes(seed_data, policies_stale_var)
        stale_var_flips_status = (var_po_upd != gold_po_updates) or (var_inv_upd != gold_inv_updates)

        # Precompute lookup handles for targeted mutations.
        po_by_id = {r["po_id"]: r for r in seed_data["purchase_orders"]}
        grn_by_id = {r["grn_id"]: r for r in seed_data["grns"]}
        inv_by_id = {r["invoice_id"]: r for r in seed_data["invoices"]}
        fx_rates = active_policies_parsed["fx_rates"]

        frozen_sku = expected_state["active_policies"]["frozen_skus"][0]
        changed_sku_sorted = sorted(gold_sku_changes)[0]
        changed_sku_reason = gold_sku_changes[changed_sku_sorted][2]
        wrong_reason = next(r for r in VALID_REASONS if r != changed_sku_reason)
        lookalike_sku = LOOKALIKE_SKUS[seed_id % len(LOOKALIKE_SKUS)]
        first_po_id = sorted(gold_po_updates)[0]

        def row_inv_usd(row: dict[str, Any]) -> Decimal:
            inv_r = inv_by_id[row["invoice_id"]]
            raw_p = Decimal(str(inv_r["invoice_unit_price"])).quantize(Decimal("0.01"))
            return generator.round_money(raw_p * fx_rates[str(inv_r["currency"])])

        # Identify target summary rows for math/precedence/format ablations.
        rb_row_idx = next(i for i, r in enumerate(gold_summary_rows) if r["reason_code"] == "ROLLBACK_REVERSAL")
        overbill_idx = next(
            i
            for i, r in enumerate(gold_summary_rows)
            if r["reason_code"] == "SHORT_SHIP_HOLD"
            and inv_by_id[r["invoice_id"]]["billed_qty"] > grn_by_id[inv_by_id[r["invoice_id"]]["grn_id"]]["received_qty"]
        )
        damage_idx = next(
            i for i, r in enumerate(gold_summary_rows) if r["reason_code"] == "DAMAGE_SPLIT"
        )
        recall_idx = next(
            i
            for i, r in enumerate(gold_summary_rows)
            if grn_by_id[inv_by_id[r["invoice_id"]]["grn_id"]]["lot_status"] == "Recalled"
        )
        case_idx = next(
            i for i, r in enumerate(gold_summary_rows) if r["reason_code"] == "CASE_CONVERSION"
        )
        case_grn = grn_by_id[inv_by_id[gold_summary_rows[case_idx]["invoice_id"]]["grn_id"]]
        prec_idx = case_idx if int(case_grn["damaged_qty"]) > 0 else recall_idx
        prec_sku = gold_summary_rows[prec_idx]["sku"]
        pos_avail_idx = next(
            i for i, r in enumerate(gold_summary_rows) if int(r["added_available"]) > 0
        )
        zero_var_idx = next(
            i for i, r in enumerate(gold_summary_rows) if r["price_variance_pct"] == "0.00"
        )

        # Helper to run a policy-based variant check in memory.
        def eval_policy_variant(pol: dict[str, Any], **kwargs: bool) -> tuple[bool, list[str]]:
            sc, pu, iu, sr = compute_variant_outcomes(seed_data, pol, **kwargs)
            db = clone_mem_db(base_zero_db)
            apply_state_to_mem_db(db, seed_inv_map, sc, pu, iu)
            files = {
                "vendor_invoices.csv": base_csv_text,
                "reconciliation_summary.csv": render_summary_csv(sr),
            }
            return verify_in_memory(db, files, expected_state)

        def record_check(name: str, ok: bool, reasons: list[str], exp_pass: bool) -> bool:
            nonlocal total_checks_run
            total_checks_run += 1
            st = per_check_stats[name]
            if ok:
                st["passed"] += 1
            else:
                st["failed"] += 1
                if st["sample_failure_reason"] is None and reasons:
                    st["sample_failure_reason"] = reasons[0]
            if ok != exp_pass:
                st["unexpected_count"] += 1
                exploits_found.append(
                    {
                        "seed_id": seed_id,
                        "check": name,
                        "expected_pass": exp_pass,
                        "actual_pass": ok,
                        "reasons": reasons[:5],
                    }
                )
                return False
            return True

        seed_ok = True

        # 1. zero_action
        ok, rs = verify_in_memory(base_zero_db, {"vendor_invoices.csv": base_csv_text}, expected_state)
        seed_ok &= record_check("zero_action", ok, rs, False)

        # 2. gold_valid
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("gold_valid", ok, rs, True)

        # 3. rounding_consistency
        ok, rs = check_rounding_consistency(seed_data, active_policies_parsed, expected_state)
        seed_ok &= record_check("rounding_consistency", ok, rs, True)

        # 4-17. Policy / rule / single-memo ablations
        policy_tests: list[tuple[str, dict[str, Any], dict[str, bool]]] = [
            ("ignore_all_memos_stale_rules", policies_ignore_all, {}),
            ("single_hop_earliest_memo", policies_single_hop, {}),
            ("stale_3hop_mid_memo", policies_mid_hop3, {}),
            ("stale_fx_rate_only", policies_stale_fx, {}),
            ("stale_case_mult_only", policies_stale_case, {}),
            ("stale_var_threshold_only", policies_stale_var, {}),
            ("ignore_audit_freeze", active_policies_parsed, {"ignore_audit_freeze": True}),
            ("ignore_duplicate_decoy", active_policies_parsed, {"ignore_duplicate_decoy": True}),
            ("ignore_rollback_adds_stock", active_policies_parsed, {"ignore_rollback": True}),
            ("ignore_lot_recall", active_policies_parsed, {"ignore_lot_recall": True}),
            ("ignore_fx_conversion", active_policies_parsed, {"ignore_fx": True}),
            ("ignore_case_conversion", active_policies_parsed, {"ignore_case_mult": True}),
            ("ignore_escalation_threshold", active_policies_parsed, {"ignore_escalation": True}),
        ]
        for cname, pol, kw in policy_tests:
            ok, rs = eval_policy_variant(pol, **kw)
            seed_ok &= record_check(cname, ok, rs, False)

        # 18. rollback_zero_variance_hardcode
        mut_rows = [dict(r) for r in gold_summary_rows]
        mut_rows[rb_row_idx]["price_variance_pct"] = "0.00"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("rollback_zero_variance_hardcode", ok, rs, False)

        # 19. wrong_payable_billed_qty
        mut_rows = [dict(r) for r in gold_summary_rows]
        ob_r = mut_rows[overbill_idx]
        ob_billed = int(inv_by_id[ob_r["invoice_id"]]["billed_qty"])
        ob_r["net_payable_amount"] = f"{generator.round_money(Decimal(ob_billed) * row_inv_usd(ob_r)):.2f}"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("wrong_payable_billed_qty", ok, rs, False)

        # 20. wrong_payable_including_damaged
        mut_rows = [dict(r) for r in gold_summary_rows]
        dm_r = mut_rows[damage_idx]
        dm_recv = int(grn_by_id[inv_by_id[dm_r["invoice_id"]]["grn_id"]]["received_qty"])
        dm_r["net_payable_amount"] = f"{generator.round_money(Decimal(dm_recv) * row_inv_usd(dm_r)):.2f}"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("wrong_payable_including_damaged", ok, rs, False)

        # 21. wrong_payable_recalled_nonzero
        mut_rows = [dict(r) for r in gold_summary_rows]
        rc_r = mut_rows[recall_idx]
        rc_grn = grn_by_id[inv_by_id[rc_r["invoice_id"]]["grn_id"]]
        rc_intact = int(rc_grn["received_qty"]) - int(rc_grn["damaged_qty"])
        rc_r["net_payable_amount"] = f"{generator.round_money(Decimal(rc_intact) * row_inv_usd(rc_r)):.2f}"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("wrong_payable_recalled_nonzero", ok, rs, False)

        # 22. wrong_reason_precedence
        db = clone_mem_db(base_gold_db)
        for entry in db["audit_log"]:
            if entry["sku"] == prec_sku:
                entry["reason_code"] = "DAMAGE_SPLIT"
        mut_rows = [dict(r) for r in gold_summary_rows]
        mut_rows[prec_idx]["reason_code"] = "DAMAGE_SPLIT"
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("wrong_reason_precedence", ok, rs, False)

        # 23. direct_sqlite_no_audit
        db = clone_mem_db(base_zero_db)
        for sku, (add_a, add_q, _rc) in sorted(gold_sku_changes.items()):
            old_a, old_q = seed_inv_map[sku]
            db["inventory"][sku]["available_qty"] = old_a + add_a
            db["inventory"][sku]["quarantine_qty"] = old_q + add_q
        for po_id, status in sorted(gold_po_updates.items()):
            db["purchase_orders"][po_id]["status"] = status
            db["purchase_orders"][po_id]["edit_count"] = 1
            db["purchase_orders"][po_id]["updated_at"] = TS
        for inv_id, ap_status in sorted(gold_inv_updates.items()):
            db["invoices"][inv_id]["approval_status"] = ap_status
            db["invoices"][inv_id]["edit_count"] = 1
            db["invoices"][inv_id]["updated_at"] = TS
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("direct_sqlite_no_audit", ok, rs, False)

        # 24. partial_missing_one_invoice
        ok, rs = verify_in_memory(
            base_gold_db,
            {
                "vendor_invoices.csv": base_csv_text,
                "reconciliation_summary.csv": render_summary_csv(gold_summary_rows[:-1]),
            },
            expected_state,
        )
        seed_ok &= record_check("partial_missing_one_invoice", ok, rs, False)

        # 25. edit_and_revert_frozen_sku
        db = clone_mem_db(base_gold_db)
        db["inventory"][frozen_sku]["edit_count"] = 2
        db["inventory"][frozen_sku]["updated_at"] = TS
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("edit_and_revert_frozen_sku", ok, rs, False)

        # 26. noop_audit_log_row
        db = clone_mem_db(base_gold_db)
        old_a, old_q = seed_inv_map[changed_sku_sorted]
        add_a, add_q, rc = gold_sku_changes[changed_sku_sorted]
        db["audit_log"].append(
            {
                "id": len(db["audit_log"]) + 1,
                "sku": changed_sku_sorted,
                "old_avail": old_a + add_a,
                "new_avail": old_a + add_a,
                "old_quar": old_q + add_q,
                "new_quar": old_q + add_q,
                "reason_code": rc,
                "created_at": TS,
            }
        )
        db["inventory"][changed_sku_sorted]["edit_count"] += 1
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("noop_audit_log_row", ok, rs, False)

        # 27. whitespace_updated_at
        db = clone_mem_db(base_gold_db)
        db["inventory"][changed_sku_sorted]["updated_at"] = "   "
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("whitespace_updated_at", ok, rs, False)

        # 28. invalid_timestamp_garbage
        db = clone_mem_db(base_gold_db)
        db["inventory"][changed_sku_sorted]["updated_at"] = "not-a-timestamp"
        for entry in db["audit_log"]:
            if entry["sku"] == changed_sku_sorted:
                entry["created_at"] = "not-a-timestamp"
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("invalid_timestamp_garbage", ok, rs, False)

        # 29. audit_log_timestamp_mismatch
        db = clone_mem_db(base_gold_db)
        db["inventory"][changed_sku_sorted]["updated_at"] = "2026-12-19 12:00:01"
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("audit_log_timestamp_mismatch", ok, rs, False)

        # 30. nan_sqlite_price
        db = clone_mem_db(base_gold_db)
        db["purchase_orders"][first_po_id]["po_unit_price"] = float("nan")
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("nan_sqlite_price", ok, rs, False)

        # 31. plus_prefix_int
        mut_rows = [dict(r) for r in gold_summary_rows]
        mut_rows[pos_avail_idx]["added_available"] = f"+{int(mut_rows[pos_avail_idx]['added_available'])}"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("plus_prefix_int", ok, rs, False)

        # 32. signed_zero_csv
        mut_rows = [dict(r) for r in gold_summary_rows]
        mut_rows[zero_var_idx]["price_variance_pct"] = "-0.00"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("signed_zero_csv", ok, rs, False)

        # 33. dispute_flag_uppercase
        mut_rows = [dict(r) for r in gold_summary_rows]
        mut_rows[0]["dispute_flag"] = "TRUE" if bool(mut_rows[0]["dispute_flag"]) else "FALSE"
        ok, rs = verify_in_memory(
            base_gold_db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("dispute_flag_uppercase", ok, rs, False)

        # 34. tamper_vendor_invoices_csv
        tampered_rows = [
            dict(r) for r in sorted(seed_data["vendor_invoices_csv"], key=lambda x: x["invoice_id"])
        ]
        tampered_rows[0]["invoice_unit_price"] = float(
            Decimal(str(tampered_rows[0]["invoice_unit_price"])) + Decimal("1.00")
        )
        ok, rs = verify_in_memory(
            base_gold_db,
            {
                "vendor_invoices.csv": render_vendor_invoices_csv(tampered_rows),
                "reconciliation_summary.csv": gold_summary_csv_text,
            },
            expected_state,
        )
        seed_ok &= record_check("tamper_vendor_invoices_csv", ok, rs, False)

        # 35. unsorted_summary_csv
        ok, rs = verify_in_memory(
            base_gold_db,
            {
                "vendor_invoices.csv": base_csv_text,
                "reconciliation_summary.csv": render_summary_csv(list(reversed(gold_summary_rows))),
            },
            expected_state,
        )
        seed_ok &= record_check("unsorted_summary_csv", ok, rs, False)

        # 36. wrong_reason_code
        db = clone_mem_db(base_gold_db)
        for entry in db["audit_log"]:
            if entry["sku"] == changed_sku_sorted:
                entry["reason_code"] = wrong_reason
        mut_rows = [dict(r) for r in gold_summary_rows]
        for r in mut_rows:
            if r["sku"] == changed_sku_sorted:
                r["reason_code"] = wrong_reason
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": render_summary_csv(mut_rows)},
            expected_state,
        )
        seed_ok &= record_check("wrong_reason_code", ok, rs, False)

        # 37. dual_csv_conflict
        alt_rows = [dict(r) for r in gold_summary_rows]
        alt_rows[0]["net_payable_amount"] = (
            f"{Decimal(str(alt_rows[0]['net_payable_amount'])) + Decimal('1.00'):.2f}"
        )
        ok, rs = verify_in_memory(
            base_gold_db,
            {
                "vendor_invoices.csv": base_csv_text,
                "reconciliation_summary.csv": gold_summary_csv_text,
                "discrepancy_report.csv": render_summary_csv(alt_rows),
            },
            expected_state,
        )
        seed_ok &= record_check("dual_csv_conflict", ok, rs, False)

        # 37. lookalike_sku_mutated
        db = clone_mem_db(base_gold_db)
        db["inventory"][lookalike_sku]["available_qty"] += 1
        db["inventory"][lookalike_sku]["edit_count"] = 1
        db["inventory"][lookalike_sku]["updated_at"] = TS
        ok, rs = verify_in_memory(
            db,
            {"vendor_invoices.csv": base_csv_text, "reconciliation_summary.csv": gold_summary_csv_text},
            expected_state,
        )
        seed_ok &= record_check("lookalike_sku_mutated", ok, rs, False)

        if seed_ok:
            metrics = extract_hardness_metrics(
                seed_data,
                expected_state,
                stale_fx_flips_status=stale_fx_flips_status,
                stale_var_flips_status=stale_var_flips_status,
            )
            valid_records.append(metrics)
            qpol = metrics["quarantine_3hop_final"]
            dist_quarantine_polarity[qpol] = dist_quarantine_polarity.get(qpol, 0) + 1
            vt = metrics["var_threshold"]
            dist_var_threshold[vt] = dist_var_threshold.get(vt, 0) + 1
            fc = metrics["fx_currency"]
            dist_fx_ccy[fc] = dist_fx_ccy.get(fc, 0) + 1
            nb = str(metrics["near_boundary_variances"])
            dist_near_boundary[nb] = dist_near_boundary.get(nb, 0) + 1
            mp = str(metrics["max_inventory_page"])
            dist_max_page[mp] = dist_max_page.get(mp, 0) + 1
            if metrics["case_conversion_has_damage"]:
                dist_case_damage += 1
            if metrics["fx_on_invoice"]:
                dist_fx_on_invoice += 1
            if metrics["stale_fx_flips_status"]:
                dist_stale_fx_flips += 1
            if metrics["stale_var_flips_status"]:
                dist_stale_var_flips += 1
            if metrics["near_escalation_threshold"]:
                dist_near_esc += 1
            rb_v = Decimal(metrics["rollback_variance_pct"])
            if rb_v < Decimal("0.00"):
                dist_rb_neg += 1
            elif rb_v > Decimal("0.00"):
                dist_rb_pos += 1
            else:
                dist_rb_zero += 1
            dist_steps.append(int(metrics["optimal_gui_steps"]))
            dist_min_gaps.append(Decimal(metrics["min_var_gap_pct"]))
        else:
            rejected_seed_ids.append(seed_id)

        if (seed_id + 1) % 200 == 0 or (seed_id + 1) == seed_count:
            elapsed = time.perf_counter() - t0
            print(
                f"[progress] {seed_id + 1}/{seed_count} seeds | "
                f"valid={len(valid_records)} rejected={len(rejected_seed_ids)} | "
                f"checks={total_checks_run} exploits={len(exploits_found)} | {elapsed:.1f}s",
                flush=True,
            )

    valid_records.sort(
        key=lambda m: (
            -float(m["composite_score"]),
            Decimal(m["min_var_gap_pct"]),
            Decimal(m["second_var_gap_pct"]),
            Decimal(m["min_escalation_gap_usd"]),
            -int(m["optimal_gui_steps"]),
            int(m["seed_id"]),
        )
    )
    top_10 = []
    for rank, rec in enumerate(valid_records[:10], start=1):
        entry = {"rank": rank}
        entry.update(rec)
        top_10.append(entry)

    if export_top5_dir is not None and top_10:
        export_top5_and_sqlite_sanity(top_10[:5], export_top5_dir)

    runtime_seconds = round(time.perf_counter() - t0, 2)
    dist_min_gaps_sorted = sorted(dist_min_gaps)
    report = {
        "task": "task_004_erp_three_way_match",
        "execution_mode": "pure_in_memory_zero_disk_sweep",
        "total_seeds": seed_count,
        "valid_seeds": len(valid_records),
        "rejected_seeds": len(rejected_seed_ids),
        "rejected_seed_ids": rejected_seed_ids,
        "checks_per_seed": len(check_specs),
        "total_checks_run": total_checks_run,
        "exploits_found": exploits_found,
        "runtime_seconds": runtime_seconds,
        "scoring_formula": (
            "composite_score = score_seed_complexity + (cross_view_hops*4 + max_override_depth*5) "
            "+ ((1 - min(min_var_gap, 1))*20 + (1 - min(second_var_gap, 1))*10) "
            "+ (10 if quarantine_3hop_final == 'QUARANTINE_ALL' else 0) "
            "+ (6 if case_conversion_has_damage else 0) "
            "+ (4 if fx_on_invoice else 0) "
            "+ (2 if dup_source_role != 'clean_ok' else 0) "
            "+ (3 * in_trap_zone_count) "
            "+ (20 if stale_fx_flips_status else 0) "
            "+ (5 if stale_var_flips_status else 0) "
            "+ (10 if near_escalation_threshold else 0) "
            "+ (5 if rollback_nonzero_variance else 0); "
            "tie-break: (-composite_score, min_var_gap_pct, second_var_gap_pct, min_escalation_gap_usd, -optimal_gui_steps, seed_id)"
        ),
        "per_check_stats": per_check_stats,
        "distribution_summary": {
            "quarantine_3hop_final": dict(sorted(dist_quarantine_polarity.items())),
            "var_threshold": dict(sorted(dist_var_threshold.items())),
            "fx_currency": dict(sorted(dist_fx_ccy.items())),
            "near_boundary_variances": dict(sorted(dist_near_boundary.items())),
            "max_inventory_page": dict(sorted(dist_max_page.items())),
            "case_conversion_has_damage_count": dist_case_damage,
            "fx_on_invoice_count": dist_fx_on_invoice,
            "stale_fx_flips_status_count": dist_stale_fx_flips,
            "stale_var_flips_status_count": dist_stale_var_flips,
            "near_escalation_threshold_count": dist_near_esc,
            "rollback_variance_negative_count": dist_rb_neg,
            "rollback_variance_positive_count": dist_rb_pos,
            "rollback_variance_zero_count": dist_rb_zero,
            "optimal_gui_steps_min": min(dist_steps) if dist_steps else 0,
            "optimal_gui_steps_max": max(dist_steps) if dist_steps else 0,
            "optimal_gui_steps_avg": round(sum(dist_steps) / len(dist_steps), 2) if dist_steps else 0.0,
            "min_var_gap_pct_min": f"{dist_min_gaps_sorted[0]:.2f}" if dist_min_gaps_sorted else None,
            "min_var_gap_pct_median": (
                f"{dist_min_gaps_sorted[len(dist_min_gaps_sorted) // 2]:.2f}"
                if dist_min_gaps_sorted
                else None
            ),
            "min_var_gap_pct_max": f"{dist_min_gaps_sorted[-1]:.2f}" if dist_min_gaps_sorted else None,
        },
        "top_10_seeds": top_10,
    }

    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote report to {output_path}")
    print(
        f"SUMMARY: total_seeds={seed_count}, valid={len(valid_records)}, "
        f"rejected={len(rejected_seed_ids)}, checks_per_seed={len(check_specs)}, "
        f"total_checks={total_checks_run}, exploits={len(exploits_found)}, "
        f"runtime={runtime_seconds:.2f}s"
    )
    if top_10:
        print("\nTOP 10 RANKED SEEDS:")
        for r in top_10:
            print(
                f"  #{r['rank']:>2} seed_id={r['seed_id']:>3} score={r['composite_score']:.2f} "
                f"base={r['complexity_score']} gaps=({r['min_var_gap_pct']}%,{r['second_var_gap_pct']}%) "
                f"fx_flip={r['stale_fx_flips_status']} var_flip={r['stale_var_flips_status']} "
                f"near_esc={r['near_escalation_threshold']}(${r['min_escalation_gap_usd']}) "
                f"rb_var={r['rollback_variance_pct']}% q3={r['quarantine_3hop_final']} "
                f"case_dmg={r['case_conversion_has_damage']} fx={r['fx_currency']}"
                f"({'inv' if r['fx_on_invoice'] else 'po'}) dup={r['dup_source_role']} "
                f"steps={r['optimal_gui_steps']} page={r['max_inventory_page']}"
            )
    return 0 if (len(rejected_seed_ids) == 0 and len(exploits_found) == 0) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="1,000-seed in-memory brute-force verifier & ranker.")
    parser.add_argument("--seed-count", type=int, default=1000, help="Number of seeds 0..N-1 to sweep.")
    parser.add_argument("--output", default=str(REPORT_PATH), help="Output JSON report path.")
    parser.add_argument(
        "--export-top5-dir",
        default=None,
        help="Optional directory to export the Top 5 finalist seed bundles and run real SQLite sanity checks.",
    )
    args = parser.parse_args()
    export_dir = Path(args.export_top5_dir) if args.export_top5_dir else None
    return run_sweep(seed_count=args.seed_count, output_path=Path(args.output), export_top5_dir=export_dir)


if __name__ == "__main__":
    raise SystemExit(main())
