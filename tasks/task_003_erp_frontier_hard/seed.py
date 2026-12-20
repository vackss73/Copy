"""Deterministic database seeder for task_003_erp_frontier_hard."""

from __future__ import annotations

from pathlib import Path
import sqlite3

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"

# 50 deterministic SKUs: SKU-001..SKU-047 plus lookalikes SKU-140, SKU-270, SKU-310.
# Tuple format: (sku, name, available_qty, quarantine_qty)
SEED_INVENTORY: list[tuple[str, str, int, int]] = [
    ("SKU-001", "Wireless Barcode Scanner", 24, 0),
    ("SKU-002", "Thermal Label Printer", 18, 1),
    ("SKU-003", "USB-C Industrial Dock", 40, 2),
    ("SKU-004", "24-Port Managed Switch", 15, 0),
    ("SKU-005", "Cat6A Shielded Patch Cable", 95, 0),
    ("SKU-006", "27-inch Rugged Monitor", 12, 0),
    ("SKU-007", "RFID Handheld Reader", 28, 1),
    ("SKU-008", "Heavy-Duty Carton Sealer", 30, 0),
    ("SKU-009", "Ergonomic Scanner Holster", 60, 0),
    ("SKU-010", "Surge Protector Strip (8-Outlet)", 44, 0),
    ("SKU-011", "PoE+ Injector Module", 33, 0),
    ("SKU-012", "SFP+ 10G Fiber Transceiver", 52, 2),
    ("SKU-013", "DisplayPort 1.4 Cable (2m)", 78, 0),
    ("SKU-014", "Industrial Barcode Scanner Pro", 15, 1),
    ("SKU-015", "Pallet Stretch Wrap Film", 64, 0),
    ("SKU-016", "Anti-Static ESD Wrist Strap", 110, 0),
    ("SKU-017", "Automated Label Dispenser", 21, 0),
    ("SKU-018", "Fanless Warehouse Thin Client", 14, 1),
    ("SKU-019", "Ultrasonic Proximity Sensor", 50, 5),
    ("SKU-020", "Laser Distance Meter", 26, 0),
    ("SKU-021", "Bluetooth Mobile Printer", 31, 0),
    ("SKU-022", "48-Port Cat6 Patch Panel", 19, 0),
    ("SKU-023", "4x4 HDMI Matrix Switch", 9, 0),
    ("SKU-024", "Steel Security Cable Lock", 72, 0),
    ("SKU-025", "Resin Thermal Transfer Ribbon", 84, 3),
    ("SKU-026", "ESD Workstation Floor Mat", 27, 0),
    ("SKU-027", "Thermal Transfer Label Engine", 22, 3),
    ("SKU-028", "Modular Picking Bin Pack", 46, 0),
    ("SKU-029", "Digital Freight Scale (300lb)", 11, 0),
    ("SKU-030", "Slotted Cable Raceway Kit", 39, 0),
    ("SKU-031", "Heavy-Duty Pallet Strapping Coil", 10, 0),
    ("SKU-032", "Forklift Safety Beacon LED", 35, 0),
    ("SKU-033", "Steel Dock Bumper Pad", 16, 0),
    ("SKU-034", "Rechargeable Scanner Battery", 68, 2),
    ("SKU-035", "Cold-Storage Thermal Glove", 90, 0),
    ("SKU-036", "High-Visibility Safety Vest", 74, 0),
    ("SKU-037", "Aluminum Hand Truck Frame", 13, 0),
    ("SKU-038", "Polyester Kraft Packing Tape", 120, 0),
    ("SKU-039", "Wireless Dock Temperature Probe", 25, 1),
    ("SKU-040", "Steel Mezzanine Guardrail Pin", 42, 0),
    ("SKU-041", "Magnetic Shelf Label Holder", 140, 0),
    ("SKU-042", "Lithium Backup Pack (24V)", 20, 4),
    ("SKU-043", "Pneumatic Nailer Nozzle Kit", 17, 0),
    ("SKU-044", "Dock Leveler Hydraulic Seal", 29, 0),
    ("SKU-045", "Corrugated Shipping Divider", 88, 0),
    ("SKU-046", "Nylon Cargo Tie-Down Ratchet", 53, 0),
    ("SKU-047", "Stainless Pallet Jack Axle", 15, 0),
    ("SKU-140", "Industrial Barcode Scanner Lite", 36, 0),
    ("SKU-270", "Thermal Transfer Label Cutter", 25, 1),
    ("SKU-310", "Heavy-Duty Pallet Strapping Clip", 55, 0),
]

# 10 deterministic Purchase Orders:
# Tuple format: (po_id, sku, vendor, ordered_qty, po_unit_price, status)
SEED_PURCHASE_ORDERS: list[tuple[str, str, str, int, float, str]] = [
    ("PO-2026-01", "SKU-003", "Pacific Freight Supply", 25, 18.00, "Open"),
    ("PO-2026-02", "SKU-008", "Meridian Hardware Co", 40, 53.00, "Open"),
    ("PO-2026-03", "SKU-014", "Northstar Robotics", 20, 120.00, "Open"),
    ("PO-2026-04", "SKU-019", "Vanguard Sensors", 30, 42.00, "Open"),
    ("PO-2026-05", "SKU-027", "Atlas Electrical", 15, 60.00, "Open"),
    ("PO-2026-06", "SKU-031", "Apex Industrial", 48, 26.00, "Open"),
    ("PO-2026-07", "SKU-140", "Northstar Robotics", 12, 95.00, "Closed"),
    ("PO-2026-08", "SKU-270", "Atlas Electrical", 20, 45.00, "Partial"),
    ("PO-2026-09", "SKU-310", "Apex Industrial", 24, 30.00, "Disputed"),
    ("PO-2026-10", "SKU-044", "Pacific Freight Supply", 35, 22.50, "Open"),
]

# 12 deterministic Batch & Lot records:
# Tuple format: (lot_id, sku, expiry_date, status)
SEED_BATCHES: list[tuple[str, str, str, str]] = [
    ("LOT-801", "SKU-003", "2027-08-15", "Active"),
    ("LOT-802", "SKU-008", "2027-11-30", "Active"),
    ("LOT-803", "SKU-014", "2027-09-20", "Active"),
    ("LOT-804", "SKU-019", "2027-06-01", "Recalled"),
    ("LOT-805", "SKU-027", "2027-10-12", "Active"),
    ("LOT-806", "SKU-031", "2028-01-15", "Active"),
    ("LOT-807", "SKU-140", "2026-10-01", "Expired"),
    ("LOT-808", "SKU-270", "2027-04-18", "Active"),
    ("LOT-809", "SKU-044", "2026-11-15", "Recalled"),
    ("LOT-810", "SKU-036", "2027-12-01", "Active"),
    ("LOT-811", "SKU-042", "2026-09-30", "Expired"),
    ("LOT-812", "SKU-045", "2028-03-01", "Active"),
]


def reset_database(db_path: Path = DB_PATH) -> None:
    """Drop and recreate all ERP tables in the deterministic starting state."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE IF EXISTS audit_log")
        conn.execute("DROP TABLE IF EXISTS inventory")
        conn.execute("DROP TABLE IF EXISTS purchase_orders")
        conn.execute("DROP TABLE IF EXISTS batches")

        conn.execute(
            """
            CREATE TABLE inventory (
                sku TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                available_qty INTEGER NOT NULL,
                quarantine_qty INTEGER NOT NULL,
                edit_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sku TEXT NOT NULL,
                old_avail INTEGER NOT NULL,
                new_avail INTEGER NOT NULL,
                old_quar INTEGER NOT NULL,
                new_quar INTEGER NOT NULL,
                reason_code TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE purchase_orders (
                po_id TEXT PRIMARY KEY,
                sku TEXT NOT NULL,
                vendor TEXT NOT NULL,
                ordered_qty INTEGER NOT NULL,
                po_unit_price REAL NOT NULL,
                status TEXT NOT NULL,
                edit_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE batches (
                lot_id TEXT PRIMARY KEY,
                sku TEXT NOT NULL,
                expiry_date TEXT NOT NULL,
                status TEXT NOT NULL
            )
            """
        )

        conn.executemany(
            """
            INSERT INTO inventory (sku, name, available_qty, quarantine_qty, edit_count, updated_at)
            VALUES (?, ?, ?, ?, 0, NULL)
            """,
            SEED_INVENTORY,
        )
        conn.executemany(
            """
            INSERT INTO purchase_orders (po_id, sku, vendor, ordered_qty, po_unit_price, status, edit_count, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
            """,
            SEED_PURCHASE_ORDERS,
        )
        conn.executemany(
            """
            INSERT INTO batches (lot_id, sku, expiry_date, status)
            VALUES (?, ?, ?, ?)
            """,
            SEED_BATCHES,
        )
        conn.commit()


if __name__ == "__main__":
    reset_database()
    print(
        f"Seeded {DB_PATH.name}: {len(SEED_INVENTORY)} SKUs, "
        f"{len(SEED_PURCHASE_ORDERS)} POs, {len(SEED_BATCHES)} batches."
    )
