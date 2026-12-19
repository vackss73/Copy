"""Minimal Flask ERP Inventory Dashboard backed by SQLite (inventory.db)."""

from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3

from flask import Flask, flash, jsonify, redirect, render_template_string, request, url_for

from seed import reset_database

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "erp-inventory-dashboard-key")

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>ERP Inventory Dashboard</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 2rem 1rem;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: #f4f6f9;
      color: #1f2937;
    }
    .container {
      max-width: 980px;
      margin: 0 auto;
      background: #ffffff;
      border: 1px solid #e5e7eb;
      border-radius: 8px;
      padding: 1.75rem 2rem;
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
    }
    header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      border-bottom: 1px solid #e5e7eb;
      padding-bottom: 1rem;
      margin-bottom: 1.25rem;
    }
    h1 {
      margin: 0;
      font-size: 1.5rem;
      color: #111827;
    }
    .subtitle {
      font-size: 0.9rem;
      color: #6b7280;
    }
    .stats {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 1rem;
      margin-bottom: 1.5rem;
    }
    .stat-card {
      background: #f9fafb;
      border: 1px solid #e5e7eb;
      border-radius: 6px;
      padding: 0.85rem 1rem;
    }
    .stat-label {
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: #6b7280;
      margin-bottom: 0.25rem;
    }
    .stat-value {
      font-size: 1.35rem;
      font-weight: 600;
      color: #111827;
    }
    .flash {
      padding: 0.75rem 1rem;
      border-radius: 6px;
      margin-bottom: 1rem;
      font-size: 0.92rem;
      border: 1px solid transparent;
    }
    .flash-success {
      background: #ecfdf5;
      border-color: #a7f3d0;
      color: #065f46;
    }
    .flash-error {
      background: #fef2f2;
      border-color: #fecaca;
      color: #991b1b;
    }
    .flash-info {
      background: #eff6ff;
      border-color: #bfdbfe;
      color: #1e40af;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin-bottom: 1.25rem;
    }
    th, td {
      text-align: left;
      padding: 0.75rem 0.65rem;
      border-bottom: 1px solid #e5e7eb;
      vertical-align: middle;
      font-size: 0.92rem;
    }
    th {
      background: #f9fafb;
      font-weight: 600;
      color: #374151;
      font-size: 0.82rem;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }
    code.sku {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-weight: 600;
      background: #f3f4f6;
      padding: 0.15rem 0.4rem;
      border-radius: 4px;
      color: #111827;
    }
    input[type="number"] {
      width: 96px;
      padding: 0.4rem 0.5rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      font-size: 0.92rem;
    }
    input[type="number"]:focus {
      outline: 2px solid #2563eb;
      border-color: #2563eb;
    }
    button {
      cursor: pointer;
      border: none;
      border-radius: 4px;
      font-size: 0.88rem;
      font-weight: 500;
      padding: 0.45rem 0.85rem;
    }
    .btn-save {
      background: #e5e7eb;
      color: #111827;
    }
    .btn-save:hover {
      background: #d1d5db;
    }
    .actions-bar {
      display: flex;
      justify-content: flex-end;
      align-items: center;
      gap: 0.75rem;
    }
    .btn-primary {
      background: #2563eb;
      color: #ffffff;
      padding: 0.6rem 1.2rem;
      font-size: 0.95rem;
    }
    .btn-primary:hover {
      background: #1d4ed8;
    }
    .muted {
      color: #6b7280;
      font-size: 0.84rem;
    }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>ERP Inventory Dashboard</h1>
      <span class="subtitle">Warehouse Stock Management</span>
    </header>

    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}
        {% for category, message in messages %}
          <div class="flash flash-{{ category }}" role="alert">{{ message }}</div>
        {% endfor %}
      {% endif %}
    {% endwith %}

    <div class="stats">
      <div class="stat-card">
        <div class="stat-label">Total SKUs</div>
        <div class="stat-value">{{ items|length }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Total Stock Units</div>
        <div class="stat-value">{{ total_units }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">SKUs Adjusted</div>
        <div class="stat-value">{{ adjusted_skus }}</div>
      </div>
    </div>

    <form method="POST" action="{{ url_for('save_changes') }}">
      <table>
        <thead>
          <tr>
            <th>SKU</th>
            <th>Product Name</th>
            <th>Category</th>
            <th>Bin</th>
            <th>Stock Quantity</th>
            <th>Last Updated</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {% for item in items %}
          <tr data-sku="{{ item['sku'] }}">
            <td><code class="sku">{{ item['sku'] }}</code></td>
            <td>{{ item['name'] }}</td>
            <td>{{ item['category'] }}</td>
            <td>{{ item['location'] }}</td>
            <td>
              <input
                type="number"
                id="qty-{{ item['sku'] }}"
                name="qty_{{ item['sku'] }}"
                value="{{ item['quantity'] }}"
                min="0"
                step="1"
                required
                aria-label="Stock quantity for {{ item['sku'] }}"
              >
            </td>
            <td class="muted">{{ item['updated_at'] or 'Initial Seed' }}</td>
            <td>
              <button type="submit" class="btn-save" name="save_sku" value="{{ item['sku'] }}">
                Save
              </button>
            </td>
          </tr>
          {% endfor %}
        </tbody>
      </table>

      <div class="actions-bar">
        <button type="submit" class="btn-primary" name="action" value="save_all">
          Save All Changes
        </button>
      </div>
    </form>
  </div>
</body>
</html>
"""


def get_connection() -> sqlite3.Connection:
    """Open a SQLite connection configured with row access by column name."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_database() -> None:
    """Initialize inventory.db with seeded data if missing or uninitialized."""
    if not DB_PATH.exists():
        reset_database(DB_PATH)
        return
    with closing(get_connection()) as conn:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'inventory'"
        ).fetchone()
    if table is None:
        reset_database(DB_PATH)


def _apply_quantity_updates(proposed_by_sku: dict[str, str]) -> tuple[str, str]:
    """Validate and persist any changed SKU quantities in a single transaction."""
    ensure_database()
    with closing(get_connection()) as conn, conn:
        rows = conn.execute("SELECT sku, quantity FROM inventory").fetchall()
        current_by_sku = {row["sku"]: row["quantity"] for row in rows}

        updates: list[tuple[int, str, str]] = []
        summaries: list[str] = []
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")

        for sku, raw_value in proposed_by_sku.items():
            if sku not in current_by_sku:
                return "error", f"Unknown SKU: {sku}."
            cleaned = raw_value.strip()
            if cleaned.startswith("-") and cleaned[1:].isdigit():
                return "error", f"Invalid quantity for {sku}: stock cannot be negative."
            if not cleaned.isdigit():
                return "error", f"Invalid quantity for {sku}: '{raw_value}' must be a whole number."
            new_qty = int(cleaned)

            old_qty = current_by_sku[sku]
            if new_qty != old_qty:
                updates.append((new_qty, now_utc, sku))
                summaries.append(f"{sku} ({old_qty} -> {new_qty})")

        if not updates:
            return "info", "No stock quantity changes detected."

        conn.executemany(
            """
            UPDATE inventory
            SET quantity = ?, edit_count = edit_count + 1, updated_at = ?
            WHERE sku = ?
            """,
            updates,
        )
        return "success", "Saved stock updates: " + ", ".join(summaries) + "."


@app.get("/")
def index():
    """Render the ERP Inventory Dashboard."""
    ensure_database()
    with closing(get_connection()) as conn:
        items = conn.execute(
            """
            SELECT sku, name, category, location, quantity, edit_count, updated_at
            FROM inventory
            ORDER BY sku ASC
            """
        ).fetchall()
    total_units = sum(item["quantity"] for item in items)
    adjusted_skus = sum(1 for item in items if item["edit_count"] > 0)
    return render_template_string(
        DASHBOARD_HTML,
        items=items,
        total_units=total_units,
        adjusted_skus=adjusted_skus,
    )


@app.post("/save")
def save_changes():
    """Save modified stock quantities submitted from the dashboard form."""
    proposed = {
        key[len("qty_"):]: value
        for key, value in request.form.items()
        if key.startswith("qty_")
    }
    category, message = _apply_quantity_updates(proposed)
    flash(message, category)
    return redirect(url_for("index"))


@app.post("/update/<sku>")
def update_single(sku: str):
    """Save a single SKU stock quantity update."""
    raw_qty = request.form.get("quantity")
    if raw_qty is None:
        flash(f"Missing quantity value for {sku}.", "error")
        return redirect(url_for("index"))
    category, message = _apply_quantity_updates({sku: raw_qty})
    flash(message, category)
    return redirect(url_for("index"))


@app.get("/health")
def health():
    """Health check endpoint."""
    ensure_database()
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    ensure_database()
    app.run(host="0.0.0.0", port=5000, debug=False)
