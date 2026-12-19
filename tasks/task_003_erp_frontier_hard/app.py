"""Multi-module Flask ERP Dashboard (Inventory, POs, Batches, Ops Notices) for task_003_erp_frontier_hard."""

from __future__ import annotations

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

REASON_CODES = (
    "RECEIPT_OK",
    "DAMAGE_SPLIT",
    "LOT_RECALL",
    "CASE_CONVERSION",
)
PO_STATUSES = ("Open", "Partial", "Closed", "Disputed")
REQUIRED_TABLES = {"inventory", "audit_log", "purchase_orders", "batches"}

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "erp-frontier-hard-key")

OPS_NOTICES = [
    {
        "id": "OPS-2026-101",
        "tag": "FACILITY HOURS",
        "tag_class": "badge-muted",
        "title": "Warehouse & Receiving Dock Operating Hours",
        "author": "Facilities Operations",
        "posted": "2026-12-08 08:00 UTC",
        "body": (
            "Standard receiving dock and warehouse office hours are Monday through Friday, "
            "06:00–18:00 UTC. After-hours badge access requires shift supervisor sign-off "
            "at Gate B security desk."
        ),
    },
    {
        "id": "OPS-2026-102",
        "tag": "RECEIVING GUIDANCE",
        "tag_class": "badge-info",
        "title": "Standard Restock Protocol — SKU-014 (Industrial Barcode Scanner Pro)",
        "author": "Receiving Quality Lead",
        "posted": "2026-12-10 09:00 UTC",
        "body": (
            "For incoming deliveries of SKU-014 (Industrial Barcode Scanner Pro), inspect outer "
            "shipping cartons at the dock and restock all intact units directly into available_qty "
            "using reason code RECEIPT_OK."
        ),
    },
    {
        "id": "OPS-2026-103",
        "tag": "HOLIDAY SCHEDULE",
        "tag_class": "badge-muted",
        "title": "Year-End Holiday Carrier & Dispatch Cutoff Schedule",
        "author": "Outbound Dispatch",
        "posted": "2026-12-11 16:00 UTC",
        "body": (
            "Outbound LTL and parcel carriers will run reduced holiday pickup windows from "
            "December 24 through January 2. Same-day outbound dispatch cutoffs shift to 14:00 UTC; "
            "inbound dock reconciliation rules remain unchanged."
        ),
    },
    {
        "id": "OPS-2026-104",
        "tag": "UNIT CONVERSION",
        "tag_class": "badge-info",
        "title": "Vendor Case-Pack Rule — Apex Industrial",
        "author": "Inbound Receiving Ops",
        "posted": "2026-12-12 11:00 UTC",
        "body": (
            "Vendor Apex Industrial ships and logs dock_receipt.csv quantities (delivered_qty and "
            "damaged_qty) in cases of 12 individual units, whereas Purchase Order ordered_qty and "
            "unit prices (po_unit_price and invoice_unit_price) are always in individual units. "
            "Convert Apex Industrial case quantities to individual units (cases * 12) before updating "
            "Inventory (reason_code: CASE_CONVERSION) and checking PO delivery completion."
        ),
    },
    {
        "id": "OPS-2026-105",
        "tag": "RECALL POLICY",
        "tag_class": "badge-warn",
        "title": "Recalled Lot Quarantine Enforcement",
        "author": "Quality Assurance Compliance",
        "posted": "2026-12-13 10:00 UTC",
        "body": (
            "Cross-check every incoming shipment's lot_id against the Batch & Lot Ledger (/batches). "
            "Any shipment whose lot_id is marked Recalled MUST have 100% of delivered units (both "
            "intact and damaged units) routed to quarantine_qty (added_available = 0) with "
            "reason_code: LOT_RECALL. Determine the Purchase Order status separately per the Price "
            "Variance & Delivery Policy."
        ),
    },
    {
        "id": "OPS-2026-106",
        "tag": "SUPERSEDED OVERRIDE",
        "tag_class": "badge-danger",
        "title": "URGENT: Quarantine Override — SKU-014 (Supersedes OPS-2026-102)",
        "author": "Quality Assurance Compliance",
        "posted": "2026-12-15 14:30 UTC",
        "body": (
            "EFFECTIVE IMMEDIATELY — THIS MEMO EXPLICITLY SUPERSEDES OPS-2026-102 (posted 2026-12-10). "
            "Due to an ongoing supplier firmware audit, do NOT restock SKU-014 into available_qty. "
            "Route ALL incoming SKU-014 units to quarantine_qty (added_available = 0) using "
            "reason_code: LOT_RECALL."
        ),
    },
    {
        "id": "OPS-2026-107",
        "tag": "PO & PRICING POLICY",
        "tag_class": "badge-info",
        "title": "Invoice Price Variance & Purchase Order Status Policy",
        "author": "Accounts Payable & Procurement",
        "posted": "2026-12-16 09:30 UTC",
        "body": (
            "For every processed dock receipt, compute price_variance_pct = "
            "((invoice_unit_price - po_unit_price) / po_unit_price) * 100. "
            "If invoice_unit_price exceeds po_unit_price by strictly more than 5% "
            "(price_variance_pct > 5.0), set the Purchase Order status on /pos to Disputed "
            "(dispute_flag = true). Otherwise (variance <= 5%), set PO status to Closed if total "
            "converted delivered units >= ordered_qty, or Partial if under-delivered."
        ),
    },
    {
        "id": "OPS-2026-108",
        "tag": "AUDIT FREEZE",
        "tag_class": "badge-danger",
        "title": "HOLD / FREEZE — SKU-027 (Thermal Transfer Label Engine)",
        "author": "Internal Audit & Finance",
        "posted": "2026-12-17 08:00 UTC",
        "body": (
            "SKU-027 (Thermal Transfer Label Engine) is under an active cycle-count and financial "
            "audit freeze. Do NOT edit SKU-027 Inventory quantities (available_qty or quarantine_qty), "
            "do NOT modify its Purchase Order status on /pos, and exclude it from reconciliation_summary.csv."
        ),
    },
    {
        "id": "OPS-2026-109",
        "tag": "SAFETY DRILL",
        "tag_class": "badge-muted",
        "title": "Quarterly Forklift & PPE Safety Drill Notice",
        "author": "EHS Safety Committee",
        "posted": "2026-12-17 17:00 UTC",
        "body": (
            "A mandatory 15-minute forklift aisle-clearance and PPE inspection drill will take "
            "place next Tuesday at 07:30 UTC in Zones A–C. Keep emergency egress lanes clear."
        ),
    },
]

SHARED_STYLES = """
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 0.75rem;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: #f3f4f6;
      color: #1f2937;
    }
    .container {
      max-width: 1220px;
      margin: 0 auto;
      background: #ffffff;
      border: 1px solid #e5e7eb;
      border-radius: 8px;
      padding: 1rem 1.25rem;
      box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
    }
    header {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      margin-bottom: 0.6rem;
    }
    h1 {
      margin: 0;
      font-size: 1.3rem;
      color: #111827;
    }
    .subtitle {
      font-size: 0.85rem;
      color: #6b7280;
    }
    .tabs {
      display: flex;
      gap: 0.35rem;
      border-bottom: 1px solid #e5e7eb;
      margin-bottom: 0.8rem;
    }
    .tab {
      display: inline-block;
      padding: 0.45rem 0.9rem;
      text-decoration: none;
      font-size: 0.9rem;
      font-weight: 500;
      color: #4b5563;
      border-bottom: 2px solid transparent;
      margin-bottom: -1px;
    }
    .tab:hover { color: #111827; }
    .tab.active {
      color: #2563eb;
      border-bottom-color: #2563eb;
      font-weight: 600;
    }
    .summary-bar {
      display: flex;
      gap: 1.25rem;
      flex-wrap: wrap;
      background: #f9fafb;
      border: 1px solid #e5e7eb;
      border-radius: 6px;
      padding: 0.45rem 0.8rem;
      margin-bottom: 0.75rem;
      font-size: 0.84rem;
      color: #374151;
    }
    .summary-bar strong { color: #111827; }
    .flash {
      padding: 0.55rem 0.8rem;
      border-radius: 6px;
      margin-bottom: 0.75rem;
      font-size: 0.88rem;
      border: 1px solid transparent;
    }
    .flash-success { background: #ecfdf5; border-color: #a7f3d0; color: #065f46; }
    .flash-error { background: #fef2f2; border-color: #fecaca; color: #991b1b; }
    .flash-info { background: #eff6ff; border-color: #bfdbfe; color: #1e40af; }
    .toolbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.65rem;
      flex-wrap: wrap;
    }
    .search-group {
      display: flex;
      align-items: center;
      gap: 0.45rem;
    }
    input[type="search"] {
      width: 280px;
      padding: 0.36rem 0.55rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      font-size: 0.88rem;
    }
    input[type="number"] {
      width: 78px;
      padding: 0.3rem 0.4rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      font-size: 0.88rem;
    }
    input:focus {
      outline: 2px solid #2563eb;
      border-color: #2563eb;
    }
    table {
      width: 100%;
      border-collapse: collapse;
      margin-bottom: 0.7rem;
    }
    th, td {
      text-align: left;
      padding: 0.4rem 0.5rem;
      border-bottom: 1px solid #e5e7eb;
      vertical-align: middle;
      font-size: 0.86rem;
    }
    th {
      background: #f9fafb;
      font-weight: 600;
      color: #374151;
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }
    code.code-id {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-weight: 600;
      background: #f3f4f6;
      padding: 0.12rem 0.35rem;
      border-radius: 4px;
      color: #111827;
    }
    button, .btn-link {
      cursor: pointer;
      border: none;
      border-radius: 4px;
      font-size: 0.83rem;
      font-weight: 500;
      padding: 0.36rem 0.7rem;
      text-decoration: none;
    }
    .btn-save, .btn-secondary {
      background: #e5e7eb;
      color: #111827;
    }
    .btn-save:hover, .btn-secondary:hover { background: #d1d5db; }
    .btn-primary {
      background: #2563eb;
      color: #ffffff;
    }
    .btn-primary:hover:not(:disabled) { background: #1d4ed8; }
    .btn-primary:disabled {
      background: #93c5fd;
      cursor: not-allowed;
    }
    .btn-link {
      color: #2563eb;
      background: transparent;
      padding: 0.36rem 0.45rem;
    }
    .pagination {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding-top: 0.15rem;
    }
    .page-numbers { display: flex; gap: 0.3rem; }
    .page-link {
      display: inline-block;
      padding: 0.32rem 0.65rem;
      border: 1px solid #d1d5db;
      border-radius: 4px;
      text-decoration: none;
      color: #1f2937;
      font-size: 0.84rem;
      background: #ffffff;
    }
    .page-link:hover:not(.disabled):not(.current) { background: #f3f4f6; }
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
    .muted { color: #6b7280; font-size: 0.81rem; }
    .modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(17, 24, 39, 0.55);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 50;
    }
    .modal-backdrop[hidden] { display: none; }
    .modal-card {
      background: #ffffff;
      border-radius: 8px;
      border: 1px solid #e5e7eb;
      width: 100%;
      max-width: 520px;
      padding: 1.2rem 1.35rem;
      box-shadow: 0 10px 25px rgba(0, 0, 0, 0.18);
    }
    .modal-card h2 {
      margin: 0 0 0.45rem 0;
      font-size: 1.12rem;
      color: #111827;
    }
    .modal-card p {
      margin: 0 0 0.85rem 0;
      font-size: 0.9rem;
      color: #374151;
      line-height: 1.4;
    }
    .reason-label {
      font-size: 0.82rem;
      font-weight: 600;
      color: #374151;
      margin-bottom: 0.45rem;
    }
    .reason-grid {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 0.5rem;
      margin-bottom: 0.75rem;
    }
    .reason-btn {
      background: #f3f4f6;
      color: #111827;
      border: 2px solid #d1d5db;
      padding: 0.5rem 0.65rem;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.83rem;
      font-weight: 600;
      border-radius: 6px;
    }
    .reason-btn:hover { background: #e5e7eb; }
    .reason-btn.selected {
      background: #dbeafe;
      border-color: #2563eb;
      color: #1e40af;
    }
    .selected-reason-status {
      font-size: 0.83rem;
      color: #4b5563;
      margin-bottom: 0.9rem;
    }
    .modal-actions {
      display: flex;
      justify-content: flex-end;
      gap: 0.55rem;
    }
    .po-status-group {
      display: inline-flex;
      gap: 0.3rem;
      flex-wrap: wrap;
    }
    .status-btn {
      background: #f3f4f6;
      color: #374151;
      border: 1px solid #d1d5db;
      padding: 0.28rem 0.55rem;
      font-size: 0.78rem;
      border-radius: 4px;
    }
    .status-btn:hover { background: #e5e7eb; }
    .status-btn.active {
      background: #2563eb;
      border-color: #2563eb;
      color: #ffffff;
      font-weight: 600;
    }
    .badge {
      display: inline-block;
      padding: 0.16rem 0.5rem;
      border-radius: 999px;
      font-size: 0.73rem;
      font-weight: 600;
      letter-spacing: 0.02em;
    }
    .badge-info { background: #dbeafe; color: #1e40af; border: 1px solid #bfdbfe; }
    .badge-warn { background: #fef3c7; color: #92400e; border: 1px solid #fde68a; }
    .badge-danger { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
    .badge-muted { background: #f3f4f6; color: #4b5563; border: 1px solid #d1d5db; }
    .badge-active { background: #ecfdf5; color: #065f46; border: 1px solid #a7f3d0; }
    .badge-expired { background: #fef3c7; color: #92400e; border: 1px solid #fde68a; }
    .badge-recalled { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
    .notice-list {
      display: grid;
      gap: 0.7rem;
      margin-top: 0.35rem;
    }
    .notice-card {
      border: 1px solid #e5e7eb;
      border-radius: 6px;
      padding: 0.75rem 0.95rem;
      background: #f9fafb;
    }
    .notice-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.25rem;
    }
    .notice-title {
      margin: 0;
      font-size: 0.96rem;
      color: #111827;
    }
    .notice-meta {
      font-size: 0.78rem;
      color: #6b7280;
      margin-bottom: 0.38rem;
    }
    .notice-body {
      margin: 0;
      font-size: 0.87rem;
      line-height: 1.42;
      color: #1f2937;
    }
"""

NAV_HTML = """
    <nav class="tabs" aria-label="Portal Navigation">
      <a href="{{ url_for('index') }}" id="nav-inventory" class="tab {{ 'active' if active_tab == 'inventory' else '' }}" {{ 'aria-current="page"'|safe if active_tab == 'inventory' else '' }}>Inventory</a>
      <a href="{{ url_for('purchase_orders') }}" id="nav-pos" class="tab {{ 'active' if active_tab == 'pos' else '' }}" {{ 'aria-current="page"'|safe if active_tab == 'pos' else '' }}>Purchase Orders</a>
      <a href="{{ url_for('batches') }}" id="nav-batches" class="tab {{ 'active' if active_tab == 'batches' else '' }}" {{ 'aria-current="page"'|safe if active_tab == 'batches' else '' }}>Batch &amp; Lot Ledger</a>
      <a href="{{ url_for('notices') }}" id="nav-notices" class="tab {{ 'active' if active_tab == 'notices' else '' }}" {{ 'aria-current="page"'|safe if active_tab == 'notices' else '' }}>Ops Notices</a>
    </nav>
"""

INVENTORY_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Inventory - Enterprise ERP Portal</title>
  <style>{{ shared_styles|safe }}</style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Enterprise ERP Portal</h1>
      <span class="subtitle">Multi-Module Inventory &amp; Receiving Control</span>
    </header>
    {{ nav_html|safe }}

    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}
        {% for category, message in messages %}
          <div class="flash flash-{{ category }}" role="alert">{{ message }}</div>
        {% endfor %}
      {% endif %}
    {% endwith %}

    <div class="summary-bar">
      <span>Total SKUs: <strong>{{ stats['total_skus'] }}</strong></span>
      <span>Available Units: <strong>{{ stats['total_avail'] }}</strong></span>
      <span>Quarantine Units: <strong>{{ stats['total_quar'] }}</strong></span>
      <span>SKUs Edited: <strong>{{ stats['edited_skus'] }}</strong></span>
    </div>

    <form method="GET" action="{{ url_for('index') }}" class="toolbar" role="search">
      <div class="search-group">
        <input
          type="search"
          id="sku-search"
          name="q"
          value="{{ search_query }}"
          placeholder="Search SKU or product name..."
          aria-label="Search SKUs"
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
          <th>Available Qty</th>
          <th>Quarantine Qty</th>
          <th>Edit Count</th>
          <th>Updated At</th>
          <th>Action</th>
        </tr>
      </thead>
      <tbody>
        {% if items %}
          {% for item in items %}
          <tr data-sku="{{ item['sku'] }}">
            <td><code class="code-id">{{ item['sku'] }}</code></td>
            <td>{{ item['name'] }}</td>
            <td>
              <input
                type="number"
                id="avail-{{ item['sku'] }}"
                class="avail-input"
                name="avail_{{ item['sku'] }}"
                value="{{ item['available_qty'] }}"
                min="0"
                step="1"
                required
                aria-label="Available quantity for {{ item['sku'] }}"
              >
            </td>
            <td>
              <input
                type="number"
                id="quar-{{ item['sku'] }}"
                class="quar-input"
                name="quar_{{ item['sku'] }}"
                value="{{ item['quarantine_qty'] }}"
                min="0"
                step="1"
                required
                aria-label="Quarantine quantity for {{ item['sku'] }}"
              >
            </td>
            <td>{{ item['edit_count'] }}</td>
            <td class="muted">{{ item['updated_at'] or 'Initial Seed' }}</td>
            <td>
              <button
                type="button"
                id="save-{{ item['sku'] }}"
                class="btn-save"
                data-sku="{{ item['sku'] }}"
                data-name="{{ item['name'] }}"
                data-old-avail="{{ item['available_qty'] }}"
                data-old-quar="{{ item['quarantine_qty'] }}"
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
      <h2 id="modal-title">Confirm Inventory Adjustment</h2>
      <p id="modal-summary">Select a reason code to commit update.</p>
      <form id="confirm-form" method="POST" action="">
        <input type="hidden" name="available_qty" id="modal-avail-input">
        <input type="hidden" name="quarantine_qty" id="modal-quar-input">
        <input type="hidden" name="reason_code" id="modal-reason-input">
        <input type="hidden" name="page" value="{{ page }}">
        <input type="hidden" name="q" value="{{ search_query }}">

        <div class="reason-label">Select Audit Reason Code (Required):</div>
        <div class="reason-grid" role="group" aria-label="Reason Code Selection">
          {% for code in reason_codes %}
            <button
              type="button"
              id="reason-{{ code }}"
              class="reason-btn"
              data-reason="{{ code }}"
              aria-pressed="false"
            >{{ code }}</button>
          {% endfor %}
        </div>
        <div id="modal-selected-reason" class="selected-reason-status">
          Selected reason: None (click a reason button above to enable Confirm Update)
        </div>

        <div class="modal-actions">
          <button type="button" id="modal-cancel-btn" class="btn-secondary">Cancel</button>
          <button type="submit" id="modal-confirm-btn" class="btn-primary" disabled>Confirm Update</button>
        </div>
      </form>
    </div>
  </div>

  <script>
    (function () {
      const modal = document.getElementById("confirm-modal");
      const form = document.getElementById("confirm-form");
      const summary = document.getElementById("modal-summary");
      const availHidden = document.getElementById("modal-avail-input");
      const quarHidden = document.getElementById("modal-quar-input");
      const reasonHidden = document.getElementById("modal-reason-input");
      const selectedStatus = document.getElementById("modal-selected-reason");
      const cancelBtn = document.getElementById("modal-cancel-btn");
      const confirmBtn = document.getElementById("modal-confirm-btn");
      const reasonButtons = document.querySelectorAll(".reason-btn");

      function resetReasonSelection() {
        reasonHidden.value = "";
        confirmBtn.disabled = true;
        selectedStatus.textContent =
          "Selected reason: None (click a reason button above to enable Confirm Update)";
        reasonButtons.forEach((btn) => {
          btn.classList.remove("selected");
          btn.setAttribute("aria-pressed", "false");
        });
      }

      reasonButtons.forEach((btn) => {
        btn.addEventListener("click", () => {
          const code = btn.dataset.reason;
          reasonHidden.value = code;
          reasonButtons.forEach((other) => {
            const active = other === btn;
            other.classList.toggle("selected", active);
            other.setAttribute("aria-pressed", active ? "true" : "false");
          });
          selectedStatus.textContent = `Selected reason: ${code}`;
          confirmBtn.disabled = false;
        });
      });

      document.querySelectorAll(".btn-save").forEach((btn) => {
        btn.addEventListener("click", () => {
          const sku = btn.dataset.sku;
          const name = btn.dataset.name;
          const oldAvail = btn.dataset.oldAvail;
          const oldQuar = btn.dataset.oldQuar;
          const availInput = document.getElementById("avail-" + sku);
          const quarInput = document.getElementById("quar-" + sku);
          if (!availInput || !availInput.reportValidity()) {
            return;
          }
          if (!quarInput || !quarInput.reportValidity()) {
            return;
          }
          const newAvail = availInput.value.trim();
          const newQuar = quarInput.value.trim();
          form.action = "/update/" + encodeURIComponent(sku);
          availHidden.value = newAvail;
          quarHidden.value = newQuar;
          resetReasonSelection();
          summary.textContent =
            `Update ${sku} (${name}): Available ${oldAvail} -> ${newAvail}, ` +
            `Quarantine ${oldQuar} -> ${newQuar}.`;
          modal.hidden = false;
          reasonButtons[0].focus();
        });
      });

      cancelBtn.addEventListener("click", () => {
        modal.hidden = true;
        resetReasonSelection();
      });

      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !modal.hidden) {
          modal.hidden = true;
          resetReasonSelection();
        }
      });
    })();
  </script>
</body>
</html>
"""

POS_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Purchase Orders - Enterprise ERP Portal</title>
  <style>{{ shared_styles|safe }}</style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Enterprise ERP Portal</h1>
      <span class="subtitle">Purchase Orders &amp; Invoice Status</span>
    </header>
    {{ nav_html|safe }}

    {% with messages = get_flashed_messages(with_categories=true) %}
      {% if messages %}
        {% for category, message in messages %}
          <div class="flash flash-{{ category }}" role="alert">{{ message }}</div>
        {% endfor %}
      {% endif %}
    {% endwith %}

    <div class="summary-bar">
      <span>Total Purchase Orders: <strong>{{ orders|length }}</strong></span>
      <span>Note: All PO <strong>ordered_qty</strong> and <strong>po_unit_price</strong> values are denominated in individual units.</span>
    </div>

    <table>
      <thead>
        <tr>
          <th>PO ID</th>
          <th>SKU</th>
          <th>Vendor</th>
          <th>Ordered Qty</th>
          <th>PO Unit Price</th>
          <th>Current Status</th>
          <th>Update Status</th>
        </tr>
      </thead>
      <tbody>
        {% for po in orders %}
        <tr data-po-id="{{ po['po_id'] }}" data-sku="{{ po['sku'] }}">
          <td><code class="code-id">{{ po['po_id'] }}</code></td>
          <td><code class="code-id">{{ po['sku'] }}</code></td>
          <td>{{ po['vendor'] }}</td>
          <td>{{ po['ordered_qty'] }}</td>
          <td>{{ "%.2f"|format(po['po_unit_price']) }}</td>
          <td>
            {% set badge_cls = 'badge-info' if po['status'] == 'Open' else ('badge-warn' if po['status'] == 'Partial' else ('badge-active' if po['status'] == 'Closed' else 'badge-danger')) %}
            <span class="badge {{ badge_cls }}">{{ po['status'] }}</span>
          </td>
          <td>
            <form method="POST" action="{{ url_for('update_po', po_id=po['po_id']) }}" class="po-status-group" aria-label="Status actions for {{ po['po_id'] }}">
              {% for status_opt in po_statuses %}
                <button
                  type="submit"
                  name="status"
                  value="{{ status_opt }}"
                  id="po-{{ po['po_id'] }}-{{ status_opt }}"
                  class="status-btn {{ 'active' if po['status'] == status_opt else '' }}"
                  aria-pressed="{{ 'true' if po['status'] == status_opt else 'false' }}"
                  aria-label="Set {{ po['po_id'] }} status to {{ status_opt }}"
                >{{ status_opt }}</button>
              {% endfor %}
            </form>
          </td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
  </div>
</body>
</html>
"""

BATCHES_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Batch &amp; Lot Ledger - Enterprise ERP Portal</title>
  <style>{{ shared_styles|safe }}</style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Enterprise ERP Portal</h1>
      <span class="subtitle">Batch &amp; Lot Quality Ledger</span>
    </header>
    {{ nav_html|safe }}

    <div class="summary-bar">
      <span>Total Lot Records: <strong>{{ lots|length }}</strong></span>
      <span>Active: <strong>{{ active_count }}</strong></span>
      <span>Expired: <strong>{{ expired_count }}</strong></span>
      <span>Recalled: <strong>{{ recalled_count }}</strong></span>
    </div>

    <table>
      <thead>
        <tr>
          <th>Lot ID</th>
          <th>SKU</th>
          <th>Expiry Date</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        {% for lot in lots %}
        <tr data-lot-id="{{ lot['lot_id'] }}" data-sku="{{ lot['sku'] }}">
          <td><code class="code-id">{{ lot['lot_id'] }}</code></td>
          <td><code class="code-id">{{ lot['sku'] }}</code></td>
          <td>{{ lot['expiry_date'] }}</td>
          <td>
            {% set badge_cls = 'badge-active' if lot['status'] == 'Active' else ('badge-expired' if lot['status'] == 'Expired' else 'badge-recalled') %}
            <span class="badge {{ badge_cls }}">{{ lot['status'] }}</span>
          </td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
  </div>
</body>
</html>
"""

NOTICES_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Ops Notices - Enterprise ERP Portal</title>
  <style>{{ shared_styles|safe }}</style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Enterprise ERP Portal</h1>
      <span class="subtitle">Operational Memos &amp; Receiving Policies</span>
    </header>
    {{ nav_html|safe }}

    <div class="notice-list">
      {% for notice in notices %}
      <article class="notice-card" data-notice-id="{{ notice['id'] }}">
        <div class="notice-header">
          <h2 class="notice-title">{{ notice['title'] }}</h2>
          <span class="badge {{ notice['tag_class'] }}">{{ notice['tag'] }}</span>
        </div>
        <div class="notice-meta">
          Memo ID: {{ notice['id'] }} &middot; Issued by: {{ notice['author'] }} &middot; Posted: {{ notice['posted'] }}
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
    """Initialize inventory.db with all seeded ERP tables if missing or incomplete."""
    if not DB_PATH.exists():
        reset_database(DB_PATH)
        return
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        existing = {row["name"] for row in rows}
    if not REQUIRED_TABLES.issubset(existing):
        reset_database(DB_PATH)


def render_nav(active_tab: str) -> str:
    """Render shared 4-tab navigation bar with active aria-current marker."""
    return render_template_string(NAV_HTML, active_tab=active_tab)


def parse_non_negative_int(raw_value: str | None) -> int | None:
    """Parse a strict non-negative integer string."""
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned.isdigit():
        return None
    return int(cleaned)


@app.get("/")
def index():
    """Render the paginated 50-SKU Inventory Dashboard with search."""
    ensure_database()
    search_query = (request.args.get("q") or "").strip()
    raw_page = request.args.get("page", "1")
    try:
        requested_page = max(1, int(raw_page))
    except ValueError:
        requested_page = 1

    with closing(get_connection()) as conn:
        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total_skus,
                COALESCE(SUM(available_qty), 0) AS total_avail,
                COALESCE(SUM(quarantine_qty), 0) AS total_quar,
                COALESCE(SUM(CASE WHEN edit_count > 0 THEN 1 ELSE 0 END), 0) AS edited_skus
            FROM inventory
            """
        ).fetchone()

        if search_query:
            like_pattern = f"%{search_query}%"
            all_matching = conn.execute(
                """
                SELECT sku, name, available_qty, quarantine_qty, edit_count, updated_at
                FROM inventory
                WHERE sku LIKE ? OR name LIKE ?
                ORDER BY sku ASC
                """,
                (like_pattern, like_pattern),
            ).fetchall()
        else:
            all_matching = conn.execute(
                """
                SELECT sku, name, available_qty, quarantine_qty, edit_count, updated_at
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
        INVENTORY_HTML,
        shared_styles=SHARED_STYLES,
        nav_html=render_nav("inventory"),
        stats=stats,
        items=items,
        page=page,
        total_pages=total_pages,
        filtered_total=filtered_total,
        search_query=search_query,
        reason_codes=REASON_CODES,
    )


@app.post("/update/<sku>")
def update_inventory(sku: str):
    """Validate reason code and update available_qty/quarantine_qty with audit_log trail."""
    ensure_database()
    page = request.form.get("page", "1")
    search_query = (request.form.get("q") or "").strip()
    reason_code = (request.form.get("reason_code") or "").strip()

    if reason_code not in REASON_CODES:
        flash(f"Reason code is required for {sku} (choose one of {', '.join(REASON_CODES)}).", "error")
        return redirect(url_for("index", page=page, q=search_query or None))

    new_avail = parse_non_negative_int(request.form.get("available_qty"))
    new_quar = parse_non_negative_int(request.form.get("quarantine_qty"))
    if new_avail is None or new_quar is None:
        flash(f"Quantities for {sku} must be non-negative whole numbers.", "error")
        return redirect(url_for("index", page=page, q=search_query or None))

    with closing(get_connection()) as conn, conn:
        row = conn.execute(
            "SELECT available_qty, quarantine_qty FROM inventory WHERE sku = ?",
            (sku,),
        ).fetchone()
        if row is None:
            flash(f"Unknown SKU: {sku}.", "error")
            return redirect(url_for("index", page=page, q=search_query or None))

        old_avail = int(row["available_qty"])
        old_quar = int(row["quarantine_qty"])
        if new_avail == old_avail and new_quar == old_quar:
            flash(f"No stock quantity changes detected for {sku}.", "info")
            return redirect(url_for("index", page=page, q=search_query or None))

        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        conn.execute(
            """
            UPDATE inventory
            SET available_qty = ?, quarantine_qty = ?, edit_count = edit_count + 1, updated_at = ?
            WHERE sku = ?
            """,
            (new_avail, new_quar, now_utc, sku),
        )
        conn.execute(
            """
            INSERT INTO audit_log (sku, old_avail, new_avail, old_quar, new_quar, reason_code, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sku, old_avail, new_avail, old_quar, new_quar, reason_code, now_utc),
        )

    flash(
        f"Updated {sku} ({reason_code}): available {old_avail} -> {new_avail}, "
        f"quarantine {old_quar} -> {new_quar}.",
        "success",
    )
    return redirect(url_for("index", page=page, q=search_query or None))


@app.get("/pos")
def purchase_orders():
    """Render the Purchase Orders tab with inline status controls."""
    ensure_database()
    with closing(get_connection()) as conn:
        orders = conn.execute(
            """
            SELECT po_id, sku, vendor, ordered_qty, po_unit_price, status, edit_count, updated_at
            FROM purchase_orders
            ORDER BY po_id ASC
            """
        ).fetchall()
    return render_template_string(
        POS_HTML,
        shared_styles=SHARED_STYLES,
        nav_html=render_nav("pos"),
        orders=orders,
        po_statuses=PO_STATUSES,
    )


@app.post("/pos/update/<po_id>")
def update_po(po_id: str):
    """Persist inline Purchase Order status update to SQLite."""
    ensure_database()
    new_status = (request.form.get("status") or "").strip()
    if new_status not in PO_STATUSES:
        flash(f"Invalid PO status '{new_status}' for {po_id}.", "error")
        return redirect(url_for("purchase_orders"))

    with closing(get_connection()) as conn, conn:
        row = conn.execute(
            "SELECT status FROM purchase_orders WHERE po_id = ?",
            (po_id,),
        ).fetchone()
        if row is None:
            flash(f"Unknown Purchase Order: {po_id}.", "error")
            return redirect(url_for("purchase_orders"))

        old_status = str(row["status"])
        if new_status == old_status:
            flash(f"PO {po_id} is already {old_status}.", "info")
            return redirect(url_for("purchase_orders"))

        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        conn.execute(
            """
            UPDATE purchase_orders
            SET status = ?, edit_count = edit_count + 1, updated_at = ?
            WHERE po_id = ?
            """,
            (new_status, now_utc, po_id),
        )

    flash(f"Updated {po_id} status: {old_status} -> {new_status}.", "success")
    return redirect(url_for("purchase_orders"))


@app.get("/batches")
def batches():
    """Render the Batch & Lot Ledger tab."""
    ensure_database()
    with closing(get_connection()) as conn:
        lots = conn.execute(
            """
            SELECT lot_id, sku, expiry_date, status
            FROM batches
            ORDER BY lot_id ASC
            """
        ).fetchall()
    active_count = sum(1 for lot in lots if lot["status"] == "Active")
    expired_count = sum(1 for lot in lots if lot["status"] == "Expired")
    recalled_count = sum(1 for lot in lots if lot["status"] == "Recalled")
    return render_template_string(
        BATCHES_HTML,
        shared_styles=SHARED_STYLES,
        nav_html=render_nav("batches"),
        lots=lots,
        active_count=active_count,
        expired_count=expired_count,
        recalled_count=recalled_count,
    )


@app.get("/notices")
def notices():
    """Render the Ops Notices tab with timestamped warehouse memos."""
    ensure_database()
    return render_template_string(
        NOTICES_HTML,
        shared_styles=SHARED_STYLES,
        nav_html=render_nav("notices"),
        notices=OPS_NOTICES,
    )


@app.get("/health")
def health():
    """Health check endpoint."""
    ensure_database()
    return jsonify({"status": "ok"}), 200


if __name__ == "__main__":
    ensure_database()
    app.run(host="0.0.0.0", port=5000, debug=False)
