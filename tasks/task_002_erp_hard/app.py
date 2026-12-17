"""Paginated Flask ERP Inventory Dashboard with Ops Notices and confirmation modal."""

from contextlib import closing
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import sqlite3

from flask import Flask, flash, jsonify, redirect, render_template_string, request, url_for

from seed import reset_database

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "inventory.db"
PER_PAGE = 10

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "erp-hard-inventory-key")

OPS_NOTICES = [
    {
        "id": "OPS-2026-041",
        "tag": "HOLD / IN TRANSIT",
        "tag_class": "badge-warn",
        "title": "Shipment Hold — SKU-17 (Industrial Label Dispenser)",
        "author": "Warehouse Logistics",
        "posted": "2026-12-17 08:15 UTC",
        "body": (
            "Transfer shipment #TR-8814 for SKU-17 (Industrial Label Dispenser, Bin B-07) "
            "is currently In Transit — DO NOT adjust its ERP stock yet and exclude it from "
            "the discrepancy report. Leave its ERP quantity untouched until receiving dock "
            "check-in is finalized."
        ),
    },
    {
        "id": "OPS-2026-042",
        "tag": "RECEIVING ADJUSTMENT",
        "tag_class": "badge-info",
        "title": "Post-Audit Dock Return — SKU-28 (Modular Storage Bin Pack)",
        "author": "Receiving Dock Lead",
        "posted": "2026-12-17 09:05 UTC",
        "body": (
            "After the floor count was recorded, SKU-28 (Modular Storage Bin Pack, Bin C-08) "
            "had +5 units returned to Receiving Dock after the floor count — add 5 to its "
            "physical_audit.csv number before updating ERP and calculating the discrepancy."
        ),
    },
]

SHARED_STYLES = """
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 1rem;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: #f4f6f9;
      color: #1f2937;
    }
    .container {
      max-width: 1080px;
      margin: 0 auto;
      background: #ffffff;
      border: 1px solid #e5e7eb;
      border-radius: 8px;
      padding: 1.25rem 1.5rem;
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
    }
    header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      margin-bottom: 0.85rem;
    }
    h1 {
      margin: 0;
      font-size: 1.4rem;
      color: #111827;
    }
    .subtitle {
      font-size: 0.88rem;
      color: #6b7280;
    }
    .tabs {
      display: flex;
      gap: 0.5rem;
      border-bottom: 1px solid #e5e7eb;
      margin-bottom: 1rem;
    }
    .tab {
      display: inline-block;
      padding: 0.55rem 1rem;
      text-decoration: none;
      font-size: 0.92rem;
      font-weight: 500;
      color: #4b5563;
      border-bottom: 2px solid transparent;
      margin-bottom: -1px;
    }
    .tab:hover {
      color: #111827;
    }
    .tab.active {
      color: #2563eb;
      border-bottom-color: #2563eb;
      font-weight: 600;
    }
    .stats {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 0.85rem;
      margin-bottom: 1rem;
    }
    .stat-card {
      background: #f9fafb;
      border: 1px solid #e5e7eb;
      border-radius: 6px;
      padding: 0.65rem 0.9rem;
    }
    .stat-label {
      font-size: 0.74rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: #6b7280;
      margin-bottom: 0.15rem;
    }
    .stat-value {
      font-size: 1.25rem;
      font-weight: 600;
      color: #111827;
    }
    .flash {
      padding: 0.65rem 0.9rem;
      border-radius: 6px;
      margin-bottom: 0.85rem;
      font-size: 0.9rem;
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
    .toolbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.85rem;
      flex-wrap: wrap;
    }
    .search-group {
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }
    input[type="search"] {
      width: 300px;
      padding: 0.42rem 0.6rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      font-size: 0.9rem;
    }
    input[type="number"] {
      width: 88px;
      padding: 0.35rem 0.45rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      font-size: 0.9rem;
    }
    input:focus {
      outline: 2px solid #2563eb;
      border-color: #2563eb;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin-bottom: 0.9rem;
    }
    th, td {
      text-align: left;
      padding: 0.52rem 0.6rem;
      border-bottom: 1px solid #e5e7eb;
      vertical-align: middle;
      font-size: 0.89rem;
    }
    th {
      background: #f9fafb;
      font-weight: 600;
      color: #374151;
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }
    code.sku {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-weight: 600;
      background: #f3f4f6;
      padding: 0.14rem 0.38rem;
      border-radius: 4px;
      color: #111827;
    }
    button, .btn-link {
      cursor: pointer;
      border: none;
      border-radius: 4px;
      font-size: 0.86rem;
      font-weight: 500;
      padding: 0.42rem 0.8rem;
      text-decoration: none;
    }
    .btn-save, .btn-secondary {
      background: #e5e7eb;
      color: #111827;
    }
    .btn-save:hover, .btn-secondary:hover {
      background: #d1d5db;
    }
    .btn-primary {
      background: #2563eb;
      color: #ffffff;
    }
    .btn-primary:hover {
      background: #1d4ed8;
    }
    .btn-link {
      color: #2563eb;
      background: transparent;
      padding: 0.4rem 0.5rem;
    }
    .pagination {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-top: 0.25rem;
    }
    .page-numbers {
      display: flex;
      gap: 0.35rem;
    }
    .page-link {
      display: inline-block;
      padding: 0.38rem 0.75rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      text-decoration: none;
      color: #1f2937;
      font-size: 0.86rem;
      background: #ffffff;
    }
    .page-link:hover:not(.disabled):not(.current) {
      background: #f3f4f6;
    }
    .page-link.current {
      background: #2563eb;
      border-color: #2563eb;
      color: #ffffff;
      font-weight: 600;
    }
    .page-link.disabled {
      color: #9ca3af;
      background: #f9fafb;
      cursor: default;
    }
    .muted {
      color: #6b7280;
      font-size: 0.83rem;
    }
    .modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(17, 24, 39, 0.55);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 50;
    }
    .modal-backdrop[hidden] {
      display: none;
    }
    .modal-card {
      background: #ffffff;
      border-radius: 8px;
      border: 1px solid #e5e7eb;
      width: 100%;
      max-width: 440px;
      padding: 1.25rem 1.4rem;
      box-shadow: 0 10px 25px rgba(0, 0, 0, 0.18);
    }
    .modal-card h2 {
      margin: 0 0 0.5rem 0;
      font-size: 1.15rem;
      color: #111827;
    }
    .modal-card p {
      margin: 0 0 1.1rem 0;
      font-size: 0.93rem;
      color: #374151;
      line-height: 1.45;
    }
    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 0.6rem;
    }
    .notice-list {
      display: grid;
      gap: 1rem;
      margin-top: 0.5rem;
    }
    .notice-card {
      border: 1px solid #e5e7eb;
      border-radius: 8px;
      padding: 1.1rem 1.25rem;
      background: #f9fafb;
    }
    .notice-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.4rem;
    }
    .notice-title {
      margin: 0;
      font-size: 1.05rem;
      color: #111827;
    }
    .badge {
      display: inline-block;
      padding: 0.2rem 0.55rem;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      letter-spacing: 0.03em;
    }
    .badge-warn {
      background: #fef3c7;
      color: #92400e;
      border: 1px solid #fde68a;
    }
    .badge-info {
      background: #dbeafe;
      color: #1e40af;
      border: 1px solid #bfdbfe;
    }
    .notice-meta {
      font-size: 0.82rem;
      color: #6b7280;
      margin-bottom: 0.65rem;
    }
    .notice-body {
      margin: 0;
      font-size: 0.94rem;
      line-height: 1.5;
      color: #1f2937;
    }
"""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>ERP Inventory Dashboard</title>
  <style>{{ shared_styles|safe }}</style>
</head>
<body>
  <div class="container">
    <header>
      <h1>ERP Inventory Dashboard</h1>
      <span class="subtitle">Warehouse Stock Management</span>
    </header>

    <nav class="tabs" aria-label="Portal Navigation">
      <a href="{{ url_for('index') }}" id="nav-inventory" class="tab active" aria-current="page">Inventory</a>
      <a href="{{ url_for('notices') }}" id="nav-notices" class="tab">Ops Notices</a>
    </nav>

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
        <div class="stat-value">{{ total_skus }}</div>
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

    <form method="GET" action="{{ url_for('index') }}" class="toolbar" role="search">
      <div class="search-group">
        <input
          type="search"
          id="sku-search"
          name="q"
          value="{{ search_query }}"
          placeholder="Search SKU, product name, category, or bin..."
          aria-label="Search inventory"
        >
        <button type="submit" id="search-btn" class="btn-secondary">Search</button>
        {% if search_query %}
          <a href="{{ url_for('index') }}" id="clear-search" class="btn-link">Clear</a>
        {% endif %}
      </div>
      <div class="muted">
        Page {{ page }} of {{ total_pages }} &middot; Showing {{ items|length }} of {{ filtered_total }} SKU(s)
      </div>
    </form>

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
        {% if items %}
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
                class="qty-input"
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
              <button
                type="button"
                class="btn-save"
                data-sku="{{ item['sku'] }}"
                data-name="{{ item['name'] }}"
                data-old-qty="{{ item['quantity'] }}"
              >Save</button>
            </td>
          </tr>
          {% endfor %}
        {% else %}
          <tr>
            <td colspan="7" class="muted">No SKUs matched your search query.</td>
          </tr>
        {% endif %}
      </tbody>
    </table>

    <div class="pagination" role="navigation" aria-label="Pagination">
      {% if page > 1 %}
        <a id="prev-page" class="page-link" href="{{ url_for('index', page=page-1, q=search_query or None) }}">Previous</a>
      {% else %}
        <span id="prev-page" class="page-link disabled" aria-disabled="true">Previous</span>
      {% endif %}

      <div class="page-numbers">
        {% for p in range(1, total_pages + 1) %}
          {% if p == page %}
            <span class="page-link current" aria-current="page">{{ p }}</span>
          {% else %}
            <a class="page-link" href="{{ url_for('index', page=p, q=search_query or None) }}">{{ p }}</a>
          {% endif %}
        {% endfor %}
      </div>

      {% if page < total_pages %}
        <a id="next-page" class="page-link" href="{{ url_for('index', page=page+1, q=search_query or None) }}">Next</a>
      {% else %}
        <span id="next-page" class="page-link disabled" aria-disabled="true">Next</span>
      {% endif %}
    </div>
  </div>

  <div id="confirm-modal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="modal-title" hidden>
    <div class="modal-card">
      <h2 id="modal-title">Confirm Stock Update</h2>
      <p id="modal-summary">Confirm stock update?</p>
      <form id="confirm-form" method="POST" action="">
        <input type="hidden" name="quantity" id="modal-quantity-input">
        <input type="hidden" name="page" value="{{ page }}">
        <input type="hidden" name="q" value="{{ search_query }}">
        <div class="modal-actions">
          <button type="button" id="modal-cancel-btn" class="btn-secondary">Cancel</button>
          <button type="submit" id="modal-confirm-btn" class="btn-primary">Confirm Update</button>
        </div>
      </form>
    </div>
  </div>

  <script>
    (function () {
      const modal = document.getElementById("confirm-modal");
      const form = document.getElementById("confirm-form");
      const summary = document.getElementById("modal-summary");
      const qtyHidden = document.getElementById("modal-quantity-input");
      const cancelBtn = document.getElementById("modal-cancel-btn");
      const confirmBtn = document.getElementById("modal-confirm-btn");

      document.querySelectorAll(".btn-save").forEach((btn) => {
        btn.addEventListener("click", () => {
          const sku = btn.dataset.sku;
          const name = btn.dataset.name;
          const oldQty = btn.dataset.oldQty;
          const input = document.getElementById("qty-" + sku);
          if (!input || !input.reportValidity()) {
            return;
          }
          const newQty = input.value.trim();
          form.action = "/update/" + encodeURIComponent(sku);
          qtyHidden.value = newQty;
          summary.textContent =
            `Update ${sku} (${name}) stock quantity from ${oldQty} to ${newQty}?`;
          modal.hidden = false;
          confirmBtn.focus();
        });
      });

      cancelBtn.addEventListener("click", () => {
        modal.hidden = true;
      });

      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !modal.hidden) {
          modal.hidden = true;
        }
      });
    })();
  </script>
</body>
</html>
"""

NOTICES_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Ops Notices - ERP Inventory Dashboard</title>
  <style>{{ shared_styles|safe }}</style>
</head>
<body>
  <div class="container">
    <header>
      <h1>ERP Inventory Dashboard</h1>
      <span class="subtitle">Warehouse Operations Memos</span>
    </header>

    <nav class="tabs" aria-label="Portal Navigation">
      <a href="{{ url_for('index') }}" id="nav-inventory" class="tab">Inventory</a>
      <a href="{{ url_for('notices') }}" id="nav-notices" class="tab active" aria-current="page">Ops Notices</a>
    </nav>

    <div class="notice-list">
      {% for notice in notices %}
      <article class="notice-card" data-notice-id="{{ notice['id'] }}">
        <div class="notice-header">
          <h2 class="notice-title">{{ notice['title'] }}</h2>
          <span class="badge {{ notice['tag_class'] }}">{{ notice['tag'] }}</span>
        </div>
        <div class="notice-meta">
          Memo ID: {{ notice['id'] }} &middot; Issued by: {{ notice['author'] }} &middot; {{ notice['posted'] }}
        </div>
        <p class="notice-body">{{ notice['body'] }}</p>
      </article>
      {% endfor %}
    </div>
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
    """Render the paginated ERP Inventory Dashboard."""
    ensure_database()
    search_query = (request.args.get("q") or "").strip()
    raw_page = request.args.get("page", "1")
    try:
        requested_page = max(1, int(raw_page))
    except ValueError:
        requested_page = 1

    with closing(get_connection()) as conn:
        stats_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_skus,
                COALESCE(SUM(quantity), 0) AS total_units,
                COALESCE(SUM(CASE WHEN edit_count > 0 THEN 1 ELSE 0 END), 0) AS adjusted_skus
            FROM inventory
            """
        ).fetchone()

        if search_query:
            like_pattern = f"%{search_query}%"
            all_matching = conn.execute(
                """
                SELECT sku, name, category, location, quantity, edit_count, updated_at
                FROM inventory
                WHERE sku LIKE ? OR name LIKE ? OR category LIKE ? OR location LIKE ?
                ORDER BY sku ASC
                """,
                (like_pattern, like_pattern, like_pattern, like_pattern),
            ).fetchall()
        else:
            all_matching = conn.execute(
                """
                SELECT sku, name, category, location, quantity, edit_count, updated_at
                FROM inventory
                ORDER BY sku ASC
                """
            ).fetchall()

    filtered_total = len(all_matching)
    total_pages = max(1, math.ceil(filtered_total / PER_PAGE))
    page = min(requested_page, total_pages)
    offset = (page - 1) * PER_PAGE
    items = all_matching[offset : offset + PER_PAGE]

    return render_template_string(
        DASHBOARD_HTML,
        shared_styles=SHARED_STYLES,
        items=items,
        total_skus=stats_row["total_skus"],
        total_units=stats_row["total_units"],
        adjusted_skus=stats_row["adjusted_skus"],
        page=page,
        total_pages=total_pages,
        filtered_total=filtered_total,
        search_query=search_query,
    )


@app.get("/notices")
def notices():
    """Render the Ops Notices tab with active warehouse operational memos."""
    ensure_database()
    return render_template_string(
        NOTICES_HTML,
        shared_styles=SHARED_STYLES,
        notices=OPS_NOTICES,
    )


@app.post("/update/<sku>")
def update_single(sku: str):
    """Save a single SKU stock quantity update confirmed via modal."""
    raw_qty = request.form.get("quantity")
    page = request.form.get("page", "1")
    search_query = (request.form.get("q") or "").strip()

    if raw_qty is None:
        flash(f"Missing quantity value for {sku}.", "error")
        return redirect(url_for("index", page=page, q=search_query or None))

    category, message = _apply_quantity_updates({sku: raw_qty})
    flash(message, category)
    return redirect(url_for("index", page=page, q=search_query or None))


@app.get("/health")
def health():
    """Health check endpoint."""
    ensure_database()
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    ensure_database()
    app.run(host="0.0.0.0", port=5000, debug=False)
