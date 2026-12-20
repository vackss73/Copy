"""Deterministic database seeder for task_004_erp_three_way_match."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"
SEED_DATA_PATH = BASE_DIR / "seed_data.json"


def resolve_seed_path(seed_path: Path | None = None) -> Path:
    """Resolve seed_data.json path, honoring ERP_SEED_DATA_PATH when no explicit path is passed."""
    if seed_path is not None:
        return seed_path
    env_seed = os.environ.get("ERP_SEED_DATA_PATH", "").strip()
    return Path(env_seed) if env_seed else SEED_DATA_PATH


def load_seed_payload(seed_path: Path | None = None) -> dict[str, object]:
    """Load raw ERP input data (no answer keys) from seed_data.json."""
    resolved = resolve_seed_path(seed_path)
    return json.loads(resolved.read_text(encoding="utf-8"))


def reset_database(db_path: Path = DB_PATH, seed_path: Path | None = None) -> dict[str, int]:
    """Drop and recreate all ERP tables from raw seed_data.json."""
    payload = load_seed_payload(seed_path)
    inv_rows: list[dict[str, object]] = payload["inventory"]  # type: ignore[assignment]
    po_rows: list[dict[str, object]] = payload["purchase_orders"]  # type: ignore[assignment]
    grn_rows: list[dict[str, object]] = payload["grns"]  # type: ignore[assignment]
    invoice_rows: list[dict[str, object]] = payload["invoices"]  # type: ignore[assignment]
    notice_rows: list[dict[str, object]] = payload["notices"]  # type: ignore[assignment]

    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE IF EXISTS audit_log")
        conn.execute("DROP TABLE IF EXISTS inventory")
        conn.execute("DROP TABLE IF EXISTS purchase_orders")
        conn.execute("DROP TABLE IF EXISTS grns")
        conn.execute("DROP TABLE IF EXISTS invoices")
        conn.execute("DROP TABLE IF EXISTS notices")
        conn.execute("DROP TABLE IF EXISTS meta")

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
                currency TEXT NOT NULL,
                status TEXT NOT NULL,
                edit_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE grns (
                grn_id TEXT PRIMARY KEY,
                po_id TEXT NOT NULL,
                sku TEXT NOT NULL,
                vendor TEXT NOT NULL,
                lot_id TEXT NOT NULL,
                received_qty INTEGER NOT NULL,
                damaged_qty INTEGER NOT NULL,
                lot_status TEXT NOT NULL,
                receipt_type TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE invoices (
                invoice_id TEXT PRIMARY KEY,
                po_id TEXT NOT NULL,
                grn_id TEXT NOT NULL,
                sku TEXT NOT NULL,
                vendor TEXT NOT NULL,
                billed_qty INTEGER NOT NULL,
                invoice_unit_price REAL NOT NULL,
                currency TEXT NOT NULL,
                record_type TEXT NOT NULL,
                approval_status TEXT NOT NULL,
                edit_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE notices (
                id TEXT PRIMARY KEY,
                display_order INTEGER NOT NULL,
                tag TEXT NOT NULL,
                tag_class TEXT NOT NULL,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                posted TEXT NOT NULL,
                body TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        conn.executemany(
            """
            INSERT INTO inventory (sku, name, available_qty, quarantine_qty, edit_count, updated_at)
            VALUES (?, ?, ?, ?, 0, NULL)
            """,
            [
                (r["sku"], r["name"], int(r["available_qty"]), int(r["quarantine_qty"]))
                for r in inv_rows
            ],
        )
        conn.executemany(
            """
            INSERT INTO purchase_orders (
                po_id, sku, vendor, ordered_qty, po_unit_price, currency, status, edit_count, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL)
            """,
            [
                (
                    r["po_id"],
                    r["sku"],
                    r["vendor"],
                    int(r["ordered_qty"]),
                    float(r["po_unit_price"]),
                    r["currency"],
                    r["status"],
                )
                for r in po_rows
            ],
        )
        conn.executemany(
            """
            INSERT INTO grns (
                grn_id, po_id, sku, vendor, lot_id, received_qty, damaged_qty, lot_status, receipt_type
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r["grn_id"],
                    r["po_id"],
                    r["sku"],
                    r["vendor"],
                    r["lot_id"],
                    int(r["received_qty"]),
                    int(r["damaged_qty"]),
                    r["lot_status"],
                    r["receipt_type"],
                )
                for r in grn_rows
            ],
        )
        conn.executemany(
            """
            INSERT INTO invoices (
                invoice_id, po_id, grn_id, sku, vendor, billed_qty,
                invoice_unit_price, currency, record_type, approval_status, edit_count, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)
            """,
            [
                (
                    r["invoice_id"],
                    r["po_id"],
                    r["grn_id"],
                    r["sku"],
                    r["vendor"],
                    int(r["billed_qty"]),
                    float(r["invoice_unit_price"]),
                    r["currency"],
                    r["record_type"],
                    r["approval_status"],
                )
                for r in invoice_rows
            ],
        )
        conn.executemany(
            """
            INSERT INTO notices (id, display_order, tag, tag_class, title, author, posted, body)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r["id"],
                    idx,
                    r["tag"],
                    r["tag_class"],
                    r["title"],
                    r["author"],
                    r["posted"],
                    r["body"],
                )
                for idx, r in enumerate(notice_rows)
            ],
        )
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                ("schema_version", "1.0"),
                ("module_count", "5"),
                ("per_page", "10"),
            ],
        )
        conn.commit()

    return {
        "inventory": len(inv_rows),
        "purchase_orders": len(po_rows),
        "grns": len(grn_rows),
        "invoices": len(invoice_rows),
        "notices": len(notice_rows),
    }


if __name__ == "__main__":
    counts = reset_database()
    print(
        f"Seeded {DB_PATH.name}: {counts['inventory']} SKUs, {counts['purchase_orders']} POs, "
        f"{counts['grns']} GRNs, {counts['invoices']} invoices, {counts['notices']} notices."
    )
