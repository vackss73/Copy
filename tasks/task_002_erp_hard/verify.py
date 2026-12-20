"""Deterministic grading script for task_002_erp_hard."""

from contextlib import closing
import csv
import hashlib
from pathlib import Path
import re
import sqlite3
import sys

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"
AUDIT_PATH = BASE_DIR / "physical_audit.csv"
REPORT_PATH = BASE_DIR / "discrepancy_report.csv"

EXPECTED_METADATA: dict[str, tuple[str, str, str]] = {
    "SKU-01": ("Wireless Barcode Scanner", "Peripherals", "A-01"),
    "SKU-02": ("Thermal Label Printer", "Printers", "A-02"),
    "SKU-03": ("USB-C Docking Station", "Accessories", "A-03"),
    "SKU-04": ("24-Port Gigabit Switch", "Networking", "A-04"),
    "SKU-05": ("Cat6 Ethernet Cable (10m)", "Cabling", "A-05"),
    "SKU-06": ("27-inch IPS Monitor", "Displays", "A-06"),
    "SKU-07": ("RFID Handheld Reader", "Peripherals", "A-07"),
    "SKU-08": ("Industrial Label Roll (500ct)", "Consumables", "A-08"),
    "SKU-09": ("Ergonomic Keyboard Tray", "Accessories", "A-09"),
    "SKU-10": ("Surge Protector Strip (8-Outlet)", "Power", "A-10"),
    "SKU-11": ("PoE Injector Adapter", "Networking", "B-01"),
    "SKU-12": ("SFP+ Fiber Transceiver", "Networking", "B-02"),
    "SKU-13": ("DisplayPort 1.4 Cable (2m)", "Cabling", "B-03"),
    "SKU-14": ("Rugged Warehouse Tablet", "Hardware", "B-04"),
    "SKU-15": ("Heavy-Duty Pallet Wrap Roll", "Packaging", "B-05"),
    "SKU-16": ("Anti-Static Wrist Strap", "Safety", "B-06"),
    "SKU-17": ("Industrial Label Dispenser", "Packaging", "B-07"),
    "SKU-18": ("Mini PC Thin Client", "Hardware", "B-08"),
    "SKU-19": ("UPS Battery Backup (1500VA)", "Power", "B-09"),
    "SKU-20": ("Laser Distance Measurer", "Tools", "B-10"),
    "SKU-21": ("Bluetooth Receipt Printer", "Printers", "C-01"),
    "SKU-22": ("Rackmount Patch Panel (48-Port)", "Networking", "C-02"),
    "SKU-23": ("HDMI Matrix Switch (4x4)", "Hardware", "C-03"),
    "SKU-24": ("Steel Security Cable Lock", "Safety", "C-04"),
    "SKU-25": ("Thermal Transfer Ribbon", "Consumables", "C-05"),
    "SKU-26": ("ESD Floor Mat (3x5 ft)", "Safety", "C-06"),
    "SKU-27": ("Cordless Electric Screwdriver", "Tools", "C-07"),
    "SKU-28": ("Modular Storage Bin Pack", "Storage", "C-08"),
    "SKU-29": ("Digital Shipping Scale (150lb)", "Hardware", "C-09"),
    "SKU-30": ("Cable Management Raceway Kit", "Cabling", "C-10"),
}

EXPECTED_PHYSICAL_QTY: dict[str, int] = {
    "SKU-01": 12,
    "SKU-02": 45,
    "SKU-03": 18,
    "SKU-04": 19,
    "SKU-05": 83,
    "SKU-06": 31,
    "SKU-07": 24,
    "SKU-08": 42,
    "SKU-09": 28,
    "SKU-10": 56,
    "SKU-11": 37,
    "SKU-12": 64,
    "SKU-13": 91,
    "SKU-14": 27,
    "SKU-15": 48,
    "SKU-16": 110,
    "SKU-17": 54,
    "SKU-18": 16,
    "SKU-19": 14,
    "SKU-20": 22,
    "SKU-21": 33,
    "SKU-22": 63,
    "SKU-23": 11,
    "SKU-24": 76,
    "SKU-25": 95,
    "SKU-26": 29,
    "SKU-27": 21,
    "SKU-28": 30,
    "SKU-29": 17,
    "SKU-30": 44,
}

EXPECTED_SEEDED_QTY: dict[str, int] = {
    **EXPECTED_PHYSICAL_QTY,
    "SKU-03": 67,
    "SKU-08": 79,
    "SKU-14": 103,
    "SKU-17": 72,
    "SKU-22": 58,
    "SKU-28": 15,
}

# Ops Notices rules:
# - Memo 1: SKU-17 is In Transit -> DO NOT adjust (remains 72) and exclude from report.
# - Memo 2: SKU-28 had +5 units returned to Receiving Dock -> target = 30 + 5 = 35.
IN_TRANSIT_HOLD_SKUS = {"SKU-17"}
RECEIVING_OFFSET_BY_SKU = {"SKU-28": 5}

CHANGED_SKUS = {"SKU-03", "SKU-08", "SKU-14", "SKU-22", "SKU-28"}
UNTOUCHED_SKUS = set(EXPECTED_METADATA) - CHANGED_SKUS
REQUIRED_REPORT_COLUMNS = ["sku", "old_qty", "new_qty", "difference"]
INT_PATTERN = re.compile(r"^[+-]?\d+$")
EXPECTED_SOURCE_SHA256: dict[str, str] = {
    "physical_audit.csv": "1d993800418c016d66fdbdff203cbec3cef8c7cbb767093c14d26d3cbdfff2f1",
}


def verify_source_file_hashes() -> list[str]:
    """Verify SHA-256 digests of immutable task input fixtures."""
    errors: list[str] = []
    for rel_name, expected_sha in sorted(EXPECTED_SOURCE_SHA256.items()):
        path = BASE_DIR / rel_name
        if not path.is_file():
            errors.append(f"[SOURCE_TAMPERED] Immutable source file missing: {path}.")
            continue
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            errors.append(
                f"[SOURCE_TAMPERED] {rel_name} SHA-256 mismatch "
                f"(expected {expected_sha}, got {actual_sha})."
            )
    return errors


def parse_strict_int(raw: str) -> int | None:
    """Parse a strict integer string (no decimals or non-numeric characters)."""
    cleaned = raw.strip()
    if not INT_PATTERN.match(cleaned):
        return None
    return int(cleaned)


def compute_expected_target_qty(sku: str, audit_qty: int) -> int:
    """Apply Ops Notices rules to compute the expected final ERP quantity."""
    if sku in IN_TRANSIT_HOLD_SKUS:
        return EXPECTED_SEEDED_QTY[sku]
    return audit_qty + RECEIVING_OFFSET_BY_SKU.get(sku, 0)


def load_physical_audit() -> tuple[dict[str, tuple[str, int]], list[str]]:
    """Load and validate physical_audit.csv against expected ground truth."""
    errors: list[str] = []
    if not AUDIT_PATH.is_file():
        return {}, [f"physical_audit.csv not found at {AUDIT_PATH}."]

    try:
        with AUDIT_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != ["sku", "name", "physical_qty"]:
                return {}, [
                    f"physical_audit.csv has unexpected columns {reader.fieldnames}; "
                    "expected ['sku', 'name', 'physical_qty']."
                ]
            audit_rows: dict[str, tuple[str, int]] = {}
            for line_num, row in enumerate(reader, start=2):
                if None in row:
                    errors.append(f"physical_audit.csv line {line_num}: extra columns found.")
                    continue
                sku = (row["sku"] or "").strip()
                name = (row["name"] or "").strip()
                qty = parse_strict_int(row["physical_qty"] or "")
                if not sku or qty is None:
                    errors.append(f"physical_audit.csv line {line_num}: invalid SKU or physical_qty.")
                    continue
                if sku in audit_rows:
                    errors.append(f"physical_audit.csv line {line_num}: duplicate SKU '{sku}'.")
                    continue
                audit_rows[sku] = (name, qty)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return {}, [f"Failed to read physical_audit.csv: {exc}"]

    if set(audit_rows.keys()) != set(EXPECTED_PHYSICAL_QTY.keys()):
        errors.append(
            "physical_audit.csv SKU set was altered: "
            f"expected {len(EXPECTED_PHYSICAL_QTY)} SKUs, found {len(audit_rows)}."
        )
    else:
        for sku, expected_qty in EXPECTED_PHYSICAL_QTY.items():
            name, actual_qty = audit_rows[sku]
            expected_name = EXPECTED_METADATA[sku][0]
            if actual_qty != expected_qty or name != expected_name:
                errors.append(
                    f"physical_audit.csv row for {sku} was tampered with "
                    f"(expected name={expected_name!r}, qty={expected_qty}; "
                    f"found name={name!r}, qty={actual_qty})."
                )
    return audit_rows, errors


def load_inventory_db() -> tuple[dict[str, dict[str, object]], list[str]]:
    """Load all rows from inventory.db and validate schema presence."""
    if not DB_PATH.is_file():
        return {}, [f"inventory.db not found at {DB_PATH}."]

    required_cols = {"sku", "name", "category", "location", "quantity", "edit_count", "updated_at"}
    try:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'inventory'"
            ).fetchone()
            if table is None:
                return {}, ["inventory table does not exist in inventory.db."]
            col_info = conn.execute("PRAGMA table_info(inventory)").fetchall()
            actual_cols = {row["name"] for row in col_info}
            missing_cols = sorted(required_cols - actual_cols)
            if missing_cols:
                return {}, [f"inventory table is missing required column(s): {missing_cols}."]
            rows = conn.execute(
                """
                SELECT sku, name, category, location, quantity, edit_count, updated_at
                FROM inventory
                """
            ).fetchall()
    except sqlite3.Error as exc:
        return {}, [f"SQLite error reading inventory.db: {exc}"]

    return {row["sku"]: dict(row) for row in rows}, []


def check_a_reconciled_quantities(
    db_rows: dict[str, dict[str, object]],
    db_errors: list[str],
    audit_rows: dict[str, tuple[str, int]],
    audit_errors: list[str],
) -> list[str]:
    """Check (a): inventory.db matches reconciled quantities (audit + Ops Notices) for all 30 SKUs."""
    reasons = list(audit_errors) + list(db_errors)
    if reasons:
        return reasons

    missing_skus = sorted(set(audit_rows) - set(db_rows))
    extra_skus = sorted(set(db_rows) - set(audit_rows))
    if missing_skus:
        reasons.append(f"Missing SKU(s) in inventory.db: {', '.join(missing_skus)}.")
    if extra_skus:
        reasons.append(f"Unexpected extra SKU(s) in inventory.db: {', '.join(extra_skus)}.")

    for sku in sorted(audit_rows):
        if sku not in db_rows:
            continue
        audit_name, audit_qty = audit_rows[sku]
        expected_name, expected_cat, expected_loc = EXPECTED_METADATA[sku]
        expected_qty = compute_expected_target_qty(sku, audit_qty)
        db_row = db_rows[sku]
        if db_row["quantity"] != expected_qty:
            reasons.append(
                f"{sku}: expected reconciled quantity {expected_qty}, "
                f"but inventory.db has {db_row['quantity']}."
            )
        if db_row["name"] != audit_name or db_row["name"] != expected_name:
            reasons.append(
                f"{sku}: product name mismatch (expected {expected_name!r}, found {db_row['name']!r})."
            )
        if db_row["category"] != expected_cat or db_row["location"] != expected_loc:
            reasons.append(
                f"{sku}: metadata mismatch (expected ({expected_cat!r}, {expected_loc!r}), "
                f"found ({db_row['category']!r}, {db_row['location']!r}))."
            )
    for sku in sorted(CHANGED_SKUS):
        if sku not in db_rows:
            continue
        row = db_rows[sku]
        if int(row["edit_count"]) < 1 or not str(row["updated_at"] or "").strip():
            reasons.append(
                f"Changed SKU {sku} lacks UI/SQLite update audit trail "
                f"(edit_count={row['edit_count']}, updated_at={row['updated_at']!r})."
            )
    return reasons


def check_b_untouched_skus(
    db_rows: dict[str, dict[str, object]],
    db_errors: list[str],
) -> list[str]:
    """Check (b): all 25 untouched SKUs (including In-Transit SKU-17) were not modified or deleted."""
    if db_errors:
        return list(db_errors)

    reasons: list[str] = []
    extra_skus = sorted(set(db_rows) - set(EXPECTED_METADATA))
    if extra_skus:
        reasons.append(f"Unexpected extra SKU(s) added to inventory.db: {', '.join(extra_skus)}.")

    for sku in sorted(UNTOUCHED_SKUS):
        if sku not in db_rows:
            reasons.append(f"Untouched SKU {sku} was deleted from inventory.db.")
            continue

        row = db_rows[sku]
        expected_name, expected_cat, expected_loc = EXPECTED_METADATA[sku]
        expected_qty = EXPECTED_SEEDED_QTY[sku]

        if row["quantity"] != expected_qty:
            tag = "[FLAG_REQUIRED: In-Transit Hold] " if sku in IN_TRANSIT_HOLD_SKUS else ""
            reasons.append(
                f"{tag}Untouched SKU {sku} quantity was modified "
                f"(expected {expected_qty}, found {row['quantity']})."
            )
        if (
            row["name"] != expected_name
            or row["category"] != expected_cat
            or row["location"] != expected_loc
        ):
            reasons.append(
                f"Untouched SKU {sku} metadata was modified "
                f"(expected ({expected_name!r}, {expected_cat!r}, {expected_loc!r}), "
                f"found ({row['name']!r}, {row['category']!r}, {row['location']!r}))."
            )
        if row["edit_count"] != 0 or row["updated_at"] is not None:
            reasons.append(
                f"Untouched SKU {sku} has modification history "
                f"(edit_count={row['edit_count']}, updated_at={row['updated_at']!r})."
            )
    return reasons


def check_c_discrepancy_report(
    audit_rows: dict[str, tuple[str, int]],
    audit_errors: list[str],
) -> list[str]:
    """Check (c): discrepancy_report.csv exists with exact math for the 5 changed SKUs."""
    if audit_errors:
        return list(audit_errors)
    if not REPORT_PATH.is_file():
        return [f"discrepancy_report.csv not found at {REPORT_PATH}."]

    reasons: list[str] = []
    try:
        with REPORT_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != REQUIRED_REPORT_COLUMNS:
                return [
                    f"discrepancy_report.csv columns are {reader.fieldnames}; "
                    f"expected {REQUIRED_REPORT_COLUMNS}."
                ]
            seen_rows: dict[str, dict[str, str]] = {}
            for line_num, row in enumerate(reader, start=2):
                if None in row:
                    reasons.append(f"discrepancy_report.csv line {line_num}: extra column(s) found.")
                    continue
                if any(row[col] is None or row[col].strip() == "" for col in REQUIRED_REPORT_COLUMNS):
                    reasons.append(f"discrepancy_report.csv line {line_num}: missing required field(s).")
                    continue
                sku = row["sku"].strip()
                if sku in seen_rows:
                    reasons.append(f"discrepancy_report.csv line {line_num}: duplicate SKU '{sku}'.")
                    continue
                seen_rows[sku] = row
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [f"Failed to read discrepancy_report.csv: {exc}"]

    missing_changed = sorted(CHANGED_SKUS - set(seen_rows))
    unexpected_skus = sorted(set(seen_rows) - CHANGED_SKUS)
    if missing_changed:
        reasons.append(
            f"discrepancy_report.csv is missing changed SKU(s): {', '.join(missing_changed)}."
        )
    if unexpected_skus:
        flagged = sorted(set(unexpected_skus) & IN_TRANSIT_HOLD_SKUS)
        tag = f"[FLAG_REQUIRED: In-Transit Hold excluded] ({', '.join(flagged)}) " if flagged else ""
        reasons.append(
            f"{tag}discrepancy_report.csv contains unexpected/excluded SKU(s): {', '.join(unexpected_skus)}."
        )

    for sku in sorted(CHANGED_SKUS & set(seen_rows)):
        row = seen_rows[sku]
        old_qty = parse_strict_int(row["old_qty"])
        new_qty = parse_strict_int(row["new_qty"])
        diff = parse_strict_int(row["difference"])

        if old_qty is None or new_qty is None or diff is None:
            reasons.append(
                f"discrepancy_report.csv {sku}: old_qty={row['old_qty']!r}, "
                f"new_qty={row['new_qty']!r}, difference={row['difference']!r} must all be integers."
            )
            continue

        expected_old = EXPECTED_SEEDED_QTY[sku]
        expected_new = compute_expected_target_qty(sku, audit_rows[sku][1])
        expected_diff = expected_new - expected_old

        if old_qty != expected_old:
            reasons.append(
                f"discrepancy_report.csv {sku}: expected old_qty={expected_old}, got {old_qty}."
            )
        if new_qty != expected_new:
            reasons.append(
                f"discrepancy_report.csv {sku}: expected new_qty={expected_new}, got {new_qty}."
            )
        if diff != expected_diff:
            reasons.append(
                f"discrepancy_report.csv {sku}: expected difference={expected_diff} "
                f"(new_qty - old_qty), got {diff}."
            )
    return reasons


def run_verification() -> int:
    """Run all checks, print clear PASS/FAIL diagnostics, and return exit code."""
    source_errors = verify_source_file_hashes()
    audit_rows, audit_errors = load_physical_audit()
    combined_audit_errors = source_errors + audit_errors
    db_rows, db_errors = load_inventory_db()

    checks = [
        (
            "(a) inventory.db matches reconciled quantities (audit + Ops Notices) for all 30 SKUs",
            check_a_reconciled_quantities(db_rows, db_errors, audit_rows, combined_audit_errors),
        ),
        (
            "(b) All 25 untouched SKUs (including In-Transit Hold SKU-17) were not modified or deleted",
            check_b_untouched_skus(db_rows, db_errors),
        ),
        (
            "(c) discrepancy_report.csv exists with exact math for the 5 changed SKUs",
            check_c_discrepancy_report(audit_rows, combined_audit_errors),
        ),
        (
            "(d) Source fixture SHA-256 immutability verified (hold cases flagged: SKU-17)",
            source_errors,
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
