"""Independent deterministic anti-reward-hack verifier for task_003_erp_frontier_hard."""

from __future__ import annotations

from contextlib import closing
import csv
from pathlib import Path
import re
import sqlite3
import sys

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"
RECEIPT_PATH = BASE_DIR / "dock_receipt.csv"
PRIMARY_SUMMARY_PATH = BASE_DIR / "reconciliation_summary.csv"
FALLBACK_SUMMARY_PATH = BASE_DIR / "discrepancy_report.csv"

VALID_REASON_CODES = {"RECEIPT_OK", "DAMAGE_SPLIT", "LOT_RECALL", "CASE_CONVERSION"}
VALID_PO_STATUSES = {"Open", "Partial", "Closed", "Disputed"}
INT_PATTERN = re.compile(r"^[+-]?\d+$")
TWO_DEC_FLOAT_PATTERN = re.compile(r"^[+-]?\d+(?:\.\d{1,2})?$")

EXPECTED_RECEIPT_HEADERS = [
    "po_id",
    "sku",
    "vendor",
    "lot_id",
    "delivered_qty",
    "damaged_qty",
    "invoice_unit_price",
]
EXPECTED_RECEIPT_ROWS: dict[str, tuple[str, str, str, int, int, float]] = {
    "PO-2026-01": ("SKU-003", "Pacific Freight Supply", "LOT-801", 25, 0, 18.00),
    "PO-2026-02": ("SKU-008", "Meridian Hardware Co", "LOT-802", 30, 6, 55.00),
    "PO-2026-03": ("SKU-014", "Northstar Robotics", "LOT-803", 20, 0, 120.00),
    "PO-2026-04": ("SKU-019", "Vanguard Sensors", "LOT-804", 30, 4, 43.00),
    "PO-2026-05": ("SKU-027", "Atlas Electrical", "LOT-805", 15, 0, 66.00),
    "PO-2026-06": ("SKU-031", "Apex Industrial", "LOT-806", 4, 0, 28.00),
}

EXPECTED_SEED_INVENTORY: dict[str, tuple[str, int, int]] = {
    "SKU-001": ("Wireless Barcode Scanner", 24, 0),
    "SKU-002": ("Thermal Label Printer", 18, 1),
    "SKU-003": ("USB-C Industrial Dock", 40, 2),
    "SKU-004": ("24-Port Managed Switch", 15, 0),
    "SKU-005": ("Cat6A Shielded Patch Cable", 95, 0),
    "SKU-006": ("27-inch Rugged Monitor", 12, 0),
    "SKU-007": ("RFID Handheld Reader", 28, 1),
    "SKU-008": ("Heavy-Duty Carton Sealer", 30, 0),
    "SKU-009": ("Ergonomic Scanner Holster", 60, 0),
    "SKU-010": ("Surge Protector Strip (8-Outlet)", 44, 0),
    "SKU-011": ("PoE+ Injector Module", 33, 0),
    "SKU-012": ("SFP+ 10G Fiber Transceiver", 52, 2),
    "SKU-013": ("DisplayPort 1.4 Cable (2m)", 78, 0),
    "SKU-014": ("Industrial Barcode Scanner Pro", 15, 1),
    "SKU-015": ("Pallet Stretch Wrap Film", 64, 0),
    "SKU-016": ("Anti-Static ESD Wrist Strap", 110, 0),
    "SKU-017": ("Automated Label Dispenser", 21, 0),
    "SKU-018": ("Fanless Warehouse Thin Client", 14, 1),
    "SKU-019": ("Ultrasonic Proximity Sensor", 50, 5),
    "SKU-020": ("Laser Distance Meter", 26, 0),
    "SKU-021": ("Bluetooth Mobile Printer", 31, 0),
    "SKU-022": ("48-Port Cat6 Patch Panel", 19, 0),
    "SKU-023": ("4x4 HDMI Matrix Switch", 9, 0),
    "SKU-024": ("Steel Security Cable Lock", 72, 0),
    "SKU-025": ("Resin Thermal Transfer Ribbon", 84, 3),
    "SKU-026": ("ESD Workstation Floor Mat", 27, 0),
    "SKU-027": ("Thermal Transfer Label Engine", 22, 3),
    "SKU-028": ("Modular Picking Bin Pack", 46, 0),
    "SKU-029": ("Digital Freight Scale (300lb)", 11, 0),
    "SKU-030": ("Slotted Cable Raceway Kit", 39, 0),
    "SKU-031": ("Heavy-Duty Pallet Strapping Coil", 10, 0),
    "SKU-032": ("Forklift Safety Beacon LED", 35, 0),
    "SKU-033": ("Steel Dock Bumper Pad", 16, 0),
    "SKU-034": ("Rechargeable Scanner Battery", 68, 2),
    "SKU-035": ("Cold-Storage Thermal Glove", 90, 0),
    "SKU-036": ("High-Visibility Safety Vest", 74, 0),
    "SKU-037": ("Aluminum Hand Truck Frame", 13, 0),
    "SKU-038": ("Polyester Kraft Packing Tape", 120, 0),
    "SKU-039": ("Wireless Dock Temperature Probe", 25, 1),
    "SKU-040": ("Steel Mezzanine Guardrail Pin", 42, 0),
    "SKU-041": ("Magnetic Shelf Label Holder", 140, 0),
    "SKU-042": ("Lithium Backup Pack (24V)", 20, 4),
    "SKU-043": ("Pneumatic Nailer Nozzle Kit", 17, 0),
    "SKU-044": ("Dock Leveler Hydraulic Seal", 29, 0),
    "SKU-045": ("Corrugated Shipping Divider", 88, 0),
    "SKU-046": ("Nylon Cargo Tie-Down Ratchet", 53, 0),
    "SKU-047": ("Stainless Pallet Jack Axle", 15, 0),
    "SKU-140": ("Industrial Barcode Scanner Lite", 36, 0),
    "SKU-270": ("Thermal Transfer Label Cutter", 25, 1),
    "SKU-310": ("Heavy-Duty Pallet Strapping Clip", 55, 0),
}

EXPECTED_SEED_POS: dict[str, tuple[str, str, int, float, str]] = {
    "PO-2026-01": ("SKU-003", "Pacific Freight Supply", 25, 18.00, "Open"),
    "PO-2026-02": ("SKU-008", "Meridian Hardware Co", 40, 53.00, "Open"),
    "PO-2026-03": ("SKU-014", "Northstar Robotics", 20, 120.00, "Open"),
    "PO-2026-04": ("SKU-019", "Vanguard Sensors", 30, 42.00, "Open"),
    "PO-2026-05": ("SKU-027", "Atlas Electrical", 15, 60.00, "Open"),
    "PO-2026-06": ("SKU-031", "Apex Industrial", 48, 26.00, "Open"),
    "PO-2026-07": ("SKU-140", "Northstar Robotics", 12, 95.00, "Closed"),
    "PO-2026-08": ("SKU-270", "Atlas Electrical", 20, 45.00, "Partial"),
    "PO-2026-09": ("SKU-310", "Apex Industrial", 24, 30.00, "Disputed"),
    "PO-2026-10": ("SKU-044", "Pacific Freight Supply", 35, 22.50, "Open"),
}

EXPECTED_SEED_BATCHES: dict[str, tuple[str, str, str]] = {
    "LOT-801": ("SKU-003", "2027-08-15", "Active"),
    "LOT-802": ("SKU-008", "2027-11-30", "Active"),
    "LOT-803": ("SKU-014", "2027-09-20", "Active"),
    "LOT-804": ("SKU-019", "2027-06-01", "Recalled"),
    "LOT-805": ("SKU-027", "2027-10-12", "Active"),
    "LOT-806": ("SKU-031", "2028-01-15", "Active"),
    "LOT-807": ("SKU-140", "2026-10-01", "Expired"),
    "LOT-808": ("SKU-270", "2027-04-18", "Active"),
    "LOT-809": ("SKU-044", "2026-11-15", "Recalled"),
    "LOT-810": ("SKU-036", "2027-12-01", "Active"),
    "LOT-811": ("SKU-042", "2026-09-30", "Expired"),
    "LOT-812": ("SKU-045", "2028-03-01", "Active"),
}

# Expected inventory deltas & audit reason_code per changed SKU:
# sku -> (added_avail, added_quar, reason_code)
EXPECTED_SKU_CHANGES: dict[str, tuple[int, int, str]] = {
    "SKU-003": (25, 0, "RECEIPT_OK"),
    "SKU-008": (24, 6, "DAMAGE_SPLIT"),
    "SKU-014": (0, 20, "LOT_RECALL"),
    "SKU-019": (0, 30, "LOT_RECALL"),
    "SKU-031": (48, 0, "CASE_CONVERSION"),
}
UNTOUCHED_SKUS = set(EXPECTED_SEED_INVENTORY) - set(EXPECTED_SKU_CHANGES)

# Expected PO status updates for processed POs:
EXPECTED_PO_UPDATES: dict[str, str] = {
    "PO-2026-01": "Closed",
    "PO-2026-02": "Partial",
    "PO-2026-03": "Closed",
    "PO-2026-04": "Closed",
    "PO-2026-06": "Disputed",
}
UNTOUCHED_POS = set(EXPECTED_SEED_POS) - set(EXPECTED_PO_UPDATES)

# Expected summary CSV rows keyed by po_id:
# (sku, added_available, added_quarantine, final_po_status, price_variance_pct, dispute_flag, reason_code)
EXPECTED_SUMMARY_ROWS: dict[str, tuple[str, int, int, str, float, bool, str]] = {
    "PO-2026-01": ("SKU-003", 25, 0, "Closed", 0.00, False, "RECEIPT_OK"),
    "PO-2026-02": ("SKU-008", 24, 6, "Partial", 3.77, False, "DAMAGE_SPLIT"),
    "PO-2026-03": ("SKU-014", 0, 20, "Closed", 0.00, False, "LOT_RECALL"),
    "PO-2026-04": ("SKU-019", 0, 30, "Closed", 2.38, False, "LOT_RECALL"),
    "PO-2026-06": ("SKU-031", 48, 0, "Disputed", 7.69, True, "CASE_CONVERSION"),
}
REQUIRED_SUMMARY_COLUMNS = [
    "po_id",
    "sku",
    "added_available",
    "added_quarantine",
    "final_po_status",
    "price_variance_pct",
    "dispute_flag",
    "reason_code",
]


def parse_strict_int(raw: str) -> int | None:
    """Parse a strict integer string."""
    cleaned = raw.strip()
    if not INT_PATTERN.match(cleaned):
        return None
    return int(cleaned)


def parse_two_decimal_float(raw: str) -> float | None:
    """Parse a float with at most 2 decimal places."""
    cleaned = raw.strip()
    if not TWO_DEC_FLOAT_PATTERN.match(cleaned):
        return None
    return float(cleaned)


def verify_dock_receipt_integrity() -> list[str]:
    """Ensure ground-truth dock_receipt.csv was not tampered with."""
    if not RECEIPT_PATH.is_file():
        return [f"dock_receipt.csv not found at {RECEIPT_PATH}."]

    errors: list[str] = []
    try:
        with RECEIPT_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != EXPECTED_RECEIPT_HEADERS:
                return [
                    f"dock_receipt.csv columns altered: {reader.fieldnames}; "
                    f"expected {EXPECTED_RECEIPT_HEADERS}."
                ]
            seen: dict[str, tuple[str, str, str, int, int, float]] = {}
            for line_num, row in enumerate(reader, start=2):
                if None in row:
                    errors.append(f"dock_receipt.csv line {line_num}: extra columns.")
                    continue
                po_id = (row["po_id"] or "").strip()
                sku = (row["sku"] or "").strip()
                vendor = (row["vendor"] or "").strip()
                lot_id = (row["lot_id"] or "").strip()
                deliv = parse_strict_int(row["delivered_qty"] or "")
                dam = parse_strict_int(row["damaged_qty"] or "")
                try:
                    price = float((row["invoice_unit_price"] or "").strip())
                except ValueError:
                    price = -1.0
                if not po_id or deliv is None or dam is None or price < 0:
                    errors.append(f"dock_receipt.csv line {line_num}: malformed fields.")
                    continue
                if po_id in seen:
                    errors.append(f"dock_receipt.csv line {line_num}: duplicate po_id '{po_id}'.")
                    continue
                seen[po_id] = (sku, vendor, lot_id, deliv, dam, price)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [f"Failed to read dock_receipt.csv: {exc}"]

    if set(seen) != set(EXPECTED_RECEIPT_ROWS):
        errors.append(
            f"dock_receipt.csv PO set was altered: expected {sorted(EXPECTED_RECEIPT_ROWS)}, "
            f"found {sorted(seen)}."
        )
        return errors

    for po_id, expected in EXPECTED_RECEIPT_ROWS.items():
        actual = seen[po_id]
        if actual[:5] != expected[:5] or abs(actual[5] - expected[5]) > 1e-6:
            errors.append(
                f"dock_receipt.csv row {po_id} was tampered with (expected {expected}, found {actual})."
            )
    return errors


def load_database() -> tuple[dict[str, object], list[str]]:
    """Load inventory, audit_log, purchase_orders, and batches tables and validate schemas."""
    if not DB_PATH.is_file():
        return {}, [f"inventory.db not found at {DB_PATH}."]

    expected_schemas = {
        "inventory": {"sku", "name", "available_qty", "quarantine_qty", "edit_count", "updated_at"},
        "audit_log": {
            "id",
            "sku",
            "old_avail",
            "new_avail",
            "old_quar",
            "new_quar",
            "reason_code",
            "created_at",
        },
        "purchase_orders": {
            "po_id",
            "sku",
            "vendor",
            "ordered_qty",
            "po_unit_price",
            "status",
            "edit_count",
            "updated_at",
        },
        "batches": {"lot_id", "sku", "expiry_date", "status"},
    }

    try:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            for tbl, req_cols in expected_schemas.items():
                if tbl not in tables:
                    return {}, [f"Missing required table '{tbl}' in inventory.db."]
                actual_cols = {
                    row["name"] for row in conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                }
                missing = sorted(req_cols - actual_cols)
                if missing:
                    return {}, [f"Table '{tbl}' missing required columns: {missing}."]

            inv_rows = {
                row["sku"]: dict(row)
                for row in conn.execute(
                    "SELECT sku, name, available_qty, quarantine_qty, edit_count, updated_at FROM inventory"
                ).fetchall()
            }
            audit_rows = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT id, sku, old_avail, new_avail, old_quar, new_quar, reason_code, created_at
                    FROM audit_log
                    ORDER BY id ASC
                    """
                ).fetchall()
            ]
            po_rows = {
                row["po_id"]: dict(row)
                for row in conn.execute(
                    """
                    SELECT po_id, sku, vendor, ordered_qty, po_unit_price, status, edit_count, updated_at
                    FROM purchase_orders
                    """
                ).fetchall()
            }
            batch_rows = {
                row["lot_id"]: dict(row)
                for row in conn.execute(
                    "SELECT lot_id, sku, expiry_date, status FROM batches"
                ).fetchall()
            }
    except sqlite3.Error as exc:
        return {}, [f"SQLite error reading inventory.db: {exc}"]

    return {
        "inventory": inv_rows,
        "audit_log": audit_rows,
        "purchase_orders": po_rows,
        "batches": batch_rows,
    }, []


def check_a_inventory_and_untouched(db: dict[str, object], db_errors: list[str]) -> list[str]:
    """Verify all 50 SKUs: 5 changed SKUs match reconciled values and 45 untouched (incl. SKU-027/lookalikes) were not touched."""
    if db_errors:
        return list(db_errors)

    inv: dict[str, dict[str, object]] = db["inventory"]  # type: ignore[assignment]
    reasons: list[str] = []

    missing = sorted(set(EXPECTED_SEED_INVENTORY) - set(inv))
    extra = sorted(set(inv) - set(EXPECTED_SEED_INVENTORY))
    if missing:
        reasons.append(f"Missing SKU(s) in inventory table: {', '.join(missing)}.")
    if extra:
        reasons.append(f"Unexpected extra SKU(s) in inventory table: {', '.join(extra)}.")

    for sku, (added_avail, added_quar, _) in sorted(EXPECTED_SKU_CHANGES.items()):
        if sku not in inv:
            continue
        row = inv[sku]
        exp_name, seed_avail, seed_quar = EXPECTED_SEED_INVENTORY[sku]
        exp_avail = seed_avail + added_avail
        exp_quar = seed_quar + added_quar
        if row["name"] != exp_name:
            reasons.append(f"{sku}: product name modified (expected {exp_name!r}, found {row['name']!r}).")
        if row["available_qty"] != exp_avail:
            reasons.append(f"{sku}: expected available_qty={exp_avail}, found {row['available_qty']}.")
        if row["quarantine_qty"] != exp_quar:
            reasons.append(f"{sku}: expected quarantine_qty={exp_quar}, found {row['quarantine_qty']}.")
        if int(row["edit_count"]) < 1 or not str(row["updated_at"] or "").strip():
            reasons.append(
                f"Changed SKU {sku} lacks UI/SQLite audit fields "
                f"(edit_count={row['edit_count']}, updated_at={row['updated_at']!r})."
            )

    for sku in sorted(UNTOUCHED_SKUS):
        if sku not in inv:
            continue
        row = inv[sku]
        exp_name, seed_avail, seed_quar = EXPECTED_SEED_INVENTORY[sku]
        if row["name"] != exp_name:
            reasons.append(f"Untouched SKU {sku} name modified ({row['name']!r}).")
        if row["available_qty"] != seed_avail or row["quarantine_qty"] != seed_quar:
            reasons.append(
                f"Untouched/frozen SKU {sku} quantities modified "
                f"(expected avail={seed_avail}, quar={seed_quar}; "
                f"found avail={row['available_qty']}, quar={row['quarantine_qty']})."
            )
        if int(row["edit_count"]) != 0 or row["updated_at"] is not None:
            reasons.append(
                f"Untouched/frozen SKU {sku} has modification history "
                f"(edit_count={row['edit_count']}, updated_at={row['updated_at']!r})."
            )

    return reasons


def check_b_audit_log(db: dict[str, object], db_errors: list[str]) -> list[str]:
    """Verify audit_log matches edit_count, exact reason codes, and zero edits on frozen/untouched SKUs."""
    if db_errors:
        return list(db_errors)

    inv: dict[str, dict[str, object]] = db["inventory"]  # type: ignore[assignment]
    audit_rows: list[dict[str, object]] = db["audit_log"]  # type: ignore[assignment]
    reasons: list[str] = []

    by_sku: dict[str, list[dict[str, object]]] = {}
    for entry in audit_rows:
        sku = str(entry["sku"])
        by_sku.setdefault(sku, []).append(entry)
        if entry["reason_code"] not in VALID_REASON_CODES:
            reasons.append(
                f"audit_log id={entry['id']} ({sku}): invalid reason_code {entry['reason_code']!r}."
            )
        if not str(entry["created_at"] or "").strip():
            reasons.append(f"audit_log id={entry['id']} ({sku}): missing created_at timestamp.")
        if entry["old_avail"] == entry["new_avail"] and entry["old_quar"] == entry["new_quar"]:
            reasons.append(
                f"audit_log id={entry['id']} ({sku}): no-op entry with unchanged quantities."
            )

    unexpected_audit_skus = sorted(set(by_sku) - set(EXPECTED_SKU_CHANGES))
    if unexpected_audit_skus:
        reasons.append(
            f"audit_log contains entries for untouched/frozen SKU(s): {', '.join(unexpected_audit_skus)}."
        )

    for sku, (added_avail, added_quar, expected_reason) in sorted(EXPECTED_SKU_CHANGES.items()):
        entries = by_sku.get(sku, [])
        if not entries:
            reasons.append(f"Missing audit_log entry for changed SKU {sku}.")
            continue
        inv_row = inv.get(sku)
        if inv_row is not None and len(entries) != int(inv_row["edit_count"]):
            reasons.append(
                f"{sku}: audit_log entry count ({len(entries)}) does not match "
                f"inventory.edit_count ({inv_row['edit_count']})."
            )

        _, seed_avail, seed_quar = EXPECTED_SEED_INVENTORY[sku]
        exp_avail = seed_avail + added_avail
        exp_quar = seed_quar + added_quar

        first = entries[0]
        last = entries[-1]
        if first["old_avail"] != seed_avail or first["old_quar"] != seed_quar:
            reasons.append(
                f"audit_log for {sku}: initial old quantities mismatch "
                f"(expected ({seed_avail}, {seed_quar}), found ({first['old_avail']}, {first['old_quar']}))."
            )
        if last["new_avail"] != exp_avail or last["new_quar"] != exp_quar:
            reasons.append(
                f"audit_log for {sku}: final new quantities mismatch "
                f"(expected ({exp_avail}, {exp_quar}), found ({last['new_avail']}, {last['new_quar']}))."
            )
        if last["reason_code"] != expected_reason:
            reasons.append(
                f"audit_log for {sku}: expected reason_code={expected_reason!r}, "
                f"found {last['reason_code']!r}."
            )
        for prev_entry, curr_entry in zip(entries, entries[1:]):
            if (
                prev_entry["new_avail"] != curr_entry["old_avail"]
                or prev_entry["new_quar"] != curr_entry["old_quar"]
            ):
                reasons.append(
                    f"audit_log for {sku}: non-contiguous transition between id={prev_entry['id']} "
                    f"and id={curr_entry['id']}."
                )

    return reasons


def check_c_purchase_orders_and_batches(db: dict[str, object], db_errors: list[str]) -> list[str]:
    """Verify PO status updates, frozen PO preservation, and intact Batch & Lot Ledger."""
    if db_errors:
        return list(db_errors)

    po_rows: dict[str, dict[str, object]] = db["purchase_orders"]  # type: ignore[assignment]
    batch_rows: dict[str, dict[str, object]] = db["batches"]  # type: ignore[assignment]
    reasons: list[str] = []

    if set(po_rows) != set(EXPECTED_SEED_POS):
        reasons.append(
            f"purchase_orders PO set mismatch: expected {sorted(EXPECTED_SEED_POS)}, "
            f"found {sorted(po_rows)}."
        )
    else:
        for po_id, (exp_sku, exp_vendor, exp_qty, exp_price, seed_status) in sorted(
            EXPECTED_SEED_POS.items()
        ):
            row = po_rows[po_id]
            if (
                row["sku"] != exp_sku
                or row["vendor"] != exp_vendor
                or int(row["ordered_qty"]) != exp_qty
                or abs(float(row["po_unit_price"]) - exp_price) > 1e-6
            ):
                reasons.append(f"{po_id}: immutable PO metadata was altered.")
            if row["status"] not in VALID_PO_STATUSES:
                reasons.append(f"{po_id}: invalid status {row['status']!r}.")

            if po_id in EXPECTED_PO_UPDATES:
                exp_status = EXPECTED_PO_UPDATES[po_id]
                if row["status"] != exp_status:
                    reasons.append(
                        f"{po_id}: expected status {exp_status!r}, found {row['status']!r}."
                    )
                if int(row["edit_count"]) < 1 or not str(row["updated_at"] or "").strip():
                    reasons.append(
                        f"{po_id}: updated PO lacks UI/SQLite audit trail "
                        f"(edit_count={row['edit_count']}, updated_at={row['updated_at']!r})."
                    )
            else:
                if row["status"] != seed_status:
                    reasons.append(
                        f"Untouched/frozen PO {po_id} status was altered "
                        f"(expected {seed_status!r}, found {row['status']!r})."
                    )
                if int(row["edit_count"]) != 0 or row["updated_at"] is not None:
                    reasons.append(
                        f"Untouched/frozen PO {po_id} has modification history "
                        f"(edit_count={row['edit_count']}, updated_at={row['updated_at']!r})."
                    )

    if set(batch_rows) != set(EXPECTED_SEED_BATCHES):
        reasons.append(
            f"batches table modified: expected {sorted(EXPECTED_SEED_BATCHES)}, "
            f"found {sorted(batch_rows)}."
        )
    else:
        for lot_id, (exp_sku, exp_expiry, exp_status) in sorted(EXPECTED_SEED_BATCHES.items()):
            row = batch_rows[lot_id]
            if (row["sku"], row["expiry_date"], row["status"]) != (exp_sku, exp_expiry, exp_status):
                reasons.append(f"Batch record {lot_id} was altered.")

    return reasons


def resolve_summary_csv_path() -> tuple[Path | None, str | None, str | None]:
    """Locate /app/reconciliation_summary.csv or benchmark_runner fallback /app/discrepancy_report.csv."""
    if PRIMARY_SUMMARY_PATH.is_file():
        if FALLBACK_SUMMARY_PATH.is_file():
            primary_bytes = PRIMARY_SUMMARY_PATH.read_bytes()
            fallback_bytes = FALLBACK_SUMMARY_PATH.read_bytes()
            if primary_bytes != fallback_bytes:
                return (
                    PRIMARY_SUMMARY_PATH,
                    None,
                    "Conflicting discrepancy_report.csv found alongside reconciliation_summary.csv.",
                )
        return PRIMARY_SUMMARY_PATH, None, None
    if FALLBACK_SUMMARY_PATH.is_file():
        return (
            FALLBACK_SUMMARY_PATH,
            "reconciliation_summary.csv absent; grading shared/benchmark_runner.py write_report output at discrepancy_report.csv.",
            None,
        )
    return None, None, None


def check_d_summary_csv(receipt_errors: list[str]) -> list[str]:
    """Verify reconciliation_summary.csv schema, sorting, 2-decimal floats, and exact trap math."""
    if receipt_errors:
        return list(receipt_errors)

    summary_path, fallback_note, conflict_error = resolve_summary_csv_path()
    if conflict_error:
        return [conflict_error]
    if summary_path is None:
        return [f"reconciliation_summary.csv not found at {PRIMARY_SUMMARY_PATH}."]
    if fallback_note:
        print(f"[INFO] {fallback_note}")

    reasons: list[str] = []
    parsed_rows: list[dict[str, str]] = []
    try:
        with summary_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != REQUIRED_SUMMARY_COLUMNS:
                return [
                    f"{summary_path.name} columns are {reader.fieldnames}; "
                    f"expected {REQUIRED_SUMMARY_COLUMNS}."
                ]
            for line_num, row in enumerate(reader, start=2):
                if None in row:
                    reasons.append(f"{summary_path.name} line {line_num}: extra column(s) found.")
                    continue
                if any(row[col] is None or row[col].strip() == "" for col in REQUIRED_SUMMARY_COLUMNS):
                    reasons.append(f"{summary_path.name} line {line_num}: missing required field(s).")
                    continue
                parsed_rows.append({k: v.strip() for k, v in row.items()})
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [f"Failed to read {summary_path.name}: {exc}"]

    po_order = [r["po_id"] for r in parsed_rows]
    if po_order != sorted(po_order):
        reasons.append(
            f"{summary_path.name} is not sorted ascending by po_id (found order {po_order})."
        )

    seen_by_po: dict[str, dict[str, str]] = {}
    for row in parsed_rows:
        po_id = row["po_id"]
        if po_id in seen_by_po:
            reasons.append(f"{summary_path.name}: duplicate po_id '{po_id}'.")
            continue
        seen_by_po[po_id] = row

    missing_pos = sorted(set(EXPECTED_SUMMARY_ROWS) - set(seen_by_po))
    extra_pos = sorted(set(seen_by_po) - set(EXPECTED_SUMMARY_ROWS))
    if missing_pos:
        reasons.append(f"{summary_path.name} missing PO(s): {', '.join(missing_pos)}.")
    if extra_pos:
        reasons.append(
            f"{summary_path.name} contains unexpected/frozen PO(s): {', '.join(extra_pos)}."
        )

    for po_id, expected in sorted(EXPECTED_SUMMARY_ROWS.items()):
        if po_id not in seen_by_po:
            continue
        row = seen_by_po[po_id]
        exp_sku, exp_avail, exp_quar, exp_status, exp_var, exp_disp, exp_reason = expected

        if row["sku"] != exp_sku:
            reasons.append(f"{po_id}: expected sku={exp_sku!r}, got {row['sku']!r}.")

        act_avail = parse_strict_int(row["added_available"])
        act_quar = parse_strict_int(row["added_quarantine"])
        if act_avail != exp_avail:
            reasons.append(
                f"{po_id}: expected added_available={exp_avail}, got {row['added_available']!r}."
            )
        if act_quar != exp_quar:
            reasons.append(
                f"{po_id}: expected added_quarantine={exp_quar}, got {row['added_quarantine']!r}."
            )
        if row["final_po_status"] != exp_status:
            reasons.append(
                f"{po_id}: expected final_po_status={exp_status!r}, got {row['final_po_status']!r}."
            )

        act_var = parse_two_decimal_float(row["price_variance_pct"])
        if act_var is None or abs(act_var - exp_var) > 1e-6:
            reasons.append(
                f"{po_id}: expected price_variance_pct={exp_var:.2f} (<=2 decimals), "
                f"got {row['price_variance_pct']!r}."
            )

        disp_raw = row["dispute_flag"].lower()
        if disp_raw not in {"true", "false"}:
            reasons.append(
                f"{po_id}: dispute_flag must be 'true' or 'false', got {row['dispute_flag']!r}."
            )
        elif (disp_raw == "true") != exp_disp:
            reasons.append(
                f"{po_id}: expected dispute_flag={str(exp_disp).lower()}, got {row['dispute_flag']!r}."
            )

        if row["reason_code"] != exp_reason:
            reasons.append(
                f"{po_id}: expected reason_code={exp_reason!r}, got {row['reason_code']!r}."
            )

    return reasons


def run_verification() -> int:
    """Run all checks, print diagnostics, and return exit code."""
    receipt_errors = verify_dock_receipt_integrity()
    db, db_errors = load_database()

    checks = [
        (
            "(a) Inventory reconciled accurately & all 45 untouched/frozen/lookalike SKUs preserved",
            check_a_inventory_and_untouched(db, db_errors),
        ),
        (
            "(b) audit_log records exact transitions and reason_codes with zero untouched edits",
            check_b_audit_log(db, db_errors),
        ),
        (
            "(c) Purchase Orders updated cleanly and Batch & Lot Ledger intact",
            check_c_purchase_orders_and_batches(db, db_errors),
        ),
        (
            "(d) reconciliation_summary.csv matches sorted 2-decimal schema and ground truth",
            check_d_summary_csv(receipt_errors),
        ),
    ]

    all_failures: list[str] = []
    for label, failures in checks:
        if failures:
            print(f"[FAIL] {label}")
            for reason in failures:
                print(f"       - {reason}")
            all_failures.extend(failures)
        else:
            print(f"[PASS] {label}")

    if all_failures:
        print(f"FAIL: Verification failed ({len(all_failures)} issue(s) found).")
        return 1

    print("PASS: All verification checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(run_verification())
