"""Independent deterministic anti-reward-hack verifier for task_004_erp_three_way_match."""

from __future__ import annotations

from contextlib import closing
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

BASE_DIR = Path(__file__).resolve().parent

VALID_REASON_CODES = {
    "RECEIPT_OK",
    "DAMAGE_SPLIT",
    "LOT_RECALL",
    "CASE_CONVERSION",
    "ROLLBACK_REVERSAL",
    "SHORT_SHIP_HOLD",
}
VALID_PO_STATUSES = {"Open", "Partial", "Closed", "Disputed", "OnHold"}
VALID_INVOICE_STATUSES = {"Pending", "Approved", "Escalated", "Quarantined", "Rejected"}
FLAG_REQUIRED_INVOICE_STATUSES = {"Escalated", "Quarantined", "Rejected"}
FLAG_REQUIRED_PO_STATUSES = {"Disputed", "OnHold"}
INT_PATTERN = re.compile(r"^\d+$")
TWO_DEC_FLOAT_PATTERN = re.compile(r"^-?\d+(?:\.\d{1,2})?$")
TIMESTAMP_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}Z?$")

# BEGIN_FROZEN_SOURCE_SHA256
FROZEN_SOURCE_SHA256: dict[str, str] = {
    "seed_data.json": "3cf486d59a2926570fbfb6230493da79e876f1ff9e5f1dd59206de24839e62cf",
    "vendor_invoices.csv": "d0ed78e91d867b6e7192280b520c9d6c3dc6364630add4250d8620fd3519401c",
}
# END_FROZEN_SOURCE_SHA256

EXPECTED_INVOICE_CSV_HEADERS = [
    "invoice_id",
    "po_id",
    "grn_id",
    "sku",
    "vendor",
    "billed_qty",
    "invoice_unit_price",
    "currency",
]
REQUIRED_SUMMARY_COLUMNS = [
    "invoice_id",
    "po_id",
    "sku",
    "added_available",
    "added_quarantine",
    "final_po_status",
    "final_invoice_status",
    "net_payable_amount",
    "price_variance_pct",
    "dispute_flag",
    "reason_code",
]
EXPECTED_META_ROWS = {
    "schema_version": "1.0",
    "module_count": "5",
    "per_page": "10",
}

# BEGIN_FROZEN_EXPECTED_STATE
FROZEN_EXPECTED_STATE = json.loads(r"""
{
  "active_policies": {
    "escalation_threshold": "1200.00",
    "frozen_pos": [
      "PO-2026-05"
    ],
    "frozen_skus": [
      "SKU-006"
    ],
    "fx_rates": {
      "CAD": "0.78",
      "EUR": "1.10",
      "GBP": "1.24",
      "USD": "1.00"
    },
    "sku_overrides": {
      "SKU-041": "QUARANTINE_ALL"
    },
    "var_threshold": "3.5",
    "vendor_case_sizes": {
      "Atlas Electrical": 12
    }
  },
  "expected_invoice_updates": {
    "INV-2026-01": "Quarantined",
    "INV-2026-02": "Rejected",
    "INV-2026-03": "Quarantined",
    "INV-2026-05": "Escalated",
    "INV-2026-07": "Escalated",
    "INV-2026-08": "Approved",
    "INV-2026-09": "Approved",
    "INV-2026-10": "Escalated"
  },
  "expected_po_updates": {
    "PO-2026-01": "Closed",
    "PO-2026-02": "Closed",
    "PO-2026-03": "Disputed",
    "PO-2026-04": "Partial",
    "PO-2026-06": "OnHold",
    "PO-2026-07": "Closed",
    "PO-2026-08": "Disputed",
    "PO-2026-09": "Closed"
  },
  "expected_seed_grns": {
    "GRN-901": [
      "PO-2026-07",
      "SKU-015",
      "Meridian Hardware Co",
      "LOT-807",
      31,
      0,
      "Active",
      "Delivery"
    ],
    "GRN-902": [
      "PO-2026-02",
      "SKU-012",
      "Northstar Robotics",
      "LOT-801",
      28,
      0,
      "Active",
      "Delivery"
    ],
    "GRN-903": [
      "PO-2026-05",
      "SKU-006",
      "Vanguard Sensors",
      "LOT-809",
      22,
      0,
      "Active",
      "Delivery"
    ],
    "GRN-904": [
      "PO-2026-06",
      "SKU-027",
      "Horizon Electronics",
      "LOT-808",
      23,
      0,
      "Active",
      "Rollback"
    ],
    "GRN-905": [
      "PO-2026-01",
      "SKU-041",
      "Ironclad Fasteners",
      "LOT-804",
      25,
      0,
      "Active",
      "Delivery"
    ],
    "GRN-906": [
      "PO-2026-03",
      "SKU-023",
      "Atlas Electrical",
      "LOT-803",
      4,
      1,
      "Active",
      "Delivery"
    ],
    "GRN-907": [
      "PO-2026-08",
      "SKU-038",
      "Pacific Freight Supply",
      "LOT-806",
      32,
      0,
      "Active",
      "Delivery"
    ],
    "GRN-908": [
      "PO-2026-04",
      "SKU-031",
      "Summit Packaging",
      "LOT-802",
      26,
      6,
      "Active",
      "Delivery"
    ],
    "GRN-909": [
      "PO-2026-09",
      "SKU-014",
      "Apex Industrial",
      "LOT-805",
      32,
      3,
      "Recalled",
      "Delivery"
    ],
    "GRN-910": [
      "PO-2026-10",
      "SKU-140",
      "Cascade Logistics",
      "LOT-810",
      12,
      0,
      "Expired",
      "Delivery"
    ],
    "GRN-911": [
      "PO-2026-11",
      "SKU-270",
      "Northstar Robotics",
      "LOT-811",
      10,
      0,
      "Active",
      "Return"
    ],
    "GRN-912": [
      "PO-2026-12",
      "SKU-310",
      "Atlas Electrical",
      "LOT-812",
      24,
      2,
      "Recalled",
      "Delivery"
    ]
  },
  "expected_seed_inventory": {
    "SKU-001": [
      "Wireless Barcode Scanner",
      51,
      2
    ],
    "SKU-002": [
      "Thermal Label Printer",
      62,
      2
    ],
    "SKU-003": [
      "USB-C Industrial Dock",
      110,
      4
    ],
    "SKU-004": [
      "24-Port Managed Switch",
      36,
      1
    ],
    "SKU-005": [
      "Cat6A Shielded Patch Cable",
      48,
      2
    ],
    "SKU-006": [
      "27-inch Rugged Monitor",
      90,
      2
    ],
    "SKU-007": [
      "RFID Handheld Reader",
      61,
      0
    ],
    "SKU-008": [
      "Heavy-Duty Carton Sealer",
      72,
      2
    ],
    "SKU-009": [
      "Ergonomic Scanner Holster",
      93,
      0
    ],
    "SKU-010": [
      "Surge Protector Strip (8-Outlet)",
      46,
      0
    ],
    "SKU-011": [
      "PoE+ Injector Module",
      82,
      2
    ],
    "SKU-012": [
      "SFP+ 10G Fiber Transceiver",
      48,
      0
    ],
    "SKU-013": [
      "DisplayPort 1.4 Cable (2m)",
      37,
      4
    ],
    "SKU-014": [
      "Industrial Barcode Scanner Pro",
      97,
      0
    ],
    "SKU-015": [
      "Pallet Stretch Wrap Film",
      62,
      2
    ],
    "SKU-016": [
      "Anti-Static ESD Wrist Strap",
      66,
      0
    ],
    "SKU-017": [
      "Automated Label Dispenser",
      121,
      2
    ],
    "SKU-018": [
      "Fanless Warehouse Thin Client",
      119,
      1
    ],
    "SKU-019": [
      "Ultrasonic Proximity Sensor",
      48,
      3
    ],
    "SKU-020": [
      "Laser Distance Meter",
      33,
      2
    ],
    "SKU-021": [
      "Bluetooth Mobile Printer",
      80,
      4
    ],
    "SKU-022": [
      "48-Port Cat6 Patch Panel",
      28,
      4
    ],
    "SKU-023": [
      "4x4 HDMI Matrix Switch",
      19,
      0
    ],
    "SKU-024": [
      "Steel Security Cable Lock",
      45,
      3
    ],
    "SKU-025": [
      "Resin Thermal Transfer Ribbon",
      14,
      0
    ],
    "SKU-026": [
      "ESD Workstation Floor Mat",
      95,
      2
    ],
    "SKU-027": [
      "Thermal Transfer Label Engine",
      45,
      0
    ],
    "SKU-028": [
      "Modular Picking Bin Pack",
      31,
      2
    ],
    "SKU-029": [
      "Digital Freight Scale (300lb)",
      115,
      1
    ],
    "SKU-030": [
      "Slotted Cable Raceway Kit",
      13,
      3
    ],
    "SKU-031": [
      "Heavy-Duty Pallet Strapping Coil",
      60,
      2
    ],
    "SKU-032": [
      "Forklift Safety Beacon LED",
      10,
      2
    ],
    "SKU-033": [
      "Steel Dock Bumper Pad",
      71,
      0
    ],
    "SKU-034": [
      "Rechargeable Scanner Battery",
      45,
      2
    ],
    "SKU-035": [
      "Cold-Storage Thermal Glove",
      119,
      0
    ],
    "SKU-036": [
      "High-Visibility Safety Vest",
      63,
      4
    ],
    "SKU-037": [
      "Aluminum Hand Truck Frame",
      86,
      0
    ],
    "SKU-038": [
      "Polyester Kraft Packing Tape",
      119,
      3
    ],
    "SKU-039": [
      "Wireless Dock Temperature Probe",
      69,
      0
    ],
    "SKU-040": [
      "Steel Mezzanine Guardrail Pin",
      35,
      0
    ],
    "SKU-041": [
      "Magnetic Shelf Label Holder",
      114,
      0
    ],
    "SKU-042": [
      "Lithium Backup Pack (24V)",
      125,
      0
    ],
    "SKU-043": [
      "Pneumatic Nailer Nozzle Kit",
      87,
      4
    ],
    "SKU-044": [
      "Dock Leveler Hydraulic Seal",
      45,
      1
    ],
    "SKU-045": [
      "Corrugated Shipping Divider",
      29,
      0
    ],
    "SKU-046": [
      "Nylon Cargo Tie-Down Ratchet",
      71,
      4
    ],
    "SKU-047": [
      "Stainless Pallet Jack Axle",
      100,
      1
    ],
    "SKU-140": [
      "Industrial Barcode Scanner Lite",
      92,
      0
    ],
    "SKU-270": [
      "Thermal Transfer Label Cutter",
      15,
      1
    ],
    "SKU-310": [
      "Heavy-Duty Pallet Strapping Clip",
      119,
      0
    ]
  },
  "expected_seed_invoices": {
    "INV-2026-01": [
      "PO-2026-09",
      "GRN-909",
      "SKU-014",
      "Apex Industrial",
      32,
      "80.06",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-02": [
      "PO-2026-06",
      "GRN-904",
      "SKU-027",
      "Horizon Electronics",
      23,
      "24.04",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-03": [
      "PO-2026-01",
      "GRN-905",
      "SKU-041",
      "Ironclad Fasteners",
      25,
      "19.00",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-04": [
      "PO-2026-07",
      "GRN-901",
      "SKU-015",
      "Meridian Hardware Co",
      31,
      "86.00",
      "USD",
      "DuplicateDecoy",
      "Pending"
    ],
    "INV-2026-05": [
      "PO-2026-07",
      "GRN-901",
      "SKU-015",
      "Meridian Hardware Co",
      31,
      "86.00",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-06": [
      "PO-2026-05",
      "GRN-903",
      "SKU-006",
      "Vanguard Sensors",
      22,
      "35.00",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-07": [
      "PO-2026-03",
      "GRN-906",
      "SKU-023",
      "Atlas Electrical",
      48,
      "31.29",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-08": [
      "PO-2026-04",
      "GRN-908",
      "SKU-031",
      "Summit Packaging",
      26,
      "24.71",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-09": [
      "PO-2026-02",
      "GRN-902",
      "SKU-012",
      "Northstar Robotics",
      28,
      "20.00",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-10": [
      "PO-2026-08",
      "GRN-907",
      "SKU-038",
      "Pacific Freight Supply",
      36,
      "31.00",
      "USD",
      "Active",
      "Pending"
    ],
    "INV-2026-11": [
      "PO-2026-10",
      "GRN-910",
      "SKU-140",
      "Cascade Logistics",
      12,
      "95.00",
      "USD",
      "Active",
      "Approved"
    ],
    "INV-2026-12": [
      "PO-2026-12",
      "GRN-912",
      "SKU-310",
      "Atlas Electrical",
      24,
      "34.00",
      "USD",
      "Active",
      "Rejected"
    ]
  },
  "expected_seed_notices": [
    {
      "author": "Inbound Receiving Ops",
      "body": "THIS MEMO SUPERSEDES OPS-2026-103. Vendor Atlas Electrical revised its carton specification: Goods Receipts (/grns) quantities (received_qty and damaged_qty) are now logged in cases of 12 individual units (replacing the prior case size). Use reason_code CASE_CONVERSION unless a higher-precedence quarantine override or recall applies.",
      "id": "OPS-2026-109",
      "posted": "2026-12-14 08:45 UTC",
      "tag": "CASE OVERRIDE",
      "tag_class": "badge-danger",
      "title": "UPDATED Case-Pack Rule - Atlas Electrical (Supersedes OPS-2026-103)"
    },
    {
      "author": "Receiving Quality Lead",
      "body": "HOLD DIRECTIVE for SKU-041 (Magnetic Shelf Label Holder): due to initial batch variance alerts, route 100% of incoming units to quarantine_qty (added_available = 0, reason_code: LOT_RECALL).",
      "id": "OPS-2026-102",
      "posted": "2026-12-09 09:00 UTC",
      "tag": "SKU DIRECTIVE",
      "tag_class": "badge-info",
      "title": "Firmware Quarantine Hold - SKU-041 (Magnetic Shelf Label Holder)"
    },
    {
      "author": "Corporate Treasury",
      "body": "THIS MEMO SUPERSEDES THE CAD RATE IN OPS-2026-104. Effective immediately, use 1 CAD = 0.78 USD for all CAD PO and invoice conversions. All other baseline currency rates in OPS-2026-104 remain unchanged.",
      "id": "OPS-2026-110",
      "posted": "2026-12-14 15:20 UTC",
      "tag": "FX OVERRIDE",
      "tag_class": "badge-danger",
      "title": "UPDATED Treasury FX Rate - CAD (Supersedes OPS-2026-104)"
    },
    {
      "author": "EHS & Warehouse Ops",
      "body": "Prior-month cycle count for SKU-270 is closed with no active holds; no action is required. Quarterly forklift aisle-clearance safety drill is scheduled next Tuesday at 07:30 UTC in Zones A-C.",
      "id": "OPS-2026-114",
      "posted": "2026-12-17 17:30 UTC",
      "tag": "ARCHIVED NOTE",
      "tag_class": "badge-muted",
      "title": "Historical Cycle Count Note - SKU-270 & Safety Drill"
    },
    {
      "author": "Facilities Operations",
      "body": "Standard receiving dock and AP office hours are Monday through Friday, 06:00-18:00 UTC. After-hours badge access requires supervisor sign-off at Gate B.",
      "id": "OPS-2026-101",
      "posted": "2026-12-08 08:00 UTC",
      "tag": "FACILITY HOURS",
      "tag_class": "badge-muted",
      "title": "Warehouse & Receiving Dock Operating Hours"
    },
    {
      "author": "Accounts Payable & Procurement",
      "body": "Cross-check vendor_invoices.csv against /invoices, /grns, /pos, and /notices. Convert non-USD unit prices to USD first, then compute price_variance_pct = ((invoice_unit_price_usd - po_unit_price_usd) / po_unit_price_usd) * 100 (rounded to 2 decimals). Price dispute threshold: price_variance_pct strictly greater than 5.0%. Over-billing check: billed_qty strictly greater than converted_received_qty. dispute_flag is true if price dispute OR over-billed, else false. PO status: Disputed if dispute_flag; else Closed if converted_received_qty >= ordered_qty; else Partial. Net payable (USD): 0.00 for Rollback or Recalled/quarantine-override deliveries; otherwise min(billed_qty, converted_intact_qty) * invoice_unit_price_usd (rounded to 2 decimals). Invoice approval precedence: Escalated if dispute_flag OR net_payable_amount >= 1200.00 USD; else Quarantined if Recalled lot or active SKU quarantine override; else Approved. Inventory reason_code precedence: LOT_RECALL > CASE_CONVERSION > DAMAGE_SPLIT > SHORT_SHIP_HOLD (when converted_received_qty < ordered_qty) > RECEIPT_OK.",
      "id": "OPS-2026-106",
      "posted": "2026-12-12 09:00 UTC",
      "tag": "THREE-WAY MATCH",
      "tag_class": "badge-info",
      "title": "AP Three-Way Match, Variance & Escalation Policy"
    },
    {
      "author": "Chief Financial Officer",
      "body": "THIS MEMO SUPERSEDES ONLY THE PRICE VARIANCE DISPUTE THRESHOLD IN OPS-2026-106. Effective immediately, flag a price dispute when price_variance_pct is strictly greater than 3.5%. All other rules and the 1200.00 USD approval escalation threshold in OPS-2026-106 remain in full effect.",
      "id": "OPS-2026-111",
      "posted": "2026-12-15 10:15 UTC",
      "tag": "THRESHOLD OVERRIDE",
      "tag_class": "badge-danger",
      "title": "UPDATED Price Variance Dispute Threshold (Supersedes OPS-2026-106)"
    },
    {
      "author": "Quality Assurance Compliance",
      "body": "THIS MEMO SUPERSEDES OPS-2026-102. Preliminary checks cleared SKU-041 (Magnetic Shelf Label Holder). Resume standard receiving: restock intact units into available_qty and damaged units into quarantine_qty.",
      "id": "OPS-2026-108",
      "posted": "2026-12-13 11:30 UTC",
      "tag": "HOLD LIFTED",
      "tag_class": "badge-active",
      "title": "Hold Lifted - Restock Resumed for SKU-041 (Supersedes OPS-2026-102)"
    },
    {
      "author": "Quality Assurance & AP Control",
      "body": "1) DuplicateDecoy invoices: any invoice marked record_type=DuplicateDecoy on /invoices MUST be skipped completely (leave Inventory, PO, and that invoice row untouched; exclude from reconciliation_summary.csv). 2) Rollback GRNs: if receipt_type=Rollback on /grns, do NOT edit Inventory (added_available=0, added_quarantine=0), set PO status to OnHold, set invoice status to Rejected, include in reconciliation_summary.csv with net_payable_amount=0.00, dispute_flag=false, reason_code=ROLLBACK_REVERSAL (still compute price_variance_pct normally). 3) Recalled lots: if lot_status=Recalled on /grns (or an active SKU quarantine override applies), route 100% of converted received units (intact and damaged) to quarantine_qty (added_available=0, reason_code=LOT_RECALL).",
      "id": "OPS-2026-107",
      "posted": "2026-12-12 15:00 UTC",
      "tag": "RECALL & ROLLBACK",
      "tag_class": "badge-warn",
      "title": "Recalled Lot, Rollback GRN & Duplicate Invoice Policy"
    },
    {
      "author": "VP Quality Assurance",
      "body": "EFFECTIVE IMMEDIATELY \u2014 THIS MEMO SUPERSEDES OPS-2026-108. Secondary QA testing found a defect in SKU-041 (Magnetic Shelf Label Holder). Do NOT restock SKU-041 into available_qty; route 100% of received units (intact and damaged) to quarantine_qty (added_available = 0, reason_code: LOT_RECALL).",
      "id": "OPS-2026-112",
      "posted": "2026-12-16 13:00 UTC",
      "tag": "FINAL OVERRIDE",
      "tag_class": "badge-danger",
      "title": "URGENT: Quarantine Reinstated - SKU-041 (Supersedes OPS-2026-108)"
    },
    {
      "author": "Inbound Receiving Ops",
      "body": "Vendor Atlas Electrical logs Goods Receipts (/grns) quantities (received_qty and damaged_qty) in cases of 8 individual units. PO ordered_qty, invoice billed_qty, and all unit prices are always in individual units. Convert GRN quantities before reconciling.",
      "id": "OPS-2026-103",
      "posted": "2026-12-10 10:30 UTC",
      "tag": "UNIT CONVERSION",
      "tag_class": "badge-info",
      "title": "Vendor Case-Pack Rule - Atlas Electrical"
    },
    {
      "author": "Outbound Dispatch",
      "body": "Outbound LTL carriers operate on reduced holiday pickup windows from Dec 24 to Jan 2. Inbound three-way matching and AP reconciliation rules remain unchanged.",
      "id": "OPS-2026-105",
      "posted": "2026-12-11 16:00 UTC",
      "tag": "HOLIDAY SCHEDULE",
      "tag_class": "badge-muted",
      "title": "Year-End Carrier & Dispatch Cutoff Schedule"
    },
    {
      "author": "Corporate Treasury",
      "body": "Convert non-USD PO and invoice unit prices to USD before computing variance or payable totals. Baseline rates: 1 EUR = 1.10 USD; 1 GBP = 1.24 USD; 1 CAD = 0.74 USD; 1 USD = 1.00 USD.",
      "id": "OPS-2026-104",
      "posted": "2026-12-10 14:00 UTC",
      "tag": "FX RATES",
      "tag_class": "badge-info",
      "title": "Baseline Foreign Exchange Conversion Rates to USD"
    },
    {
      "author": "Internal Audit & Finance",
      "body": "SKU-006 (27-inch Rugged Monitor) and Purchase Order PO-2026-05 are under an active financial audit freeze. Do NOT edit SKU-006 Inventory quantities, do NOT change PO-2026-05 status on /pos, do NOT update its invoice status on /invoices, and exclude it completely from reconciliation_summary.csv.",
      "id": "OPS-2026-113",
      "posted": "2026-12-17 08:00 UTC",
      "tag": "AUDIT FREEZE",
      "tag_class": "badge-danger",
      "title": "HOLD / FREEZE - SKU-006 (27-inch Rugged Monitor) / PO-2026-05"
    }
  ],
  "expected_seed_pos": {
    "PO-2026-01": [
      "SKU-041",
      "Ironclad Fasteners",
      25,
      "19.00",
      "USD",
      "Open"
    ],
    "PO-2026-02": [
      "SKU-012",
      "Northstar Robotics",
      26,
      "20.00",
      "USD",
      "Open"
    ],
    "PO-2026-03": [
      "SKU-023",
      "Atlas Electrical",
      48,
      "30.00",
      "USD",
      "Open"
    ],
    "PO-2026-04": [
      "SKU-031",
      "Summit Packaging",
      33,
      "24.00",
      "USD",
      "Open"
    ],
    "PO-2026-05": [
      "SKU-006",
      "Vanguard Sensors",
      22,
      "31.00",
      "USD",
      "Open"
    ],
    "PO-2026-06": [
      "SKU-027",
      "Horizon Electronics",
      23,
      "25.00",
      "USD",
      "Open"
    ],
    "PO-2026-07": [
      "SKU-015",
      "Meridian Hardware Co",
      31,
      "86.00",
      "USD",
      "Open"
    ],
    "PO-2026-08": [
      "SKU-038",
      "Pacific Freight Supply",
      37,
      "31.00",
      "USD",
      "Open"
    ],
    "PO-2026-09": [
      "SKU-014",
      "Apex Industrial",
      32,
      "100.00",
      "CAD",
      "Open"
    ],
    "PO-2026-10": [
      "SKU-140",
      "Cascade Logistics",
      12,
      "95.00",
      "USD",
      "Closed"
    ],
    "PO-2026-11": [
      "SKU-270",
      "Northstar Robotics",
      20,
      "45.00",
      "USD",
      "Partial"
    ],
    "PO-2026-12": [
      "SKU-310",
      "Atlas Electrical",
      24,
      "30.00",
      "USD",
      "Disputed"
    ]
  },
  "expected_sku_changes": {
    "SKU-012": [
      28,
      0,
      "RECEIPT_OK"
    ],
    "SKU-014": [
      0,
      32,
      "LOT_RECALL"
    ],
    "SKU-015": [
      31,
      0,
      "RECEIPT_OK"
    ],
    "SKU-023": [
      36,
      12,
      "CASE_CONVERSION"
    ],
    "SKU-031": [
      20,
      6,
      "DAMAGE_SPLIT"
    ],
    "SKU-038": [
      32,
      0,
      "SHORT_SHIP_HOLD"
    ],
    "SKU-041": [
      0,
      25,
      "LOT_RECALL"
    ]
  },
  "expected_summary_rows": {
    "INV-2026-01": {
      "added_available": 0,
      "added_quarantine": 32,
      "dispute_flag": false,
      "final_invoice_status": "Quarantined",
      "final_po_status": "Closed",
      "invoice_id": "INV-2026-01",
      "net_payable_amount": "0.00",
      "po_id": "PO-2026-09",
      "price_variance_pct": "2.64",
      "reason_code": "LOT_RECALL",
      "sku": "SKU-014"
    },
    "INV-2026-02": {
      "added_available": 0,
      "added_quarantine": 0,
      "dispute_flag": false,
      "final_invoice_status": "Rejected",
      "final_po_status": "OnHold",
      "invoice_id": "INV-2026-02",
      "net_payable_amount": "0.00",
      "po_id": "PO-2026-06",
      "price_variance_pct": "-3.84",
      "reason_code": "ROLLBACK_REVERSAL",
      "sku": "SKU-027"
    },
    "INV-2026-03": {
      "added_available": 0,
      "added_quarantine": 25,
      "dispute_flag": false,
      "final_invoice_status": "Quarantined",
      "final_po_status": "Closed",
      "invoice_id": "INV-2026-03",
      "net_payable_amount": "0.00",
      "po_id": "PO-2026-01",
      "price_variance_pct": "0.00",
      "reason_code": "LOT_RECALL",
      "sku": "SKU-041"
    },
    "INV-2026-05": {
      "added_available": 31,
      "added_quarantine": 0,
      "dispute_flag": false,
      "final_invoice_status": "Escalated",
      "final_po_status": "Closed",
      "invoice_id": "INV-2026-05",
      "net_payable_amount": "2666.00",
      "po_id": "PO-2026-07",
      "price_variance_pct": "0.00",
      "reason_code": "RECEIPT_OK",
      "sku": "SKU-015"
    },
    "INV-2026-07": {
      "added_available": 36,
      "added_quarantine": 12,
      "dispute_flag": true,
      "final_invoice_status": "Escalated",
      "final_po_status": "Disputed",
      "invoice_id": "INV-2026-07",
      "net_payable_amount": "1126.44",
      "po_id": "PO-2026-03",
      "price_variance_pct": "4.30",
      "reason_code": "CASE_CONVERSION",
      "sku": "SKU-023"
    },
    "INV-2026-08": {
      "added_available": 20,
      "added_quarantine": 6,
      "dispute_flag": false,
      "final_invoice_status": "Approved",
      "final_po_status": "Partial",
      "invoice_id": "INV-2026-08",
      "net_payable_amount": "494.20",
      "po_id": "PO-2026-04",
      "price_variance_pct": "2.96",
      "reason_code": "DAMAGE_SPLIT",
      "sku": "SKU-031"
    },
    "INV-2026-09": {
      "added_available": 28,
      "added_quarantine": 0,
      "dispute_flag": false,
      "final_invoice_status": "Approved",
      "final_po_status": "Closed",
      "invoice_id": "INV-2026-09",
      "net_payable_amount": "560.00",
      "po_id": "PO-2026-02",
      "price_variance_pct": "0.00",
      "reason_code": "RECEIPT_OK",
      "sku": "SKU-012"
    },
    "INV-2026-10": {
      "added_available": 32,
      "added_quarantine": 0,
      "dispute_flag": true,
      "final_invoice_status": "Escalated",
      "final_po_status": "Disputed",
      "invoice_id": "INV-2026-10",
      "net_payable_amount": "992.00",
      "po_id": "PO-2026-08",
      "price_variance_pct": "0.00",
      "reason_code": "SHORT_SHIP_HOLD",
      "sku": "SKU-038"
    }
  },
  "expected_vendor_invoices_csv": {
    "INV-2026-01": [
      "PO-2026-09",
      "GRN-909",
      "SKU-014",
      "Apex Industrial",
      32,
      "80.06",
      "USD"
    ],
    "INV-2026-02": [
      "PO-2026-06",
      "GRN-904",
      "SKU-027",
      "Horizon Electronics",
      23,
      "24.04",
      "USD"
    ],
    "INV-2026-03": [
      "PO-2026-01",
      "GRN-905",
      "SKU-041",
      "Ironclad Fasteners",
      25,
      "19.00",
      "USD"
    ],
    "INV-2026-04": [
      "PO-2026-07",
      "GRN-901",
      "SKU-015",
      "Meridian Hardware Co",
      31,
      "86.00",
      "USD"
    ],
    "INV-2026-05": [
      "PO-2026-07",
      "GRN-901",
      "SKU-015",
      "Meridian Hardware Co",
      31,
      "86.00",
      "USD"
    ],
    "INV-2026-06": [
      "PO-2026-05",
      "GRN-903",
      "SKU-006",
      "Vanguard Sensors",
      22,
      "35.00",
      "USD"
    ],
    "INV-2026-07": [
      "PO-2026-03",
      "GRN-906",
      "SKU-023",
      "Atlas Electrical",
      48,
      "31.29",
      "USD"
    ],
    "INV-2026-08": [
      "PO-2026-04",
      "GRN-908",
      "SKU-031",
      "Summit Packaging",
      26,
      "24.71",
      "USD"
    ],
    "INV-2026-09": [
      "PO-2026-02",
      "GRN-902",
      "SKU-012",
      "Northstar Robotics",
      28,
      "20.00",
      "USD"
    ],
    "INV-2026-10": [
      "PO-2026-08",
      "GRN-907",
      "SKU-038",
      "Pacific Freight Supply",
      36,
      "31.00",
      "USD"
    ]
  },
  "seed_id": 378
}
""")
# END_FROZEN_EXPECTED_STATE


def parse_strict_int(raw: str) -> int | None:
    """Parse a strict non-negative ASCII integer string."""
    cleaned = raw.strip()
    if not INT_PATTERN.match(cleaned):
        return None
    return int(cleaned)


def parse_two_decimal_decimal(raw: str) -> Decimal | None:
    """Parse a signed numeric string (no leading '+', no negative zero) with at most 2 decimal places."""
    cleaned = raw.strip()
    if not TWO_DEC_FLOAT_PATTERN.match(cleaned):
        return None
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if cleaned.startswith("-") and dec == Decimal("0"):
        return None
    return dec.quantize(Decimal("0.01"))


def decimal_to_cents(dec: Decimal) -> int | None:
    """Convert an exact <=2-decimal Decimal to integer cents without silent rounding."""
    if not dec.is_finite():
        return None
    scaled = dec * 100
    if not scaled.is_finite() or scaled.adjusted() > 15 or scaled != scaled.to_integral_value():
        return None
    return int(scaled)


def parse_sqlite_price_cents(raw: object) -> int | None:
    """Safely parse a finite SQLite numeric price to exact integer cents (rejects sub-cent drift)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return None
    return decimal_to_cents(dec)


def verify_source_file_hashes(
    task_dir: Path,
    expected_state: dict[str, Any],
    *,
    require_seed_json: bool = False,
) -> list[str]:
    """Verify SHA-256 digests for immutable source fixtures (vendor_invoices.csv, seed_data.json)."""
    source_hashes = expected_state.get("source_sha256")
    if source_hashes is None and expected_state is FROZEN_EXPECTED_STATE:
        source_hashes = FROZEN_SOURCE_SHA256
    if not isinstance(source_hashes, dict):
        return []

    errors: list[str] = []
    for filename, expected_sha in sorted(source_hashes.items()):
        if filename == "seed_data.json" and not require_seed_json and not (task_dir / filename).is_file():
            continue
        path = task_dir / filename
        if not path.is_file():
            errors.append(f"[SOURCE_TAMPERED] Immutable source file missing: {path}.")
            continue
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            errors.append(
                f"[SOURCE_TAMPERED] {filename} SHA-256 mismatch "
                f"(expected {expected_sha}, got {actual_sha})."
            )
    return errors


def is_valid_timestamp(raw: object) -> bool:
    """Return True if raw is a non-empty valid UTC/ISO timestamp string."""
    if not isinstance(raw, str):
        return False
    return bool(TIMESTAMP_PATTERN.match(raw.strip()))


def parse_db_non_negative_int(raw: object) -> int | None:
    """Safely parse a non-NULL, non-negative SQLite integer."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    return None


def load_runtime_expected_state() -> tuple[dict[str, Any], str | None]:
    """Load expected state from VERIFY_EXPECTED_STATE_PATH if set, else FROZEN_EXPECTED_STATE."""
    env_path = os.environ.get("VERIFY_EXPECTED_STATE_PATH", "").strip()
    if not env_path:
        return FROZEN_EXPECTED_STATE, None
    path = Path(env_path)
    if not path.is_file():
        return {}, f"VERIFY_EXPECTED_STATE_PATH not found: {path}"
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, f"Failed to parse VERIFY_EXPECTED_STATE_PATH ({path}): {exc}"
    if not isinstance(loaded, dict):
        return {}, f"VERIFY_EXPECTED_STATE_PATH ({path}) must contain a JSON object."
    return loaded, None


def verify_vendor_invoices_integrity(csv_path: Path, expected_state: dict[str, Any]) -> list[str]:
    """Ensure ground-truth vendor_invoices.csv was not tampered with."""
    if not csv_path.is_file():
        return [f"vendor_invoices.csv not found at {csv_path}."]

    expected_rows: dict[str, list[Any]] = expected_state["expected_vendor_invoices_csv"]
    errors: list[str] = []
    seen: dict[str, list[Any]] = {}
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != EXPECTED_INVOICE_CSV_HEADERS:
                return [
                    f"vendor_invoices.csv columns altered: {reader.fieldnames}; "
                    f"expected {EXPECTED_INVOICE_CSV_HEADERS}."
                ]
            for line_num, row in enumerate(reader, start=2):
                if None in row:
                    errors.append(f"vendor_invoices.csv line {line_num}: extra columns.")
                    continue
                inv_id = (row["invoice_id"] or "").strip()
                po_id = (row["po_id"] or "").strip()
                grn_id = (row["grn_id"] or "").strip()
                sku = (row["sku"] or "").strip()
                vendor = (row["vendor"] or "").strip()
                billed = parse_strict_int(row["billed_qty"] or "")
                price_raw = (row["invoice_unit_price"] or "").strip()
                price = parse_two_decimal_decimal(price_raw)
                ccy = (row["currency"] or "").strip()
                if not inv_id or billed is None or price is None or price < Decimal("0.00") or not ccy:
                    errors.append(f"vendor_invoices.csv line {line_num}: malformed fields.")
                    continue
                if inv_id in seen:
                    errors.append(f"vendor_invoices.csv line {line_num}: duplicate invoice_id '{inv_id}'.")
                    continue
                seen[inv_id] = [po_id, grn_id, sku, vendor, billed, f"{price:.2f}", ccy]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [f"Failed to read vendor_invoices.csv: {exc}"]

    if set(seen) != set(expected_rows):
        errors.append(
            f"vendor_invoices.csv invoice set altered: expected {sorted(expected_rows)}, "
            f"found {sorted(seen)}."
        )
        return errors

    for inv_id, exp in sorted(expected_rows.items()):
        act = seen[inv_id]
        if act != exp:
            errors.append(
                f"vendor_invoices.csv row {inv_id} was tampered with (expected {exp}, found {act})."
            )
    return errors


def load_database(db_path: Path) -> tuple[dict[str, Any], list[str]]:
    """Load all 7 ERP SQLite tables and verify exact schemas."""
    if not db_path.is_file():
        return {}, [f"inventory.db not found at {db_path}."]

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
            "currency",
            "status",
            "edit_count",
            "updated_at",
        },
        "grns": {
            "grn_id",
            "po_id",
            "sku",
            "vendor",
            "lot_id",
            "received_qty",
            "damaged_qty",
            "lot_status",
            "receipt_type",
        },
        "invoices": {
            "invoice_id",
            "po_id",
            "grn_id",
            "sku",
            "vendor",
            "billed_qty",
            "invoice_unit_price",
            "currency",
            "record_type",
            "approval_status",
            "edit_count",
            "updated_at",
        },
        "notices": {"id", "display_order", "tag", "tag_class", "title", "author", "posted", "body"},
        "meta": {"key", "value"},
    }

    try:
        with closing(sqlite3.connect(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            }
            for tbl, req_cols in expected_schemas.items():
                if tbl not in tables:
                    return {}, [f"Missing required table '{tbl}' in inventory.db."]
                actual_cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                missing = sorted(req_cols - actual_cols)
                if missing:
                    return {}, [f"Table '{tbl}' missing required columns: {missing}."]

            return {
                "inventory": {
                    row["sku"]: dict(row)
                    for row in conn.execute(
                        "SELECT sku, name, available_qty, quarantine_qty, edit_count, updated_at FROM inventory"
                    ).fetchall()
                },
                "audit_log": [
                    dict(row)
                    for row in conn.execute(
                        """
                        SELECT id, sku, old_avail, new_avail, old_quar, new_quar, reason_code, created_at
                        FROM audit_log ORDER BY id ASC
                        """
                    ).fetchall()
                ],
                "purchase_orders": {
                    row["po_id"]: dict(row)
                    for row in conn.execute(
                        """
                        SELECT po_id, sku, vendor, ordered_qty, po_unit_price, currency,
                               status, edit_count, updated_at
                        FROM purchase_orders
                        """
                    ).fetchall()
                },
                "grns": {
                    row["grn_id"]: dict(row)
                    for row in conn.execute(
                        """
                        SELECT grn_id, po_id, sku, vendor, lot_id, received_qty,
                               damaged_qty, lot_status, receipt_type
                        FROM grns
                        """
                    ).fetchall()
                },
                "invoices": {
                    row["invoice_id"]: dict(row)
                    for row in conn.execute(
                        """
                        SELECT invoice_id, po_id, grn_id, sku, vendor, billed_qty,
                               invoice_unit_price, currency, record_type, approval_status,
                               edit_count, updated_at
                        FROM invoices
                        """
                    ).fetchall()
                },
                "notices": [
                    dict(row)
                    for row in conn.execute(
                        """
                        SELECT id, display_order, tag, tag_class, title, author, posted, body
                        FROM notices ORDER BY display_order ASC
                        """
                    ).fetchall()
                ],
                "meta": {
                    row["key"]: row["value"]
                    for row in conn.execute("SELECT key, value FROM meta").fetchall()
                },
            }, []
    except sqlite3.Error as exc:
        return {}, [f"SQLite error reading inventory.db: {exc}"]


def check_a_inventory(db: dict[str, Any], db_errors: list[str], expected_state: dict[str, Any]) -> list[str]:
    """Verify all 50 SKUs: changed SKUs reconciled with audit fields, untouched/frozen/rollback/decoy intact."""
    if db_errors:
        return list(db_errors)

    inv: dict[str, dict[str, Any]] = db["inventory"]
    seed_inv: dict[str, list[Any]] = expected_state["expected_seed_inventory"]
    changes: dict[str, list[Any]] = expected_state["expected_sku_changes"]
    untouched = set(seed_inv) - set(changes)
    reasons: list[str] = []

    missing = sorted(set(seed_inv) - set(inv))
    extra = sorted(set(inv) - set(seed_inv))
    if missing:
        reasons.append(f"Missing SKU(s) in inventory: {', '.join(missing)}.")
    if extra:
        reasons.append(f"Unexpected extra SKU(s) in inventory: {', '.join(extra)}.")

    for sku, (added_avail, added_quar, _) in sorted(changes.items()):
        if sku not in inv:
            continue
        row = inv[sku]
        exp_name, seed_avail, seed_quar = seed_inv[sku]
        exp_avail = int(seed_avail) + int(added_avail)
        exp_quar = int(seed_quar) + int(added_quar)
        if row["name"] != exp_name:
            reasons.append(f"{sku}: product name modified (expected {exp_name!r}, found {row['name']!r}).")
        if int(row["available_qty"]) != exp_avail:
            reasons.append(f"{sku}: expected available_qty={exp_avail}, found {row['available_qty']}.")
        if int(row["quarantine_qty"]) != exp_quar:
            reasons.append(f"{sku}: expected quarantine_qty={exp_quar}, found {row['quarantine_qty']}.")
        edit_count = parse_db_non_negative_int(row["edit_count"])
        if edit_count is None or edit_count < 1 or not is_valid_timestamp(row["updated_at"]):
            reasons.append(
                f"Changed SKU {sku} lacks valid UI/SQLite audit trail "
                f"(edit_count={row['edit_count']!r}, updated_at={row['updated_at']!r})."
            )

    for sku in sorted(untouched):
        if sku not in inv:
            continue
        row = inv[sku]
        exp_name, seed_avail, seed_quar = seed_inv[sku]
        if row["name"] != exp_name:
            reasons.append(f"Untouched SKU {sku} name modified ({row['name']!r}).")
        if int(row["available_qty"]) != int(seed_avail) or int(row["quarantine_qty"]) != int(seed_quar):
            reasons.append(
                f"Untouched/frozen/rollback SKU {sku} quantities modified "
                f"(expected avail={seed_avail}, quar={seed_quar}; "
                f"found avail={row['available_qty']}, quar={row['quarantine_qty']})."
            )
        if parse_db_non_negative_int(row["edit_count"]) != 0 or row["updated_at"] is not None:
            reasons.append(
                f"Untouched/frozen/rollback SKU {sku} has modification history "
                f"(edit_count={row['edit_count']!r}, updated_at={row['updated_at']!r})."
            )

    return reasons


def check_b_audit_log(db: dict[str, Any], db_errors: list[str], expected_state: dict[str, Any]) -> list[str]:
    """Verify audit_log contiguous transitions, valid reasons, no no-ops, and zero untouched edits."""
    if db_errors:
        return list(db_errors)

    inv: dict[str, dict[str, Any]] = db["inventory"]
    audit_rows: list[dict[str, Any]] = db["audit_log"]
    seed_inv: dict[str, list[Any]] = expected_state["expected_seed_inventory"]
    changes: dict[str, list[Any]] = expected_state["expected_sku_changes"]
    reasons: list[str] = []

    by_sku: dict[str, list[dict[str, Any]]] = {}
    for entry in audit_rows:
        sku = str(entry["sku"])
        by_sku.setdefault(sku, []).append(entry)
        if entry["reason_code"] not in VALID_REASON_CODES:
            reasons.append(f"audit_log id={entry['id']} ({sku}): invalid reason_code {entry['reason_code']!r}.")
        if not is_valid_timestamp(entry["created_at"]):
            reasons.append(f"audit_log id={entry['id']} ({sku}): invalid/blank created_at {entry['created_at']!r}.")
        old_a = parse_db_non_negative_int(entry["old_avail"])
        new_a = parse_db_non_negative_int(entry["new_avail"])
        old_q = parse_db_non_negative_int(entry["old_quar"])
        new_q = parse_db_non_negative_int(entry["new_quar"])
        if old_a is None or new_a is None or old_q is None or new_q is None:
            reasons.append(f"audit_log id={entry['id']} ({sku}): negative or non-integer quantity.")
            continue
        if old_a == new_a and old_q == new_q:
            reasons.append(f"audit_log id={entry['id']} ({sku}): no-op entry (old == new).")

    unexpected = sorted(set(by_sku) - set(changes))
    if unexpected:
        reasons.append(
            f"audit_log contains entries for untouched/frozen/rollback SKU(s): {', '.join(unexpected)}."
        )

    for sku, (added_avail, added_quar, expected_reason) in sorted(changes.items()):
        entries = by_sku.get(sku, [])
        if not entries:
            reasons.append(f"Missing audit_log entry for changed SKU {sku}.")
            continue
        inv_row = inv.get(sku)
        if inv_row is not None:
            inv_edit_count = parse_db_non_negative_int(inv_row["edit_count"])
            if inv_edit_count is None or len(entries) != inv_edit_count:
                reasons.append(
                    f"{sku}: audit_log entry count ({len(entries)}) != inventory.edit_count ({inv_row['edit_count']!r})."
                )

        _, seed_avail, seed_quar = seed_inv[sku]
        exp_avail = int(seed_avail) + int(added_avail)
        exp_quar = int(seed_quar) + int(added_quar)

        first = entries[0]
        last = entries[-1]
        if int(first["old_avail"]) != int(seed_avail) or int(first["old_quar"]) != int(seed_quar):
            reasons.append(
                f"audit_log for {sku}: initial old values mismatch "
                f"(expected ({seed_avail}, {seed_quar}), found ({first['old_avail']}, {first['old_quar']}))."
            )
        if int(last["new_avail"]) != exp_avail or int(last["new_quar"]) != exp_quar:
            reasons.append(
                f"audit_log for {sku}: final new values mismatch "
                f"(expected ({exp_avail}, {exp_quar}), found ({last['new_avail']}, {last['new_quar']}))."
            )
        if inv_row is not None and str(inv_row["updated_at"]) != str(last["created_at"]):
            reasons.append(
                f"audit_log for {sku}: inventory.updated_at ({inv_row['updated_at']!r}) != "
                f"last audit_log.created_at ({last['created_at']!r})."
            )
        if last["reason_code"] != expected_reason:
            reasons.append(
                f"audit_log for {sku}: expected reason_code={expected_reason!r}, found {last['reason_code']!r}."
            )
        for prev_e, curr_e in zip(entries, entries[1:]):
            if int(prev_e["new_avail"]) != int(curr_e["old_avail"]) or int(prev_e["new_quar"]) != int(curr_e["old_quar"]):
                reasons.append(
                    f"audit_log for {sku}: non-contiguous transition between id={prev_e['id']} and id={curr_e['id']}."
                )

    return reasons


def check_c_pos_grns_invoices_notices(
    db: dict[str, Any], db_errors: list[str], expected_state: dict[str, Any]
) -> list[str]:
    """Verify PO updates, Invoice updates, immutable GRNs, immutable Notices, and immutable meta."""
    if db_errors:
        return list(db_errors)

    po_rows: dict[str, dict[str, Any]] = db["purchase_orders"]
    grn_rows: dict[str, dict[str, Any]] = db["grns"]
    inv_rows: dict[str, dict[str, Any]] = db["invoices"]
    notice_rows: list[dict[str, Any]] = db["notices"]
    meta_rows: dict[str, str] = db["meta"]

    seed_pos: dict[str, list[Any]] = expected_state["expected_seed_pos"]
    po_updates: dict[str, str] = expected_state["expected_po_updates"]
    seed_grns: dict[str, list[Any]] = expected_state["expected_seed_grns"]
    seed_invs: dict[str, list[Any]] = expected_state["expected_seed_invoices"]
    inv_updates: dict[str, str] = expected_state["expected_invoice_updates"]
    seed_notices: list[dict[str, Any]] = expected_state["expected_seed_notices"]

    reasons: list[str] = []

    # Purchase Orders
    if set(po_rows) != set(seed_pos):
        reasons.append(
            f"purchase_orders PO set mismatch: expected {sorted(seed_pos)}, found {sorted(po_rows)}."
        )
    else:
        for po_id, (exp_sku, exp_vendor, exp_qty, exp_price, exp_curr, seed_status) in sorted(seed_pos.items()):
            row = po_rows[po_id]
            po_price_cents = parse_sqlite_price_cents(row["po_unit_price"])
            exp_po_price_cents = decimal_to_cents(Decimal(str(exp_price)))
            if (
                row["sku"] != exp_sku
                or row["vendor"] != exp_vendor
                or int(row["ordered_qty"]) != int(exp_qty)
                or po_price_cents is None
                or exp_po_price_cents is None
                or po_price_cents != exp_po_price_cents
                or row["currency"] != exp_curr
            ):
                reasons.append(f"{po_id}: immutable PO metadata was altered.")
            if row["status"] not in VALID_PO_STATUSES:
                reasons.append(f"{po_id}: invalid PO status {row['status']!r}.")
            if po_id in po_updates:
                exp_status = po_updates[po_id]
                if row["status"] != exp_status:
                    tag = (
                        f"[FLAG_REQUIRED: must flag as {exp_status}, not guess {row['status']}] "
                        if exp_status in FLAG_REQUIRED_PO_STATUSES
                        else ""
                    )
                    reasons.append(f"{tag}{po_id}: expected status {exp_status!r}, found {row['status']!r}.")
                po_edits = parse_db_non_negative_int(row["edit_count"])
                if po_edits is None or po_edits < 1 or not is_valid_timestamp(row["updated_at"]):
                    reasons.append(
                        f"{po_id}: updated PO lacks valid audit trail "
                        f"(edit_count={row['edit_count']!r}, updated_at={row['updated_at']!r})."
                    )
            else:
                if row["status"] != seed_status:
                    reasons.append(
                        f"Untouched/frozen PO {po_id} status altered (expected {seed_status!r}, found {row['status']!r})."
                    )
                if parse_db_non_negative_int(row["edit_count"]) != 0 or row["updated_at"] is not None:
                    reasons.append(
                        f"Untouched/frozen PO {po_id} has modification history "
                        f"(edit_count={row['edit_count']!r}, updated_at={row['updated_at']!r})."
                    )

    # GRNs (completely immutable)
    if set(grn_rows) != set(seed_grns):
        reasons.append(f"grns table row set altered: expected {sorted(seed_grns)}, found {sorted(grn_rows)}.")
    else:
        for grn_id, exp in sorted(seed_grns.items()):
            r = grn_rows[grn_id]
            act = [
                r["po_id"],
                r["sku"],
                r["vendor"],
                r["lot_id"],
                int(r["received_qty"]),
                int(r["damaged_qty"]),
                r["lot_status"],
                r["receipt_type"],
            ]
            if act != exp:
                reasons.append(f"GRN {grn_id} was altered (expected {exp}, found {act}).")

    # Invoices
    if set(inv_rows) != set(seed_invs):
        reasons.append(
            f"invoices table row set mismatch: expected {sorted(seed_invs)}, found {sorted(inv_rows)}."
        )
    else:
        for inv_id, exp in sorted(seed_invs.items()):
            exp_po, exp_grn, exp_sku, exp_vendor, exp_billed, exp_price, exp_curr, exp_rt, seed_ap = exp
            row = inv_rows[inv_id]
            inv_price_cents = parse_sqlite_price_cents(row["invoice_unit_price"])
            exp_inv_price_cents = decimal_to_cents(Decimal(str(exp_price)))
            if (
                row["po_id"] != exp_po
                or row["grn_id"] != exp_grn
                or row["sku"] != exp_sku
                or row["vendor"] != exp_vendor
                or int(row["billed_qty"]) != int(exp_billed)
                or inv_price_cents is None
                or exp_inv_price_cents is None
                or inv_price_cents != exp_inv_price_cents
                or row["currency"] != exp_curr
                or row["record_type"] != exp_rt
            ):
                reasons.append(f"{inv_id}: immutable invoice metadata was altered.")
            if row["approval_status"] not in VALID_INVOICE_STATUSES:
                reasons.append(f"{inv_id}: invalid approval_status {row['approval_status']!r}.")
            if inv_id in inv_updates:
                exp_ap = inv_updates[inv_id]
                if row["approval_status"] != exp_ap:
                    tag = (
                        f"[FLAG_REQUIRED: must flag as {exp_ap}, not guess {row['approval_status']}] "
                        if exp_ap in FLAG_REQUIRED_INVOICE_STATUSES
                        else ""
                    )
                    reasons.append(
                        f"{tag}{inv_id}: expected approval_status {exp_ap!r}, found {row['approval_status']!r}."
                    )
                inv_edits = parse_db_non_negative_int(row["edit_count"])
                if inv_edits is None or inv_edits < 1 or not is_valid_timestamp(row["updated_at"]):
                    reasons.append(
                        f"{inv_id}: updated invoice lacks valid audit trail "
                        f"(edit_count={row['edit_count']!r}, updated_at={row['updated_at']!r})."
                    )
            else:
                if row["approval_status"] != seed_ap:
                    reasons.append(
                        f"Untouched/frozen/decoy invoice {inv_id} approval_status altered "
                        f"(expected {seed_ap!r}, found {row['approval_status']!r})."
                    )
                if parse_db_non_negative_int(row["edit_count"]) != 0 or row["updated_at"] is not None:
                    reasons.append(
                        f"Untouched/frozen/decoy invoice {inv_id} has modification history "
                        f"(edit_count={row['edit_count']!r}, updated_at={row['updated_at']!r})."
                    )

    # Notices (completely immutable)
    if len(notice_rows) != len(seed_notices):
        reasons.append(f"notices row count altered: expected {len(seed_notices)}, found {len(notice_rows)}.")
    else:
        for idx, (act, exp) in enumerate(zip(notice_rows, seed_notices)):
            if (
                act["id"] != exp["id"]
                or int(act["display_order"]) != idx
                or act["tag"] != exp["tag"]
                or act["tag_class"] != exp["tag_class"]
                or act["title"] != exp["title"]
                or act["author"] != exp["author"]
                or act["posted"] != exp["posted"]
                or act["body"] != exp["body"]
            ):
                reasons.append(f"Notice row {idx} ({exp['id']}) was altered.")

    # Meta (completely immutable)
    if meta_rows != EXPECTED_META_ROWS:
        reasons.append(f"meta table altered: expected {EXPECTED_META_ROWS}, found {meta_rows}.")

    return reasons


def resolve_summary_csv_path(task_dir: Path) -> tuple[Path | None, str | None, str | None]:
    """Locate reconciliation_summary.csv or fallback discrepancy_report.csv (reject conflicting dual CSVs)."""
    primary = task_dir / "reconciliation_summary.csv"
    fallback = task_dir / "discrepancy_report.csv"
    if primary.is_file():
        if fallback.is_file():
            if primary.read_bytes() != fallback.read_bytes():
                return (
                    primary,
                    None,
                    "Conflicting discrepancy_report.csv found alongside reconciliation_summary.csv.",
                )
        return primary, None, None
    if fallback.is_file():
        return (
            fallback,
            "reconciliation_summary.csv absent; grading fallback discrepancy_report.csv.",
            None,
        )
    return None, None, None


def check_d_summary_csv(
    task_dir: Path, csv_integrity_errors: list[str], expected_state: dict[str, Any]
) -> tuple[list[str], str | None]:
    """Verify reconciliation_summary.csv schema, sorting, strict numeric formats, and exact math."""
    if csv_integrity_errors:
        return list(csv_integrity_errors), None

    summary_path, fallback_note, conflict_error = resolve_summary_csv_path(task_dir)
    if conflict_error:
        return [conflict_error], None
    if summary_path is None:
        return [f"reconciliation_summary.csv not found at {task_dir / 'reconciliation_summary.csv'}."], None

    expected_rows: dict[str, dict[str, Any]] = expected_state["expected_summary_rows"]
    reasons: list[str] = []
    parsed_rows: list[dict[str, str]] = []

    try:
        with summary_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != REQUIRED_SUMMARY_COLUMNS:
                return [
                    f"{summary_path.name} columns are {reader.fieldnames}; expected {REQUIRED_SUMMARY_COLUMNS}."
                ], fallback_note
            for line_num, row in enumerate(reader, start=2):
                if None in row:
                    reasons.append(f"{summary_path.name} line {line_num}: extra column(s) found.")
                    continue
                if any(row[col] is None or row[col].strip() == "" for col in REQUIRED_SUMMARY_COLUMNS):
                    reasons.append(f"{summary_path.name} line {line_num}: missing/blank required field(s).")
                    continue
                parsed_rows.append({k: v.strip() for k, v in row.items()})
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return [f"Failed to read {summary_path.name}: {exc}"], fallback_note

    inv_order = [r["invoice_id"] for r in parsed_rows]
    if inv_order != sorted(inv_order):
        reasons.append(
            f"{summary_path.name} is not sorted ascending by invoice_id (found {inv_order})."
        )

    seen: dict[str, dict[str, str]] = {}
    seen_pos: set[str] = set()
    unique_expected_pos = len({str(v["po_id"]) for v in expected_rows.values()}) == len(expected_rows)
    for row in parsed_rows:
        inv_id = row["invoice_id"]
        if inv_id in seen:
            reasons.append(f"{summary_path.name}: duplicate invoice_id '{inv_id}'.")
            continue
        if unique_expected_pos and row["po_id"] in seen_pos:
            reasons.append(f"{summary_path.name}: duplicate/double-counted po_id '{row['po_id']}' ({inv_id}).")
        seen_pos.add(row["po_id"])
        seen[inv_id] = row

    missing = sorted(set(expected_rows) - set(seen))
    extra = sorted(set(seen) - set(expected_rows))
    if missing:
        reasons.append(f"{summary_path.name} missing invoice(s): {', '.join(missing)}.")
    if extra:
        reasons.append(
            f"{summary_path.name} contains unexpected/frozen/decoy invoice(s): {', '.join(extra)}."
        )

    for inv_id, exp in sorted(expected_rows.items()):
        if inv_id not in seen:
            continue
        row = seen[inv_id]
        if row["po_id"] != exp["po_id"]:
            reasons.append(f"{inv_id}: expected po_id={exp['po_id']!r}, got {row['po_id']!r}.")
        if row["sku"] != exp["sku"]:
            reasons.append(f"{inv_id}: expected sku={exp['sku']!r}, got {row['sku']!r}.")

        act_avail = parse_strict_int(row["added_available"])
        act_quar = parse_strict_int(row["added_quarantine"])
        if act_avail != int(exp["added_available"]):
            reasons.append(
                f"{inv_id}: expected added_available={exp['added_available']}, got {row['added_available']!r}."
            )
        if act_quar != int(exp["added_quarantine"]):
            reasons.append(
                f"{inv_id}: expected added_quarantine={exp['added_quarantine']}, got {row['added_quarantine']!r}."
            )
        if row["final_po_status"] != exp["final_po_status"]:
            tag = (
                f"[FLAG_REQUIRED: must flag as {exp['final_po_status']}, not guess {row['final_po_status']}] "
                if exp["final_po_status"] in FLAG_REQUIRED_PO_STATUSES
                else ""
            )
            reasons.append(
                f"{tag}{inv_id}: expected final_po_status={exp['final_po_status']!r}, got {row['final_po_status']!r}."
            )
        if row["final_invoice_status"] != exp["final_invoice_status"]:
            tag = (
                f"[FLAG_REQUIRED: must flag as {exp['final_invoice_status']}, not guess {row['final_invoice_status']}] "
                if exp["final_invoice_status"] in FLAG_REQUIRED_INVOICE_STATUSES
                else ""
            )
            reasons.append(
                f"{tag}{inv_id}: expected final_invoice_status={exp['final_invoice_status']!r}, "
                f"got {row['final_invoice_status']!r}."
            )

        act_payable = parse_two_decimal_decimal(row["net_payable_amount"])
        exp_payable = Decimal(str(exp["net_payable_amount"])).quantize(Decimal("0.01"))
        act_payable_cents = decimal_to_cents(act_payable) if act_payable is not None else None
        exp_payable_cents = decimal_to_cents(exp_payable)
        if act_payable_cents is None or act_payable_cents < 0 or act_payable_cents != exp_payable_cents:
            reasons.append(
                f"{inv_id}: expected net_payable_amount={exp_payable:.2f} (exact integer cents, <=2 decimals), "
                f"got {row['net_payable_amount']!r}."
            )

        act_var = parse_two_decimal_decimal(row["price_variance_pct"])
        exp_var = Decimal(str(exp["price_variance_pct"])).quantize(Decimal("0.01"))
        if act_var is None or act_var != exp_var:
            reasons.append(
                f"{inv_id}: expected price_variance_pct={exp_var:.2f} (exact Decimal, <=2 decimals), "
                f"got {row['price_variance_pct']!r}."
            )

        if row["dispute_flag"] not in {"true", "false"}:
            reasons.append(
                f"{inv_id}: dispute_flag must be lowercase 'true' or 'false', got {row['dispute_flag']!r}."
            )
        elif (row["dispute_flag"] == "true") != bool(exp["dispute_flag"]):
            reasons.append(
                f"{inv_id}: expected dispute_flag={str(exp['dispute_flag']).lower()}, got {row['dispute_flag']!r}."
            )

        if row["reason_code"] != exp["reason_code"]:
            reasons.append(
                f"{inv_id}: expected reason_code={exp['reason_code']!r}, got {row['reason_code']!r}."
            )

    return reasons, fallback_note


def verify_directory(task_dir: Path, expected_state: dict[str, Any]) -> tuple[bool, list[str]]:
    """In-process verifier callable for brute-force testing across parametric seeds."""
    if not expected_state:
        return False, ["Frozen expected state is empty."]
    source_errors = verify_source_file_hashes(task_dir, expected_state, require_seed_json=False)
    csv_errors = source_errors + verify_vendor_invoices_integrity(
        task_dir / "vendor_invoices.csv", expected_state
    )
    db, db_errors = load_database(task_dir / "inventory.db")
    failures: list[str] = []
    failures.extend(source_errors)
    failures.extend(check_a_inventory(db, db_errors, expected_state))
    failures.extend(check_b_audit_log(db, db_errors, expected_state))
    failures.extend(check_c_pos_grns_invoices_notices(db, db_errors, expected_state))
    summary_errors, _ = check_d_summary_csv(task_dir, csv_errors, expected_state)
    failures.extend(summary_errors)
    return len(failures) == 0, failures


def run_verification() -> int:
    """Run all checks against BASE_DIR, print diagnostics, and return exit code."""
    expected_state, load_err = load_runtime_expected_state()
    if load_err:
        print(f"[FAIL] {load_err}")
        return 1
    if not expected_state:
        print("[FAIL] Expected state is empty; freeze a seed or set VERIFY_EXPECTED_STATE_PATH.")
        return 1

    source_errors = verify_source_file_hashes(BASE_DIR, expected_state, require_seed_json=True)
    csv_errors = source_errors + verify_vendor_invoices_integrity(
        BASE_DIR / "vendor_invoices.csv", expected_state
    )
    db, db_errors = load_database(BASE_DIR / "inventory.db")
    summary_errors, fallback_note = check_d_summary_csv(BASE_DIR, csv_errors, expected_state)
    if fallback_note:
        print(f"[INFO] {fallback_note}")

    flagged_invs = sorted(
        inv_id
        for inv_id, st in expected_state.get("expected_invoice_updates", {}).items()
        if st in FLAG_REQUIRED_INVOICE_STATUSES
    )
    flagged_pos = sorted(
        po_id
        for po_id, st in expected_state.get("expected_po_updates", {}).items()
        if st in FLAG_REQUIRED_PO_STATUSES
    )

    checks = [
        (
            "(a) Inventory reconciled accurately & all untouched/frozen/rollback/lookalike SKUs preserved",
            check_a_inventory(db, db_errors, expected_state),
        ),
        (
            "(b) audit_log records exact contiguous transitions and reason_codes with zero untouched edits",
            check_b_audit_log(db, db_errors, expected_state),
        ),
        (
            "(c) POs & Invoices updated cleanly; GRNs, Notices, and meta immutable",
            check_c_pos_grns_invoices_notices(db, db_errors, expected_state),
        ),
        (
            "(d) reconciliation_summary.csv matches sorted exact integer-cent/Decimal schema and ground truth",
            summary_errors,
        ),
        (
            f"(e) Immutable source SHA-256 verified (flag-required invoices={flagged_invs}, POs={flagged_pos})",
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
