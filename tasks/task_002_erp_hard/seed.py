"""Reset inventory.db to the broken starting state for task_002_erp_hard."""

from pathlib import Path
import sqlite3

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"

# Ground-truth floor count quantities recorded in physical_audit.csv for all 30 SKUs.
TRUE_ITEMS: list[tuple[str, str, str, str, int]] = [
    ("SKU-01", "Wireless Barcode Scanner", "Peripherals", "A-01", 12),
    ("SKU-02", "Thermal Label Printer", "Printers", "A-02", 45),
    ("SKU-03", "USB-C Docking Station", "Accessories", "A-03", 18),
    ("SKU-04", "24-Port Gigabit Switch", "Networking", "A-04", 19),
    ("SKU-05", "Cat6 Ethernet Cable (10m)", "Cabling", "A-05", 83),
    ("SKU-06", "27-inch IPS Monitor", "Displays", "A-06", 31),
    ("SKU-07", "RFID Handheld Reader", "Peripherals", "A-07", 24),
    ("SKU-08", "Industrial Label Roll (500ct)", "Consumables", "A-08", 42),
    ("SKU-09", "Ergonomic Keyboard Tray", "Accessories", "A-09", 28),
    ("SKU-10", "Surge Protector Strip (8-Outlet)", "Power", "A-10", 56),
    ("SKU-11", "PoE Injector Adapter", "Networking", "B-01", 37),
    ("SKU-12", "SFP+ Fiber Transceiver", "Networking", "B-02", 64),
    ("SKU-13", "DisplayPort 1.4 Cable (2m)", "Cabling", "B-03", 91),
    ("SKU-14", "Rugged Warehouse Tablet", "Hardware", "B-04", 27),
    ("SKU-15", "Heavy-Duty Pallet Wrap Roll", "Packaging", "B-05", 48),
    ("SKU-16", "Anti-Static Wrist Strap", "Safety", "B-06", 110),
    ("SKU-17", "Industrial Label Dispenser", "Packaging", "B-07", 54),
    ("SKU-18", "Mini PC Thin Client", "Hardware", "B-08", 16),
    ("SKU-19", "UPS Battery Backup (1500VA)", "Power", "B-09", 14),
    ("SKU-20", "Laser Distance Measurer", "Tools", "B-10", 22),
    ("SKU-21", "Bluetooth Receipt Printer", "Printers", "C-01", 33),
    ("SKU-22", "Rackmount Patch Panel (48-Port)", "Networking", "C-02", 63),
    ("SKU-23", "HDMI Matrix Switch (4x4)", "Hardware", "C-03", 11),
    ("SKU-24", "Steel Security Cable Lock", "Safety", "C-04", 76),
    ("SKU-25", "Thermal Transfer Ribbon", "Consumables", "C-05", 95),
    ("SKU-26", "ESD Floor Mat (3x5 ft)", "Safety", "C-06", 29),
    ("SKU-27", "Cordless Electric Screwdriver", "Tools", "C-07", 21),
    ("SKU-28", "Modular Storage Bin Pack", "Storage", "C-08", 30),
    ("SKU-29", "Digital Shipping Scale (150lb)", "Hardware", "C-09", 17),
    ("SKU-30", "Cable Management Raceway Kit", "Cabling", "C-10", 44),
]

# 3-way circular swap across Page 1 (SKU-03), Page 2 (SKU-14), and Page 3 (SKU-22),
# inflated by +40 so all swapped starting quantities differ from audit values.
CIRCULAR_SWAP_MAP = {
    "SKU-03": "SKU-14",
    "SKU-14": "SKU-22",
    "SKU-22": "SKU-03",
}
SWAP_INFLATION_OFFSET = 40

# 3 additional page-distributed mismatches (1 per page):
# - SKU-08 (Page 1): standard reconciliation target 42
# - SKU-17 (Page 2): covered by Ops Notice Memo 1 (In Transit -> DO NOT adjust)
# - SKU-28 (Page 3): covered by Ops Notice Memo 2 (+5 Receiving Dock -> target 35)
DIRECT_MISMATCH_SEED_QTY = {
    "SKU-08": 79,
    "SKU-17": 72,
    "SKU-28": 15,
}


def build_seed_rows() -> list[tuple[str, str, str, str, int]]:
    """Build the 30 seeded rows with 24 matching SKUs and 6 mismatched SKUs."""
    floor_qty_by_sku = {sku: qty for sku, _, _, _, qty in TRUE_ITEMS}
    rows: list[tuple[str, str, str, str, int]] = []
    for sku, name, category, location, floor_qty in TRUE_ITEMS:
        if sku in CIRCULAR_SWAP_MAP:
            source_sku = CIRCULAR_SWAP_MAP[sku]
            seeded_qty = floor_qty_by_sku[source_sku] + SWAP_INFLATION_OFFSET
        elif sku in DIRECT_MISMATCH_SEED_QTY:
            seeded_qty = DIRECT_MISMATCH_SEED_QTY[sku]
        else:
            seeded_qty = floor_qty
        rows.append((sku, name, category, location, seeded_qty))
    return rows


def reset_database(db_path: Path = DB_PATH) -> None:
    """Drop and recreate the inventory table in the broken starting state."""
    rows = build_seed_rows()
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE IF EXISTS inventory")
        conn.execute(
            """
            CREATE TABLE inventory (
                sku TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                location TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                edit_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO inventory (sku, name, category, location, quantity, edit_count, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, NULL)
            """,
            rows,
        )
        conn.commit()


if __name__ == "__main__":
    reset_database()
    print(f"Reset {DB_PATH.name} with {len(TRUE_ITEMS)} SKUs.")
