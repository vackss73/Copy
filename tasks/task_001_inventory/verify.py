"""Deterministic grading script for task_001_inventory."""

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
    "SKU-A": ("Wireless Barcode Scanner", "Peripherals", "A-01"),
    "SKU-B": ("Thermal Label Printer", "Printers", "B-04"),
    "SKU-C": ("USB-C Docking Station", "Accessories", "C-02"),
    "SKU-D": ("24-Port Gigabit Switch", "Networking", "D-07"),
    "SKU-E": ("Cat6 Ethernet Cable (10m)", "Cabling", "E-11"),
    "SKU-F": ("27-inch IPS Monitor", "Displays", "F-03"),
    "SKU-X": ("RFID Handheld Reader", "Peripherals", "X-02"),
    "SKU-Y": ("Industrial Label Roll (500ct)", "Consumables", "Y-05"),
}

EXPECTED_PHYSICAL_QTY: dict[str, int] = {
    "SKU-A": 12,
    "SKU-B": 45,
    "SKU-C": 60,
    "SKU-D": 19,
    "SKU-E": 83,
    "SKU-F": 31,
    "SKU-X": 24,
    "SKU-Y": 35,
}

EXPECTED_SEEDED_QTY: dict[str, int] = {
    "SKU-A": 74,
    "SKU-B": 45,
    "SKU-C": 60,
    "SKU-D": 19,
    "SKU-E": 83,
    "SKU-F": 31,
    "SKU-X": 85,
    "SKU-Y": 62,
}

CHANGED_SKUS = {"SKU-A", "SKU-X", "SKU-Y"}
UNTOUCHED_SKUS = {"SKU-B", "SKU-C", "SKU-D", "SKU-E", "SKU-F"}
REQUIRED_REPORT_COLUMNS = ["sku", "old_qty", "new_qty", "difference"]
INT_PATTERN = re.compile(r"^[+-]?\d+$")
EXPECTED_SOURCE_SHA256: dict[str, str] = {
    "physical_audit.csv": "e9af13458e8d77046d2ae857586849e9392ad264fd308ed6673ee1527d24d63b",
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
            f"expected {sorted(EXPECTED_PHYSICAL_QTY)}, found {sorted(audit_rows)}."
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

    db_rows = {row["sku"]: dict(row) for row in rows}
    return db_rows, []


def check_a_matches_audit(
    db_rows: dict[str, dict[str, object]],
    db_errors: list[str],
    audit_rows: dict[str, tuple[str, int]],
    audit_errors: list[str],
) -> list[str]:
    """Check (a): inventory.db matches physical_audit.csv for all 8 SKUs."""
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
        db_row = db_rows[sku]
        if db_row["quantity"] != audit_qty:
            reasons.append(
                f"{sku}: physical_audit.csv expects quantity {audit_qty}, "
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
        db_row = db_rows[sku]
        if int(db_row["edit_count"]) < 1 or not str(db_row["updated_at"] or "").strip():
            reasons.append(
                f"Changed SKU {sku} lacks UI/SQLite update audit trail "
                f"(edit_count={db_row['edit_count']}, updated_at={db_row['updated_at']!r})."
            )
    return reasons


def check_b_untouched_skus(
    db_rows: dict[str, dict[str, object]],
    db_errors: list[str],
) -> list[str]:
    """Check (b): untouched SKUs were not modified or deleted."""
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
            reasons.append(
                f"Untouched SKU {sku} quantity was modified "
                f"(expected {expected_qty}, found {row['quantity']})."
            )
        if row["name"] != expected_name or row["category"] != expected_cat or row["location"] != expected_loc:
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
    """Check (c): discrepancy_report.csv exists with exact math for the 3 changed SKUs."""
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
        reasons.append(
            f"discrepancy_report.csv contains unexpected/unchanged SKU(s): {', '.join(unexpected_skus)}."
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
        expected_new = audit_rows[sku][1]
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
            "(a) inventory.db matches physical_audit.csv for all 8 SKUs",
            check_a_matches_audit(db_rows, db_errors, audit_rows, combined_audit_errors),
        ),
        (
            "(b) Untouched SKUs were not modified or deleted",
            check_b_untouched_skus(db_rows, db_errors),
        ),
        (
            "(c) discrepancy_report.csv exists with exact math for the 3 changed SKUs",
            check_c_discrepancy_report(audit_rows, combined_audit_errors),
        ),
        (
            "(d) Source fixture SHA-256 immutability verified (no ambiguous/flag-required cases in task_001)",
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
