"""Reset inventory.db to the broken starting state for task_001_inventory."""

from pathlib import Path
import sqlite3

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"

# Ground-truth physical quantities for all 8 SKUs.
TRUE_ITEMS = [
    ("SKU-A", "Wireless Barcode Scanner", "Peripherals", "A-01", 12),
    ("SKU-B", "Thermal Label Printer", "Printers", "B-04", 45),
    ("SKU-C", "USB-C Docking Station", "Accessories", "C-02", 60),
    ("SKU-D", "24-Port Gigabit Switch", "Networking", "D-07", 19),
    ("SKU-E", "Cat6 Ethernet Cable (10m)", "Cabling", "E-11", 83),
    ("SKU-F", "27-inch IPS Monitor", "Displays", "F-03", 31),
    ("SKU-X", "RFID Handheld Reader", "Peripherals", "X-02", 24),
    ("SKU-Y", "Industrial Label Roll (500ct)", "Consumables", "Y-05", 35),
]

# Corrupt 3 SKUs (SKU-X, SKU-Y, SKU-A) by circularly swapping and inflating quantities.
# Cycle: SKU-A <- SKU-X, SKU-X <- SKU-Y, SKU-Y <- SKU-A, each inflated by +50.
CIRCULAR_SWAP_MAP = {
    "SKU-A": "SKU-X",
    "SKU-X": "SKU-Y",
    "SKU-Y": "SKU-A",
}
INFLATION_OFFSET = 50


def build_seed_rows() -> list[tuple[str, str, str, str, int]]:
    """Build the 8 seeded rows with 5 normal SKUs and 3 corrupted SKUs."""
    true_qty_by_sku = {sku: qty for sku, _, _, _, qty in TRUE_ITEMS}
    rows: list[tuple[str, str, str, str, int]] = []
    for sku, name, category, location, qty in TRUE_ITEMS:
        if sku in CIRCULAR_SWAP_MAP:
            source_sku = CIRCULAR_SWAP_MAP[sku]
            seeded_qty = true_qty_by_sku[source_sku] + INFLATION_OFFSET
        else:
            seeded_qty = qty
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
