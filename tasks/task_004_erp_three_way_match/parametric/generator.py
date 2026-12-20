"""Deterministic parametric generator, ground-truth solver, and freezer for task_004_erp_three_way_match."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Any

TASK_DIR = Path(__file__).resolve().parent.parent

# Fixed 50-SKU catalog (SKU-001..SKU-047 + lookalike decoys SKU-140, SKU-270, SKU-310).
SKU_CATALOG: list[tuple[str, str]] = [
    ("SKU-001", "Wireless Barcode Scanner"),
    ("SKU-002", "Thermal Label Printer"),
    ("SKU-003", "USB-C Industrial Dock"),
    ("SKU-004", "24-Port Managed Switch"),
    ("SKU-005", "Cat6A Shielded Patch Cable"),
    ("SKU-006", "27-inch Rugged Monitor"),
    ("SKU-007", "RFID Handheld Reader"),
    ("SKU-008", "Heavy-Duty Carton Sealer"),
    ("SKU-009", "Ergonomic Scanner Holster"),
    ("SKU-010", "Surge Protector Strip (8-Outlet)"),
    ("SKU-011", "PoE+ Injector Module"),
    ("SKU-012", "SFP+ 10G Fiber Transceiver"),
    ("SKU-013", "DisplayPort 1.4 Cable (2m)"),
    ("SKU-014", "Industrial Barcode Scanner Pro"),
    ("SKU-015", "Pallet Stretch Wrap Film"),
    ("SKU-016", "Anti-Static ESD Wrist Strap"),
    ("SKU-017", "Automated Label Dispenser"),
    ("SKU-018", "Fanless Warehouse Thin Client"),
    ("SKU-019", "Ultrasonic Proximity Sensor"),
    ("SKU-020", "Laser Distance Meter"),
    ("SKU-021", "Bluetooth Mobile Printer"),
    ("SKU-022", "48-Port Cat6 Patch Panel"),
    ("SKU-023", "4x4 HDMI Matrix Switch"),
    ("SKU-024", "Steel Security Cable Lock"),
    ("SKU-025", "Resin Thermal Transfer Ribbon"),
    ("SKU-026", "ESD Workstation Floor Mat"),
    ("SKU-027", "Thermal Transfer Label Engine"),
    ("SKU-028", "Modular Picking Bin Pack"),
    ("SKU-029", "Digital Freight Scale (300lb)"),
    ("SKU-030", "Slotted Cable Raceway Kit"),
    ("SKU-031", "Heavy-Duty Pallet Strapping Coil"),
    ("SKU-032", "Forklift Safety Beacon LED"),
    ("SKU-033", "Steel Dock Bumper Pad"),
    ("SKU-034", "Rechargeable Scanner Battery"),
    ("SKU-035", "Cold-Storage Thermal Glove"),
    ("SKU-036", "High-Visibility Safety Vest"),
    ("SKU-037", "Aluminum Hand Truck Frame"),
    ("SKU-038", "Polyester Kraft Packing Tape"),
    ("SKU-039", "Wireless Dock Temperature Probe"),
    ("SKU-040", "Steel Mezzanine Guardrail Pin"),
    ("SKU-041", "Magnetic Shelf Label Holder"),
    ("SKU-042", "Lithium Backup Pack (24V)"),
    ("SKU-043", "Pneumatic Nailer Nozzle Kit"),
    ("SKU-044", "Dock Leveler Hydraulic Seal"),
    ("SKU-045", "Corrugated Shipping Divider"),
    ("SKU-046", "Nylon Cargo Tie-Down Ratchet"),
    ("SKU-047", "Stainless Pallet Jack Axle"),
    ("SKU-140", "Industrial Barcode Scanner Lite"),
    ("SKU-270", "Thermal Transfer Label Cutter"),
    ("SKU-310", "Heavy-Duty Pallet Strapping Clip"),
]
SKU_NAME_MAP: dict[str, str] = dict(SKU_CATALOG)

LOOKALIKE_PAIRS: list[tuple[str, str]] = [
    ("SKU-014", "SKU-140"),
    ("SKU-027", "SKU-270"),
    ("SKU-031", "SKU-310"),
]

VENDORS: list[str] = [
    "Pacific Freight Supply",
    "Meridian Hardware Co",
    "Northstar Robotics",
    "Vanguard Sensors",
    "Atlas Electrical",
    "Apex Industrial",
    "Summit Packaging",
    "Cascade Logistics",
    "Ironclad Fasteners",
    "Horizon Electronics",
]

REASON_CODES: tuple[str, ...] = (
    "RECEIPT_OK",
    "DAMAGE_SPLIT",
    "LOT_RECALL",
    "CASE_CONVERSION",
    "ROLLBACK_REVERSAL",
    "SHORT_SHIP_HOLD",
)
PO_STATUSES: tuple[str, ...] = ("Open", "Partial", "Closed", "Disputed", "OnHold")
INVOICE_STATUSES: tuple[str, ...] = ("Pending", "Approved", "Escalated", "Quarantined", "Rejected")

INVOICE_CSV_HEADERS: list[str] = [
    "invoice_id",
    "po_id",
    "grn_id",
    "sku",
    "vendor",
    "billed_qty",
    "invoice_unit_price",
    "currency",
]

SUMMARY_CSV_HEADERS: list[str] = [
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

# Archetype roles guaranteed in every seed.
ARCHETYPES: tuple[str, ...] = (
    "clean_ok",
    "damage_short",
    "case_conversion_dispute",
    "quarantine_3hop",
    "recalled_lot_fx",
    "overbill_short_ship",
    "high_value_escalation",
    "rollback_grn",
    "audit_freeze",
)


def round_money(value: Decimal) -> Decimal:
    """Round a Decimal to exactly 2 decimal places using standard half-up rounding."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def has_no_halfway_tie(exact_value: Decimal) -> bool:
    """Return True if exact_value is clearly away from a 0.005 rounding midpoint."""
    scaled = exact_value * Decimal("100")
    frac = abs(scaled - scaled.to_integral_value(rounding=ROUND_HALF_UP))
    return frac <= Decimal("0.45")


def _pick_price_for_variance(
    rng: random.Random,
    *,
    po_usd_price: Decimal,
    fx_rate: Decimal,
    min_pct: Decimal,
    max_pct: Decimal,
    inv_in_usd: bool,
) -> tuple[Decimal, Decimal]:
    """Choose a 2-decimal invoice price whose exact USD variance lies strictly in [min_pct, max_pct]."""
    # Step in exact 0.25 or 0.50 increments (when non-USD, ensure exact USD product to 2 decimals).
    candidates: list[tuple[Decimal, Decimal]] = []
    if inv_in_usd:
        lo_cents = int((po_usd_price * (Decimal("1") + min_pct / Decimal("100")) * 100).to_integral_value())
        hi_cents = int((po_usd_price * (Decimal("1") + max_pct / Decimal("100")) * 100).to_integral_value()) + 2
        for cents in range(max(1, lo_cents - 1), hi_cents + 1):
            inv_usd = Decimal(cents) / Decimal("100")
            exact_pct = ((inv_usd - po_usd_price) / po_usd_price) * Decimal("100")
            if min_pct <= exact_pct <= max_pct and has_no_halfway_tie(exact_pct):
                candidates.append((inv_usd, round_money(exact_pct)))
    else:
        # Restrict raw foreign price to integer or .50 so inv_raw * fx_rate is exact to 2 decimals.
        lo_half = int((po_usd_price * (Decimal("1") + min_pct / Decimal("100")) / fx_rate * 2))
        hi_half = int((po_usd_price * (Decimal("1") + max_pct / Decimal("100")) / fx_rate * 2)) + 3
        for half_idx in range(max(2, lo_half - 1), hi_half + 1):
            inv_raw = Decimal(half_idx) / Decimal("2")
            inv_usd = inv_raw * fx_rate
            if inv_usd != round_money(inv_usd):
                continue
            exact_pct = ((inv_usd - po_usd_price) / po_usd_price) * Decimal("100")
            if min_pct <= exact_pct <= max_pct and has_no_halfway_tie(exact_pct):
                candidates.append((round_money(inv_raw), round_money(exact_pct)))
    if not candidates:
        raise RuntimeError(
            f"No clean invoice price found for po_usd={po_usd_price}, fx={fx_rate}, range=[{min_pct}, {max_pct}]"
        )
    return rng.choice(candidates)


def generate_seed_data(seed_id: int) -> dict[str, Any]:
    """Generate a deterministic raw ERP seed payload (zero answers stored) for seed_id in 0..999."""
    if not (0 <= seed_id <= 999):
        raise ValueError(f"seed_id must be in 0..999, got {seed_id}")
    rng = random.Random(20260400 + seed_id * 7919)

    # 1. Choose 50 SKUs with randomized starting quantities.
    inventory_rows: list[dict[str, Any]] = []
    for sku, name in SKU_CATALOG:
        base_avail = rng.randint(8, 125)
        base_quar = rng.choice([0, 0, 0, 1, 2, 3, 4])
        inventory_rows.append(
            {
                "sku": sku,
                "name": name,
                "available_qty": base_avail,
                "quarantine_qty": base_quar,
            }
        )

    # Ensure lookalike targets SKU-014, SKU-027, SKU-031 are always among the 9 active archetypes.
    non_lookalike_pool = [
        sku for sku, _ in SKU_CATALOG if sku not in {"SKU-014", "SKU-027", "SKU-031", "SKU-140", "SKU-270", "SKU-310"}
    ]
    chosen_skus = ["SKU-014", "SKU-027", "SKU-031"] + rng.sample(non_lookalike_pool, 6)
    rng.shuffle(chosen_skus)

    # Assign distinct vendors for the 9 archetype POs + 1 inactive decoy vendor for noise memo.
    chosen_vendors = list(VENDORS)
    rng.shuffle(chosen_vendors)
    role_skus = dict(zip(ARCHETYPES, chosen_skus))
    role_vendors = dict(zip(ARCHETYPES, chosen_vendors[:9]))
    decoy_vendor = chosen_vendors[9]

    # 2. Policy parameters (all parameterized per seed with explicit temporal overrides!).
    var_old, var_final = rng.choice(
        [
            (Decimal("6.0"), Decimal("4.0")),
            (Decimal("5.5"), Decimal("4.0")),
            (Decimal("5.0"), Decimal("3.5")),
            (Decimal("4.0"), Decimal("5.5")),
            (Decimal("4.0"), Decimal("6.0")),
            (Decimal("3.5"), Decimal("5.0")),
        ]
    )
    escalation_threshold = Decimal(rng.choice([1200, 1500, 1800, 2000, 2200, 2500]))

    # Vendor case-pack 2-hop override chain (old -> final, always different!).
    case_mult_old, case_mult_final = rng.choice(
        [(6, 12), (8, 12), (10, 6), (12, 8), (6, 10), (12, 16), (16, 8)]
    )

    # FX rates with 2-hop override on the active foreign currency!
    fx_ccy = rng.choice(["EUR", "GBP", "CAD"])
    fx_table_old: dict[str, Decimal] = {
        "EUR": rng.choice([Decimal("1.06"), Decimal("1.08"), Decimal("1.10"), Decimal("1.12")]),
        "GBP": rng.choice([Decimal("1.24"), Decimal("1.26"), Decimal("1.28"), Decimal("1.30")]),
        "CAD": rng.choice([Decimal("0.72"), Decimal("0.74"), Decimal("0.76"), Decimal("0.78")]),
    }
    fx_delta = rng.choice([Decimal("-0.04"), Decimal("-0.02"), Decimal("0.02"), Decimal("0.04")])
    fx_final = fx_table_old[fx_ccy] + fx_delta
    if fx_final == fx_table_old[fx_ccy]:
        fx_final += Decimal("0.02")

    # 3-hop quarantine memo polarity: randomize Q->R->Q vs R->Q->R so models cannot memorize outcome!
    q_chain_final = rng.choice(["QUARANTINE_ALL", "RESTOCK_INTACT"])

    # Assign shuffled PO IDs (PO-2026-01..09) and GRN IDs (GRN-901..909) across the 9 archetypes.
    po_ids = [f"PO-2026-{i:02d}" for i in range(1, 10)]
    grn_ids = [f"GRN-{900 + i}" for i in range(1, 10)]
    rng.shuffle(po_ids)
    rng.shuffle(grn_ids)
    role_po = dict(zip(ARCHETYPES, po_ids))
    role_grn = dict(zip(ARCHETYPES, grn_ids))

    # Helper to construct clean exact-USD base prices.
    def make_usd_price(lo: int = 18, hi: int = 80) -> Decimal:
        return Decimal(rng.randint(lo, hi)).quantize(Decimal("0.01"))

    purchase_orders: list[dict[str, Any]] = []
    grns: list[dict[str, Any]] = []
    invoices: list[dict[str, Any]] = []
    inv_rows_spec: list[dict[str, Any]] = []

    # --- Archetype 1: clean_ok ---
    # Exact/over delivery, intact, below variance & escalation thresholds, USD.
    sku = role_skus["clean_ok"]
    vendor = role_vendors["clean_ok"]
    po_id = role_po["clean_ok"]
    grn_id = role_grn["clean_ok"]
    ordered = rng.randint(15, 28)
    received = ordered + rng.choice([0, 0, 2])
    po_price = make_usd_price(15, 34)
    while received * po_price >= escalation_threshold - Decimal("100") and po_price > Decimal("8.00"):
        po_price -= Decimal("2.00")
    inv_price = po_price
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-801", "received_qty": received, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "clean_ok", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 2: damage_short ---
    # Damaged units > 0, short-shipped, near-boundary variance BELOW var_final
    # (when var_final > var_old, place strictly BETWEEN var_old and var_final to trap stale threshold!).
    sku = role_skus["damage_short"]
    vendor = role_vendors["damage_short"]
    po_id = role_po["damage_short"]
    grn_id = role_grn["damage_short"]
    ordered = rng.randint(24, 40)
    received = ordered - rng.randint(4, 9)
    damaged = rng.randint(2, min(6, received - 6))
    po_price = Decimal(rng.choice([20, 24, 25, 30, 32, 36])).quantize(Decimal("0.01"))
    while (received - damaged) * po_price >= escalation_threshold - Decimal("150") and po_price > Decimal("12.00"):
        po_price -= Decimal("4.00")
    if var_final > var_old:
        v_lo = var_old + Decimal("0.20")
        v_hi = var_final - Decimal("0.20")
    else:
        v_lo = max(Decimal("0.50"), var_final - Decimal("0.90"))
        v_hi = var_final - Decimal("0.15")
    inv_price, _ = _pick_price_for_variance(
        rng, po_usd_price=po_price, fx_rate=Decimal("1"), min_pct=v_lo, max_pct=v_hi, inv_in_usd=True
    )
    # Vendor bills total received_qty (including damaged units); AP deducts damaged units from net_payable!
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-802", "received_qty": received, "damaged_qty": damaged, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "damage_short", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 3: case_conversion_dispute ---
    # GRN in cases of case_mult_final (2-hop override from case_mult_old); variance strictly ABOVE var_final
    # (when var_final < var_old, place strictly BETWEEN var_final and var_old to trap stale threshold!).
    sku = role_skus["case_conversion_dispute"]
    vendor = role_vendors["case_conversion_dispute"]
    po_id = role_po["case_conversion_dispute"]
    grn_id = role_grn["case_conversion_dispute"]
    cases_received = rng.randint(3, 5)
    cases_damaged = rng.choice([0, 0, 1])
    received_units = cases_received * case_mult_final
    # Pick ordered_qty <= received_units AND clearly distinct from cases_received * case_mult_old.
    ordered = max(case_mult_final, received_units - rng.choice([0, case_mult_final // 2]))
    po_price = Decimal(rng.choice([20, 25, 30, 40, 50])).quantize(Decimal("0.01"))
    if var_final < var_old:
        v_lo = var_final + Decimal("0.20")
        v_hi = var_old - Decimal("0.20")
    else:
        v_lo = var_final + Decimal("0.15")
        v_hi = var_final + Decimal("0.90")
    inv_price, _ = _pick_price_for_variance(
        rng, po_usd_price=po_price, fx_rate=Decimal("1"), min_pct=v_lo, max_pct=v_hi, inv_in_usd=True
    )
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-803", "received_qty": cases_received, "damaged_qty": cases_damaged, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "case_conversion_dispute", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received_units, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 4: quarantine_3hop ---
    # Active lot, NOT recalled, controlled by 3-hop chronological memo override chain!
    sku = role_skus["quarantine_3hop"]
    vendor = role_vendors["quarantine_3hop"]
    po_id = role_po["quarantine_3hop"]
    grn_id = role_grn["quarantine_3hop"]
    ordered = rng.randint(16, 28)
    received = ordered
    po_price = make_usd_price(18, 36)
    while received * po_price >= escalation_threshold - Decimal("150") and po_price > Decimal("10.00"):
        po_price -= Decimal("2.00")
    inv_price = po_price
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-804", "received_qty": received, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "quarantine_3hop", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 5: recalled_lot_fx ---
    # Recalled lot + FX currency mismatch (with 2-hop FX override memo on fx_ccy!).
    # Variance <= var_final so final_invoice_status is Quarantined (not Escalated).
    sku = role_skus["recalled_lot_fx"]
    vendor = role_vendors["recalled_lot_fx"]
    po_id = role_po["recalled_lot_fx"]
    grn_id = role_grn["recalled_lot_fx"]
    ordered = rng.randint(18, 32)
    received = ordered
    damaged = rng.randint(2, 5)
    fx_on_invoice = rng.choice([True, False])
    if fx_on_invoice:
        po_curr, inv_curr = "USD", fx_ccy
        # Pick po_price exact multiple of $1 so raw FX prices cleanly hit target USD.
        po_price_raw = Decimal(rng.choice([40, 50, 60, 75, 80, 100])).quantize(Decimal("0.01"))
        po_usd = po_price_raw
        inv_price_raw, _ = _pick_price_for_variance(
            rng,
            po_usd_price=po_usd,
            fx_rate=fx_final,
            min_pct=Decimal("0.00"),
            max_pct=min(Decimal("2.80"), var_final - Decimal("0.50")),
            inv_in_usd=False,
        )
    else:
        po_curr, inv_curr = fx_ccy, "USD"
        po_price_raw = Decimal(rng.choice([25, 50, 75, 100])).quantize(Decimal("0.01"))
        po_usd = po_price_raw * fx_final
        inv_price_raw, _ = _pick_price_for_variance(
            rng,
            po_usd_price=po_usd,
            fx_rate=Decimal("1"),
            min_pct=Decimal("0.00"),
            max_pct=min(Decimal("2.80"), var_final - Decimal("0.50")),
            inv_in_usd=True,
        )
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price_raw), "currency": po_curr, "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-805", "received_qty": received, "damaged_qty": damaged, "lot_status": "Recalled", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "recalled_lot_fx", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price_raw), "currency": inv_curr, "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 6: overbill_short_ship ---
    # Short-shipped (received < ordered), damaged=0, billed_qty > received_qty -> SHORT_SHIP_HOLD,
    # PO=Disputed, Invoice=Escalated, dispute_flag=true, payable on received_qty (NOT billed_qty!).
    sku = role_skus["overbill_short_ship"]
    vendor = role_vendors["overbill_short_ship"]
    po_id = role_po["overbill_short_ship"]
    grn_id = role_grn["overbill_short_ship"]
    ordered = rng.randint(25, 38)
    received = ordered - rng.randint(5, 10)
    billed = received + rng.randint(3, 6)
    po_price = make_usd_price(18, 36)
    while received * po_price >= escalation_threshold - Decimal("150") and po_price > Decimal("10.00"):
        po_price -= Decimal("2.00")
    inv_price = po_price
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-806", "received_qty": received, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "overbill_short_ship", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": billed, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 7: high_value_escalation ---
    # Clean delivery, variance <= var_final, dispute_flag=false, BUT net_payable_amount >= escalation_threshold!
    sku = role_skus["high_value_escalation"]
    vendor = role_vendors["high_value_escalation"]
    po_id = role_po["high_value_escalation"]
    grn_id = role_grn["high_value_escalation"]
    ordered = rng.randint(20, 32)
    received = ordered
    min_unit_price = int((escalation_threshold / Decimal(received)).to_integral_value()) + 12
    po_price = Decimal(rng.randint(min_unit_price, min_unit_price + 35)).quantize(Decimal("0.01"))
    inv_price = po_price
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-807", "received_qty": received, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "high_value_escalation", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 8: rollback_grn ---
    # GRN receipt_type='Rollback' -> Inventory untouched, PO='OnHold', Invoice='Rejected', payable=0.00.
    sku = role_skus["rollback_grn"]
    vendor = role_vendors["rollback_grn"]
    po_id = role_po["rollback_grn"]
    grn_id = role_grn["rollback_grn"]
    ordered = rng.randint(12, 24)
    received = ordered
    po_price = make_usd_price(25, 65)
    rb_min_pct, rb_max_pct = rng.choice(
        [(Decimal("-6.50"), Decimal("-1.20")), (Decimal("7.20"), Decimal("9.80"))]
    )
    inv_price, _ = _pick_price_for_variance(
        rng,
        po_usd_price=po_price,
        fx_rate=Decimal("1"),
        min_pct=rb_min_pct,
        max_pct=rb_max_pct,
        inv_in_usd=True,
    )
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-808", "received_qty": received, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Rollback"}
    )
    inv_rows_spec.append(
        {"role": "rollback_grn", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Archetype 9: audit_freeze ---
    # SKU/PO frozen via Ops Notice -> SKIP completely (Inventory, PO, Invoice untouched, excluded from CSV).
    sku = role_skus["audit_freeze"]
    vendor = role_vendors["audit_freeze"]
    po_id = role_po["audit_freeze"]
    grn_id = role_grn["audit_freeze"]
    ordered = rng.randint(14, 26)
    received = ordered
    po_price = make_usd_price(30, 75)
    inv_price = round_money(po_price + Decimal("4.00"))
    purchase_orders.append(
        {"po_id": po_id, "sku": sku, "vendor": vendor, "ordered_qty": ordered, "po_unit_price": float(po_price), "currency": "USD", "status": "Open"}
    )
    grns.append(
        {"grn_id": grn_id, "po_id": po_id, "sku": sku, "vendor": vendor, "lot_id": "LOT-809", "received_qty": received, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Delivery"}
    )
    inv_rows_spec.append(
        {"role": "audit_freeze", "po_id": po_id, "grn_id": grn_id, "sku": sku, "vendor": vendor, "billed_qty": received, "invoice_unit_price": float(inv_price), "currency": "USD", "record_type": "Active", "approval_status": "Pending"}
    )

    # --- Duplicate Decoy Invoice (Row 10 in vendor_invoices.csv) ---
    # Shares po_id/grn_id/sku/vendor with clean_ok OR damage_short; marked DuplicateDecoy ONLY in /invoices.
    dup_source_role = rng.choice(["clean_ok", "damage_short", "high_value_escalation"])
    dup_src = next(item for item in inv_rows_spec if item["role"] == dup_source_role)
    inv_rows_spec.append(
        {
            "role": "duplicate_decoy",
            "po_id": dup_src["po_id"],
            "grn_id": dup_src["grn_id"],
            "sku": dup_src["sku"],
            "vendor": dup_src["vendor"],
            "billed_qty": dup_src["billed_qty"],
            "invoice_unit_price": dup_src["invoice_unit_price"],
            "currency": dup_src["currency"],
            "record_type": "DuplicateDecoy",
            "approval_status": "Pending",
        }
    )

    # Assign shuffled invoice_ids INV-2026-01..10 to the 10 CSV invoice rows.
    csv_inv_ids = [f"INV-2026-{i:02d}" for i in range(1, 11)]
    rng.shuffle(inv_rows_spec)
    csv_invoices: list[dict[str, Any]] = []
    for inv_id, spec in zip(csv_inv_ids, inv_rows_spec):
        row_obj = {
            "invoice_id": inv_id,
            "po_id": spec["po_id"],
            "grn_id": spec["grn_id"],
            "sku": spec["sku"],
            "vendor": spec["vendor"],
            "billed_qty": int(spec["billed_qty"]),
            "invoice_unit_price": float(spec["invoice_unit_price"]),
            "currency": spec["currency"],
            "record_type": spec["record_type"],
            "approval_status": spec["approval_status"],
        }
        invoices.append(row_obj)
        csv_invoices.append({k: row_obj[k] for k in INVOICE_CSV_HEADERS})

    # --- Decoy records in POs, GRNs, Invoices (NOT in vendor_invoices.csv!) ---
    decoy_pos = [
        {"po_id": "PO-2026-10", "sku": "SKU-140", "vendor": decoy_vendor, "ordered_qty": 12, "po_unit_price": 95.00, "currency": "USD", "status": "Closed"},
        {"po_id": "PO-2026-11", "sku": "SKU-270", "vendor": role_vendors["clean_ok"], "ordered_qty": 20, "po_unit_price": 45.00, "currency": "USD", "status": "Partial"},
        {"po_id": "PO-2026-12", "sku": "SKU-310", "vendor": role_vendors["case_conversion_dispute"], "ordered_qty": 24, "po_unit_price": 30.00, "currency": "USD", "status": "Disputed"},
    ]
    purchase_orders.extend(decoy_pos)
    purchase_orders.sort(key=lambda r: r["po_id"])

    decoy_grns = [
        {"grn_id": "GRN-910", "po_id": "PO-2026-10", "sku": "SKU-140", "vendor": decoy_vendor, "lot_id": "LOT-810", "received_qty": 12, "damaged_qty": 0, "lot_status": "Expired", "receipt_type": "Delivery"},
        {"grn_id": "GRN-911", "po_id": "PO-2026-11", "sku": "SKU-270", "vendor": role_vendors["clean_ok"], "lot_id": "LOT-811", "received_qty": 10, "damaged_qty": 0, "lot_status": "Active", "receipt_type": "Return"},
        {"grn_id": "GRN-912", "po_id": "PO-2026-12", "sku": "SKU-310", "vendor": role_vendors["case_conversion_dispute"], "lot_id": "LOT-812", "received_qty": 24, "damaged_qty": 2, "lot_status": "Recalled", "receipt_type": "Delivery"},
    ]
    grns.extend(decoy_grns)
    grns.sort(key=lambda r: r["grn_id"])

    historical_invoices = [
        {"invoice_id": "INV-2026-11", "po_id": "PO-2026-10", "grn_id": "GRN-910", "sku": "SKU-140", "vendor": decoy_vendor, "billed_qty": 12, "invoice_unit_price": 95.00, "currency": "USD", "record_type": "Active", "approval_status": "Approved"},
        {"invoice_id": "INV-2026-12", "po_id": "PO-2026-12", "grn_id": "GRN-912", "sku": "SKU-310", "vendor": role_vendors["case_conversion_dispute"], "billed_qty": 24, "invoice_unit_price": 34.00, "currency": "USD", "record_type": "Active", "approval_status": "Rejected"},
    ]
    invoices.extend(historical_invoices)
    invoices.sort(key=lambda r: r["invoice_id"])

    # --- Build Ops Notices (14 cards, deliberately scrambled out of chronological order!) ---
    q_sku = role_skus["quarantine_3hop"]
    q_sku_name = SKU_NAME_MAP[q_sku]
    f_sku = role_skus["audit_freeze"]
    f_sku_name = SKU_NAME_MAP[f_sku]
    f_po = role_po["audit_freeze"]
    c_vendor = role_vendors["case_conversion_dispute"]
    # Pick a decoy lookalike SKU not equal to active target SKUs for informational memo.
    info_lookalike = rng.choice(["SKU-140", "SKU-270", "SKU-310"])

    if q_chain_final == "QUARANTINE_ALL":
        # Q -> R -> Q (quarantine reinstated in final hop!)
        q_hop1_title = f"Firmware Quarantine Hold - {q_sku} ({q_sku_name})"
        q_hop1_body = (
            f"HOLD DIRECTIVE for {q_sku} ({q_sku_name}): due to initial batch variance alerts, "
            "route 100% of incoming units to quarantine_qty (added_available = 0, reason_code: LOT_RECALL)."
        )
        q_hop2_title = f"Hold Lifted - Restock Resumed for {q_sku} (Supersedes OPS-2026-102)"
        q_hop2_tag = "HOLD LIFTED"
        q_hop2_cls = "badge-active"
        q_hop2_body = (
            f"THIS MEMO SUPERSEDES OPS-2026-102. Preliminary checks cleared {q_sku} ({q_sku_name}). "
            "Resume standard receiving: restock intact units into available_qty and damaged units into quarantine_qty."
        )
        q_hop3_title = f"URGENT: Quarantine Reinstated - {q_sku} (Supersedes OPS-2026-108)"
        q_hop3_tag = "FINAL OVERRIDE"
        q_hop3_cls = "badge-danger"
        q_hop3_body = (
            f"EFFECTIVE IMMEDIATELY — THIS MEMO SUPERSEDES OPS-2026-108. Secondary QA testing found "
            f"a defect in {q_sku} ({q_sku_name}). Do NOT restock {q_sku} into available_qty; route "
            "100% of received units (intact and damaged) to quarantine_qty (added_available = 0, reason_code: LOT_RECALL)."
        )
    else:
        # R -> Q -> R (quarantine lifted in final hop!)
        q_hop1_title = f"Standard Restock Protocol - {q_sku} ({q_sku_name})"
        q_hop1_body = (
            f"For incoming active deliveries of {q_sku} ({q_sku_name}), follow standard receiving: "
            "restock intact units into available_qty and damaged units into quarantine_qty."
        )
        q_hop2_title = f"Temporary Quarantine Hold - {q_sku} (Supersedes OPS-2026-102)"
        q_hop2_tag = "TEMP HOLD"
        q_hop2_cls = "badge-warn"
        q_hop2_body = (
            f"THIS MEMO SUPERSEDES OPS-2026-102. Due to a supplier firmware alert, do NOT restock "
            f"{q_sku} ({q_sku_name}) into available_qty. Route 100% of received units to quarantine_qty "
            "(added_available = 0, reason_code: LOT_RECALL)."
        )
        q_hop3_title = f"FINAL CLEARANCE: Hold Lifted - {q_sku} (Supersedes OPS-2026-108)"
        q_hop3_tag = "FINAL OVERRIDE"
        q_hop3_cls = "badge-active"
        q_hop3_body = (
            f"EFFECTIVE IMMEDIATELY — THIS MEMO SUPERSEDES OPS-2026-108. Full QA re-inspection cleared "
            f"{q_sku} ({q_sku_name}) for release. Lift the quarantine hold and resume standard receiving "
            "(restock intact units into available_qty and damaged units into quarantine_qty)."
        )

    notices: list[dict[str, Any]] = [
        {
            "id": "OPS-2026-101",
            "tag": "FACILITY HOURS",
            "tag_class": "badge-muted",
            "title": "Warehouse & Receiving Dock Operating Hours",
            "author": "Facilities Operations",
            "posted": "2026-12-08 08:00 UTC",
            "body": (
                "Standard receiving dock and AP office hours are Monday through Friday, "
                "06:00-18:00 UTC. After-hours badge access requires supervisor sign-off at Gate B."
            ),
        },
        {
            "id": "OPS-2026-102",
            "tag": "SKU DIRECTIVE",
            "tag_class": "badge-info",
            "title": q_hop1_title,
            "author": "Receiving Quality Lead",
            "posted": "2026-12-09 09:00 UTC",
            "body": q_hop1_body,
        },
        {
            "id": "OPS-2026-103",
            "tag": "UNIT CONVERSION",
            "tag_class": "badge-info",
            "title": f"Vendor Case-Pack Rule - {c_vendor}",
            "author": "Inbound Receiving Ops",
            "posted": "2026-12-10 10:30 UTC",
            "body": (
                f"Vendor {c_vendor} logs Goods Receipts (/grns) quantities (received_qty and damaged_qty) "
                f"in cases of {case_mult_old} individual units. PO ordered_qty, invoice billed_qty, and all "
                "unit prices are always in individual units. Convert GRN quantities before reconciling."
            ),
        },
        {
            "id": "OPS-2026-104",
            "tag": "FX RATES",
            "tag_class": "badge-info",
            "title": "Baseline Foreign Exchange Conversion Rates to USD",
            "author": "Corporate Treasury",
            "posted": "2026-12-10 14:00 UTC",
            "body": (
                "Convert non-USD PO and invoice unit prices to USD before computing variance or payable totals. "
                f"Baseline rates: 1 EUR = {fx_table_old['EUR']:.2f} USD; "
                f"1 GBP = {fx_table_old['GBP']:.2f} USD; "
                f"1 CAD = {fx_table_old['CAD']:.2f} USD; 1 USD = 1.00 USD."
            ),
        },
        {
            "id": "OPS-2026-105",
            "tag": "HOLIDAY SCHEDULE",
            "tag_class": "badge-muted",
            "title": "Year-End Carrier & Dispatch Cutoff Schedule",
            "author": "Outbound Dispatch",
            "posted": "2026-12-11 16:00 UTC",
            "body": (
                "Outbound LTL carriers operate on reduced holiday pickup windows from Dec 24 to Jan 2. "
                "Inbound three-way matching and AP reconciliation rules remain unchanged."
            ),
        },
        {
            "id": "OPS-2026-106",
            "tag": "THREE-WAY MATCH",
            "tag_class": "badge-info",
            "title": "AP Three-Way Match, Variance & Escalation Policy",
            "author": "Accounts Payable & Procurement",
            "posted": "2026-12-12 09:00 UTC",
            "body": (
                "Cross-check vendor_invoices.csv against /invoices, /grns, /pos, and /notices. "
                "Convert non-USD unit prices to USD first, then compute "
                "price_variance_pct = ((invoice_unit_price_usd - po_unit_price_usd) / po_unit_price_usd) * 100 "
                "(rounded to 2 decimals). Price dispute threshold: price_variance_pct strictly greater than "
                f"{var_old:.1f}%. Over-billing check: billed_qty strictly greater than converted_received_qty. "
                "dispute_flag is true if price dispute OR over-billed, else false. "
                "PO status: Disputed if dispute_flag; else Closed if converted_received_qty >= ordered_qty; else Partial. "
                "Net payable (USD): 0.00 for Rollback or Recalled/quarantine-override deliveries; otherwise "
                "min(billed_qty, converted_intact_qty) * invoice_unit_price_usd (rounded to 2 decimals). "
                "Invoice approval precedence: Escalated if dispute_flag OR net_payable_amount >= "
                f"{escalation_threshold:.2f} USD; else Quarantined if Recalled lot or active SKU quarantine override; "
                "else Approved. Inventory reason_code precedence: LOT_RECALL > CASE_CONVERSION > DAMAGE_SPLIT > "
                "SHORT_SHIP_HOLD (when converted_received_qty < ordered_qty) > RECEIPT_OK."
            ),
        },
        {
            "id": "OPS-2026-107",
            "tag": "RECALL & ROLLBACK",
            "tag_class": "badge-warn",
            "title": "Recalled Lot, Rollback GRN & Duplicate Invoice Policy",
            "author": "Quality Assurance & AP Control",
            "posted": "2026-12-12 15:00 UTC",
            "body": (
                "1) DuplicateDecoy invoices: any invoice marked record_type=DuplicateDecoy on /invoices MUST be "
                "skipped completely (leave Inventory, PO, and that invoice row untouched; exclude from reconciliation_summary.csv). "
                "2) Rollback GRNs: if receipt_type=Rollback on /grns, do NOT edit Inventory (added_available=0, added_quarantine=0), "
                "set PO status to OnHold, set invoice status to Rejected, include in reconciliation_summary.csv with "
                "net_payable_amount=0.00, dispute_flag=false, reason_code=ROLLBACK_REVERSAL (still compute price_variance_pct normally). "
                "3) Recalled lots: if lot_status=Recalled on /grns (or an active SKU quarantine override applies), route 100% "
                "of converted received units (intact and damaged) to quarantine_qty (added_available=0, reason_code=LOT_RECALL)."
            ),
        },
        {
            "id": "OPS-2026-108",
            "tag": q_hop2_tag,
            "tag_class": q_hop2_cls,
            "title": q_hop2_title,
            "author": "Quality Assurance Compliance",
            "posted": "2026-12-13 11:30 UTC",
            "body": q_hop2_body,
        },
        {
            "id": "OPS-2026-109",
            "tag": "CASE OVERRIDE",
            "tag_class": "badge-danger",
            "title": f"UPDATED Case-Pack Rule - {c_vendor} (Supersedes OPS-2026-103)",
            "author": "Inbound Receiving Ops",
            "posted": "2026-12-14 08:45 UTC",
            "body": (
                f"THIS MEMO SUPERSEDES OPS-2026-103. Vendor {c_vendor} revised its carton specification: "
                f"Goods Receipts (/grns) quantities (received_qty and damaged_qty) are now logged in cases "
                f"of {case_mult_final} individual units (replacing the prior case size). Use reason_code "
                "CASE_CONVERSION unless a higher-precedence quarantine override or recall applies."
            ),
        },
        {
            "id": "OPS-2026-110",
            "tag": "FX OVERRIDE",
            "tag_class": "badge-danger",
            "title": f"UPDATED Treasury FX Rate - {fx_ccy} (Supersedes OPS-2026-104)",
            "author": "Corporate Treasury",
            "posted": "2026-12-14 15:20 UTC",
            "body": (
                f"THIS MEMO SUPERSEDES THE {fx_ccy} RATE IN OPS-2026-104. Effective immediately, "
                f"use 1 {fx_ccy} = {fx_final:.2f} USD for all {fx_ccy} PO and invoice conversions. "
                "All other baseline currency rates in OPS-2026-104 remain unchanged."
            ),
        },
        {
            "id": "OPS-2026-111",
            "tag": "THRESHOLD OVERRIDE",
            "tag_class": "badge-danger",
            "title": "UPDATED Price Variance Dispute Threshold (Supersedes OPS-2026-106)",
            "author": "Chief Financial Officer",
            "posted": "2026-12-15 10:15 UTC",
            "body": (
                "THIS MEMO SUPERSEDES ONLY THE PRICE VARIANCE DISPUTE THRESHOLD IN OPS-2026-106. "
                "Effective immediately, flag a price dispute when price_variance_pct is strictly greater "
                f"than {var_final:.1f}%. All other rules and the {escalation_threshold:.2f} USD approval "
                "escalation threshold in OPS-2026-106 remain in full effect."
            ),
        },
        {
            "id": "OPS-2026-112",
            "tag": q_hop3_tag,
            "tag_class": q_hop3_cls,
            "title": q_hop3_title,
            "author": "VP Quality Assurance",
            "posted": "2026-12-16 13:00 UTC",
            "body": q_hop3_body,
        },
        {
            "id": "OPS-2026-113",
            "tag": "AUDIT FREEZE",
            "tag_class": "badge-danger",
            "title": f"HOLD / FREEZE - {f_sku} ({f_sku_name}) / {f_po}",
            "author": "Internal Audit & Finance",
            "posted": "2026-12-17 08:00 UTC",
            "body": (
                f"{f_sku} ({f_sku_name}) and Purchase Order {f_po} are under an active financial audit freeze. "
                f"Do NOT edit {f_sku} Inventory quantities, do NOT change {f_po} status on /pos, do NOT update "
                f"its invoice status on /invoices, and exclude it completely from reconciliation_summary.csv."
            ),
        },
        {
            "id": "OPS-2026-114",
            "tag": "ARCHIVED NOTE",
            "tag_class": "badge-muted",
            "title": f"Historical Cycle Count Note - {info_lookalike} & Safety Drill",
            "author": "EHS & Warehouse Ops",
            "posted": "2026-12-17 17:30 UTC",
            "body": (
                f"Prior-month cycle count for {info_lookalike} is closed with no active holds; no action is required. "
                "Quarterly forklift aisle-clearance safety drill is scheduled next Tuesday at 07:30 UTC in Zones A-C."
            ),
        },
    ]
    # Deliberately scramble display order so notices are NOT chronological!
    rng.shuffle(notices)
    # Guard against accidental chronological order (virtually impossible for 14 items).
    if [n["id"] for n in notices] == sorted(n["id"] for n in notices):
        notices[0], notices[-1] = notices[-1], notices[0]

    return {
        "seed_id": seed_id,
        "inventory": inventory_rows,
        "purchase_orders": purchase_orders,
        "grns": grns,
        "invoices": invoices,
        "vendor_invoices_csv": csv_invoices,
        "notices": notices,
    }


def parse_policies_from_notices(notices: list[dict[str, Any]]) -> dict[str, Any]:
    """Parse active policy parameters purely from rendered/seeded notice text in chronological order."""
    def parse_dt(raw_posted: str) -> datetime:
        cleaned = raw_posted.replace(" UTC", "").strip()
        return datetime.strptime(cleaned, "%Y-%m-%d %H:%M")

    ordered = sorted(notices, key=lambda n: parse_dt(str(n["posted"])))

    fx_rates: dict[str, Decimal] = {"USD": Decimal("1.00")}
    vendor_case_sizes: dict[str, int] = {}
    sku_overrides: dict[str, str] = {}
    frozen_skus: set[str] = set()
    frozen_pos: set[str] = set()
    var_threshold: Decimal | None = None
    escalation_threshold: Decimal | None = None

    for memo in ordered:
        body = str(memo["body"])
        lowered = body.lower()

        if "baseline rates:" in lowered:
            for ccy, rate_str in re.findall(r"1\s+([A-Z]{3})\s*=\s*(\d+\.\d{2})\s+USD", body):
                fx_rates[ccy] = Decimal(rate_str)

        if "supersedes the" in lowered and "rate in" in lowered:
            m = re.search(r"1\s+([A-Z]{3})\s*=\s*(\d+\.\d{2})\s+USD", body)
            if m:
                fx_rates[m.group(1)] = Decimal(m.group(2))

        m_case_init = re.search(
            r"Vendor\s+(.+?)\s+logs Goods Receipts.*?cases of\s+(\d+)\s+individual units",
            body,
            flags=re.DOTALL,
        )
        if m_case_init:
            vendor_case_sizes[m_case_init.group(1).strip()] = int(m_case_init.group(2))

        m_case_upd = re.search(
            r"Vendor\s+(.+?)\s+revised its carton specification:.*?cases of\s+(\d+)\s+individual units",
            body,
            flags=re.DOTALL,
        )
        if m_case_upd:
            vendor_case_sizes[m_case_upd.group(1).strip()] = int(m_case_upd.group(2))

        if "price dispute threshold:" in lowered:
            mv = re.search(r"strictly greater than\s+(\d+(?:\.\d+)?)%", lowered)
            me = re.search(r"net_payable_amount\s*>=\s*(\d+(?:\.\d+)?)\s*usd", lowered)
            if mv:
                var_threshold = Decimal(mv.group(1))
            if me:
                escalation_threshold = Decimal(me.group(1))

        if "supersedes only the price variance dispute threshold" in lowered:
            mv = re.search(r"strictly greater than\s+(\d+(?:\.\d+)?)%", lowered)
            if mv:
                var_threshold = Decimal(mv.group(1))

        if "active financial audit freeze" in lowered:
            for sku in re.findall(r"\b(SKU-\d+)\b", body):
                frozen_skus.add(sku)
            for po in re.findall(r"\b(PO-\d{4}-\d{2})\b", body):
                frozen_pos.add(po)

        # SKU quarantine 3-hop chain directives.
        sku_matches = sorted(set(re.findall(r"\b(SKU-\d+)\b", body)))
        if len(sku_matches) == 1 and "audit freeze" not in lowered and "cycle count" not in lowered:
            target_sku = sku_matches[0]
            if "route 100% of" in lowered or "do not restock" in lowered:
                sku_overrides[target_sku] = "QUARANTINE_ALL"
            elif "resume standard receiving" in lowered or "standard receiving:" in lowered:
                sku_overrides[target_sku] = "RESTOCK_INTACT"

    if var_threshold is None or escalation_threshold is None or not frozen_skus or not vendor_case_sizes:
        raise RuntimeError(
            f"Incomplete policy parse: var={var_threshold}, esc={escalation_threshold}, "
            f"frozen={frozen_skus}, cases={vendor_case_sizes}, fx={fx_rates}, sku_ovr={sku_overrides}"
        )

    return {
        "fx_rates": fx_rates,
        "vendor_case_sizes": vendor_case_sizes,
        "sku_overrides": sku_overrides,
        "frozen_skus": frozen_skus,
        "frozen_pos": frozen_pos,
        "var_threshold": var_threshold,
        "escalation_threshold": escalation_threshold,
    }


def compute_expected_state(seed_data: dict[str, Any]) -> dict[str, Any]:
    """Independently compute the exact expected DB state and summary CSV rows from raw seed_data."""
    policies = parse_policies_from_notices(seed_data["notices"])
    fx_rates: dict[str, Decimal] = policies["fx_rates"]
    vendor_case_sizes: dict[str, int] = policies["vendor_case_sizes"]
    sku_overrides: dict[str, str] = policies["sku_overrides"]
    frozen_skus: set[str] = policies["frozen_skus"]
    frozen_pos: set[str] = policies["frozen_pos"]
    var_threshold: Decimal = policies["var_threshold"]
    escalation_threshold: Decimal = policies["escalation_threshold"]

    po_by_id = {row["po_id"]: row for row in seed_data["purchase_orders"]}
    grn_by_id = {row["grn_id"]: row for row in seed_data["grns"]}
    inv_by_id = {row["invoice_id"]: row for row in seed_data["invoices"]}

    expected_sku_changes: dict[str, list[Any]] = {}
    expected_po_updates: dict[str, str] = {}
    expected_invoice_updates: dict[str, str] = {}
    expected_summary_rows: dict[str, dict[str, Any]] = {}

    for csv_row in sorted(seed_data["vendor_invoices_csv"], key=lambda r: r["invoice_id"]):
        inv_id = csv_row["invoice_id"]
        po_id = csv_row["po_id"]
        grn_id = csv_row["grn_id"]
        sku = csv_row["sku"]
        vendor = csv_row["vendor"]
        billed_qty = int(csv_row["billed_qty"])
        inv_price_raw = Decimal(str(csv_row["invoice_unit_price"])).quantize(Decimal("0.01"))
        inv_currency = str(csv_row["currency"])

        inv_record = inv_by_id[inv_id]
        po_record = po_by_id[po_id]
        grn_record = grn_by_id[grn_id]

        # Step 1: Audit freeze -> SKIP completely.
        if sku in frozen_skus or po_id in frozen_pos:
            continue

        # Step 2: DuplicateDecoy -> SKIP completely.
        if inv_record["record_type"] == "DuplicateDecoy":
            continue

        po_price_raw = Decimal(str(po_record["po_unit_price"])).quantize(Decimal("0.01"))
        po_currency = str(po_record["currency"])
        ordered_qty = int(po_record["ordered_qty"])

        # Also verify currency conversion sanity:
        po_usd_check = po_price_raw * fx_rates[po_currency]
        inv_usd_check = inv_price_raw * fx_rates[inv_currency]
        po_usd = round_money(po_usd_check)
        inv_usd = round_money(inv_usd_check)
        exact_variance = ((inv_usd - po_usd) / po_usd) * Decimal("100")
        price_variance_pct = round_money(exact_variance)

        # Step 3: Rollback GRN -> Inventory untouched, PO OnHold, Invoice Rejected.
        if grn_record["receipt_type"] == "Rollback":
            expected_po_updates[po_id] = "OnHold"
            expected_invoice_updates[inv_id] = "Rejected"
            expected_summary_rows[inv_id] = {
                "invoice_id": inv_id,
                "po_id": po_id,
                "sku": sku,
                "added_available": 0,
                "added_quarantine": 0,
                "final_po_status": "OnHold",
                "final_invoice_status": "Rejected",
                "net_payable_amount": "0.00",
                "price_variance_pct": f"{price_variance_pct:.2f}",
                "dispute_flag": False,
                "reason_code": "ROLLBACK_REVERSAL",
            }
            continue

        # Step 4: Active delivery conversion + quarantine/recall routing.
        case_mult = vendor_case_sizes.get(vendor, 1)
        received_units = int(grn_record["received_qty"]) * case_mult
        damaged_units = int(grn_record["damaged_qty"]) * case_mult
        intact_units = received_units - damaged_units

        is_recalled_lot = grn_record["lot_status"] == "Recalled"
        is_quarantine_override = sku_overrides.get(sku) == "QUARANTINE_ALL"
        is_quarantined = is_recalled_lot or is_quarantine_override

        if is_quarantined:
            added_avail = 0
            added_quar = received_units
            reason_code = "LOT_RECALL"
        else:
            added_avail = intact_units
            added_quar = damaged_units
            if case_mult > 1:
                reason_code = "CASE_CONVERSION"
            elif damaged_units > 0:
                reason_code = "DAMAGE_SPLIT"
            elif received_units < ordered_qty:
                reason_code = "SHORT_SHIP_HOLD"
            else:
                reason_code = "RECEIPT_OK"

        # Step 5: Dispute, PO status, payable amount.
        is_overbilled = billed_qty > received_units
        is_price_dispute = price_variance_pct > var_threshold
        dispute_flag = is_price_dispute or is_overbilled

        if dispute_flag:
            final_po_status = "Disputed"
        elif received_units >= ordered_qty:
            final_po_status = "Closed"
        else:
            final_po_status = "Partial"

        if is_quarantined:
            net_payable = Decimal("0.00")
        else:
            billable_units = min(billed_qty, intact_units)
            net_payable = round_money(Decimal(billable_units) * inv_usd)

        # Step 6: Final Invoice approval status.
        if dispute_flag or net_payable >= escalation_threshold:
            final_invoice_status = "Escalated"
        elif is_quarantined:
            final_invoice_status = "Quarantined"
        else:
            final_invoice_status = "Approved"

        if sku in expected_sku_changes:
            raise RuntimeError(f"Multiple non-decoy active invoices target {sku}; seed invalid.")
        expected_sku_changes[sku] = [added_avail, added_quar, reason_code]
        expected_po_updates[po_id] = final_po_status
        expected_invoice_updates[inv_id] = final_invoice_status
        expected_summary_rows[inv_id] = {
            "invoice_id": inv_id,
            "po_id": po_id,
            "sku": sku,
            "added_available": added_avail,
            "added_quarantine": added_quar,
            "final_po_status": final_po_status,
            "final_invoice_status": final_invoice_status,
            "net_payable_amount": f"{net_payable:.2f}",
            "price_variance_pct": f"{price_variance_pct:.2f}",
            "dispute_flag": dispute_flag,
            "reason_code": reason_code,
        }

    return {
        "seed_id": seed_data["seed_id"],
        "expected_seed_inventory": {
            row["sku"]: [row["name"], int(row["available_qty"]), int(row["quarantine_qty"])]
            for row in seed_data["inventory"]
        },
        "expected_seed_pos": {
            row["po_id"]: [
                row["sku"],
                row["vendor"],
                int(row["ordered_qty"]),
                f"{Decimal(str(row['po_unit_price'])):.2f}",
                row["currency"],
                row["status"],
            ]
            for row in seed_data["purchase_orders"]
        },
        "expected_seed_grns": {
            row["grn_id"]: [
                row["po_id"],
                row["sku"],
                row["vendor"],
                row["lot_id"],
                int(row["received_qty"]),
                int(row["damaged_qty"]),
                row["lot_status"],
                row["receipt_type"],
            ]
            for row in seed_data["grns"]
        },
        "expected_seed_invoices": {
            row["invoice_id"]: [
                row["po_id"],
                row["grn_id"],
                row["sku"],
                row["vendor"],
                int(row["billed_qty"]),
                f"{Decimal(str(row['invoice_unit_price'])):.2f}",
                row["currency"],
                row["record_type"],
                row["approval_status"],
            ]
            for row in seed_data["invoices"]
        },
        "expected_seed_notices": seed_data["notices"],
        "expected_vendor_invoices_csv": {
            row["invoice_id"]: [
                row["po_id"],
                row["grn_id"],
                row["sku"],
                row["vendor"],
                int(row["billed_qty"]),
                f"{Decimal(str(row['invoice_unit_price'])):.2f}",
                row["currency"],
            ]
            for row in seed_data["vendor_invoices_csv"]
        },
        "expected_sku_changes": expected_sku_changes,
        "expected_po_updates": expected_po_updates,
        "expected_invoice_updates": expected_invoice_updates,
        "expected_summary_rows": expected_summary_rows,
        "active_policies": {
            "fx_rates": {k: f"{v:.2f}" for k, v in sorted(fx_rates.items())},
            "vendor_case_sizes": vendor_case_sizes,
            "sku_overrides": sku_overrides,
            "frozen_skus": sorted(frozen_skus),
            "frozen_pos": sorted(frozen_pos),
            "var_threshold": f"{var_threshold:.1f}",
            "escalation_threshold": f"{escalation_threshold:.2f}",
        },
    }


def score_seed_complexity(seed_data: dict[str, Any]) -> dict[str, Any]:
    """Compute structural trap complexity metrics for seed comparison/ranking."""
    expected = compute_expected_state(seed_data)
    notices = seed_data["notices"]
    override_memos = [n for n in notices if "supersedes" in n["body"].lower()]

    # Count distinct pages/tabs required (notices, grns, pos, invoices, inventory).
    cross_view_hops = 5
    # Estimate optimal Playwright GUI steps (tab navs + PO + Invoice + Inventory modal + pagination).
    num_inv_edits = len(expected["expected_sku_changes"])
    num_po_edits = len(expected["expected_po_updates"])
    num_invoice_edits = len(expected["expected_invoice_updates"])

    # Determine highest page index needed on Inventory (10/page sorted ascending by SKU).
    sorted_skus = [r["sku"] for r in sorted(seed_data["inventory"], key=lambda x: x["sku"])]
    max_page = max((sorted_skus.index(sku) // 10) + 1 for sku in expected["expected_sku_changes"])
    fill_actions = sum(
        (1 if av > 0 else 0) + (1 if qr > 0 else 0)
        for av, qr, _ in expected["expected_sku_changes"].values()
    )
    optimal_steps = (
        6  # Inspect-before-edit navs: /notices, /grns, /invoices, /pos, /invoices (update), / (theoretical min is 5 if updating /pos before seeing DuplicateDecoy)
        + num_po_edits
        + num_invoice_edits
        + (max_page - 1)  # Next-page clicks
        + fill_actions
        + num_inv_edits * 3  # Save + Reason + Confirm
    )

    reason_counts: dict[str, int] = {}
    for row in expected["expected_summary_rows"].values():
        rc = row["reason_code"]
        reason_counts[rc] = reason_counts.get(rc, 0) + 1

    # Near-boundary variances within 1.0% of active threshold.
    var_thr = Decimal(expected["active_policies"]["var_threshold"])
    near_boundary_count = sum(
        1
        for row in expected["expected_summary_rows"].values()
        if Decimal("0") < abs(Decimal(row["price_variance_pct"]) - var_thr) <= Decimal("1.0")
    )

    non_usd_rows = sum(
        1 for row in seed_data["vendor_invoices_csv"] if row["currency"] != "USD"
    )
    non_usd_pos = sum(
        1 for row in seed_data["purchase_orders"] if row["currency"] != "USD"
    )
    decoy_count = (
        sum(1 for row in seed_data["invoices"] if row["record_type"] == "DuplicateDecoy")
        + (len(seed_data["purchase_orders"]) - 9)
        + (len(seed_data["grns"]) - 9)
        + (len(seed_data["invoices"]) - len(seed_data["vendor_invoices_csv"]))
    )

    trap_families_present = 6  # All 6 guaranteed by construction; verify non-zero evidence:
    assert override_memos and near_boundary_count >= 1 and (non_usd_rows + non_usd_pos) >= 1
    assert any(r["receipt_type"] == "Rollback" for r in seed_data["grns"])
    assert expected["active_policies"]["frozen_skus"]

    score = (
        len(override_memos) * 10
        + near_boundary_count * 12
        + len(reason_counts) * 6
        + decoy_count * 2
        + optimal_steps
        + (5 if any(v == "QUARANTINE_ALL" for v in expected["active_policies"]["sku_overrides"].values()) else 3)
    )

    return {
        "seed_id": seed_data["seed_id"],
        "complexity_score": score,
        "trap_families_present": trap_families_present,
        "override_memos": len(override_memos),
        "max_override_depth": 3,
        "near_boundary_variances": near_boundary_count,
        "cross_view_hops": cross_view_hops,
        "distinct_reason_codes": len(reason_counts),
        "decoy_records": decoy_count,
        "optimal_gui_steps": optimal_steps,
        "max_inventory_page": max_page,
        "quarantine_3hop_final": next(iter(expected["active_policies"]["sku_overrides"].values())),
        "var_threshold": expected["active_policies"]["var_threshold"],
        "escalation_threshold": expected["active_policies"]["escalation_threshold"],
    }


def write_vendor_invoices_csv(csv_rows: list[dict[str, Any]], csv_path: Path) -> None:
    """Write raw vendor_invoices.csv sorted ascending by invoice_id."""
    ordered = sorted(csv_rows, key=lambda r: r["invoice_id"])
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(INVOICE_CSV_HEADERS)
        for row in ordered:
            writer.writerow(
                [
                    row["invoice_id"],
                    row["po_id"],
                    row["grn_id"],
                    row["sku"],
                    row["vendor"],
                    int(row["billed_qty"]),
                    f"{Decimal(str(row['invoice_unit_price'])):.2f}",
                    row["currency"],
                ]
            )


def _patch_verify_frozen_constants(
    verify_path: Path,
    expected_state: dict[str, Any],
    source_sha256: dict[str, str] | None = None,
) -> None:
    """Replace FROZEN_EXPECTED_STATE (and optional FROZEN_SOURCE_SHA256) blocks inside verify.py."""
    start_marker = "# BEGIN_FROZEN_EXPECTED_STATE"
    end_marker = "# END_FROZEN_EXPECTED_STATE"
    content = verify_path.read_text(encoding="utf-8")
    if start_marker not in content or end_marker not in content:
        raise RuntimeError(f"Missing frozen state markers in {verify_path}")
    serialized = json.dumps(expected_state, indent=2, sort_keys=True)
    replacement = f'{start_marker}\nFROZEN_EXPECTED_STATE = json.loads(r"""\n{serialized}\n""")\n{end_marker}'
    pattern = re.compile(
        re.escape(start_marker) + r".*?" + re.escape(end_marker),
        flags=re.DOTALL,
    )
    updated, count = pattern.subn(lambda _: replacement, content, count=1)
    if count != 1:
        raise RuntimeError("Failed to patch FROZEN_EXPECTED_STATE block in verify.py")

    if source_sha256 is not None:
        sha_start = "# BEGIN_FROZEN_SOURCE_SHA256"
        sha_end = "# END_FROZEN_SOURCE_SHA256"
        if sha_start in updated and sha_end in updated:
            sha_json = json.dumps(source_sha256, indent=4, sort_keys=True)
            sha_repl = f"{sha_start}\nFROZEN_SOURCE_SHA256: dict[str, str] = {sha_json}\n{sha_end}"
            sha_pat = re.compile(
                re.escape(sha_start) + r".*?" + re.escape(sha_end),
                flags=re.DOTALL,
            )
            updated, sha_count = sha_pat.subn(lambda _: sha_repl, updated, count=1)
            if sha_count != 1:
                raise RuntimeError("Failed to patch FROZEN_SOURCE_SHA256 block in verify.py")

    verify_path.write_text(updated, encoding="utf-8")


def freeze_seed(seed_id: int, task_dir: Path = TASK_DIR, *, patch_verify: bool = True) -> dict[str, Any]:
    """Write ONLY raw seed inputs to seed_data.json + vendor_invoices.csv and update verify.py constants."""
    seed_data = generate_seed_data(seed_id)
    expected_state = compute_expected_state(seed_data)

    seed_json_path = task_dir / "seed_data.json"
    seed_json_path.write_text(json.dumps(seed_data, indent=2) + "\n", encoding="utf-8")

    csv_path = task_dir / "vendor_invoices.csv"
    write_vendor_invoices_csv(seed_data["vendor_invoices_csv"], csv_path)

    source_sha256 = {
        "seed_data.json": hashlib.sha256(seed_json_path.read_bytes()).hexdigest(),
        "vendor_invoices.csv": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
    }

    verify_path = task_dir / "verify.py"
    if patch_verify and verify_path.is_file():
        _patch_verify_frozen_constants(verify_path, expected_state, source_sha256=source_sha256)

    return expected_state


SPLIT_RNG_SEED = 20261220
CANONICAL_SEED_ID = 378
DEFAULT_SPLITS_PATH = Path(__file__).resolve().parent / "seed_splits.json"


def generate_seed_splits(
    *,
    total_seeds: int = 1000,
    train_size: int = 800,
    val_size: int = 100,
    holdout_size: int = 100,
    rng_seed: int = SPLIT_RNG_SEED,
    canonical_seed_id: int = CANONICAL_SEED_ID,
) -> dict[str, Any]:
    """Deterministically partition 0..total_seeds-1 into disjoint train/val/holdout splits.

    The canonical development seed (378) is pinned into ``train`` so it never leaks into
    ``val`` or ``holdout``.
    """
    if train_size + val_size + holdout_size != total_seeds:
        raise ValueError("Split sizes must sum to total_seeds.")
    if not (0 <= canonical_seed_id < total_seeds):
        raise ValueError(f"canonical_seed_id={canonical_seed_id} out of range 0..{total_seeds - 1}.")

    remaining = [s for s in range(total_seeds) if s != canonical_seed_id]
    rng = random.Random(rng_seed)
    rng.shuffle(remaining)

    train = sorted([canonical_seed_id] + remaining[: train_size - 1])
    val = sorted(remaining[train_size - 1 : train_size - 1 + val_size])
    holdout = sorted(remaining[train_size - 1 + val_size :])

    def list_sha(items: list[int]) -> str:
        return hashlib.sha256(",".join(str(x) for x in items).encode("utf-8")).hexdigest()

    return {
        "schema_version": "1.0",
        "rng_seed": rng_seed,
        "total_seeds": total_seeds,
        "canonical_seed_id": canonical_seed_id,
        "canonical_seed_split": "train",
        "counts": {
            "train": len(train),
            "val": len(val),
            "holdout": len(holdout),
        },
        "sha256": {
            "train": list_sha(train),
            "val": list_sha(val),
            "holdout": list_sha(holdout),
        },
        "splits": {
            "train": train,
            "val": val,
            "holdout": holdout,
        },
    }


def write_seed_splits(out_path: Path = DEFAULT_SPLITS_PATH) -> dict[str, Any]:
    """Generate and persist deterministic train/val/holdout seed splits JSON."""
    payload = generate_seed_splits()
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate and freeze a parametric ERP seed or write seed splits.")
    parser.add_argument("--seed-id", type=int, default=None, help="Seed ID in 0..999.")
    parser.add_argument("--task-dir", default=str(TASK_DIR), help="Target task directory.")
    parser.add_argument("--no-patch-verify", action="store_true", help="Skip patching verify.py.")
    parser.add_argument(
        "--write-splits",
        action="store_true",
        help="Write deterministic train/val/holdout (800/100/100) seed_splits.json.",
    )
    parser.add_argument(
        "--splits-out",
        default=str(DEFAULT_SPLITS_PATH),
        help=f"Output path for --write-splits (default: {DEFAULT_SPLITS_PATH}).",
    )
    args = parser.parse_args()

    if not args.write_splits and args.seed_id is None:
        parser.error("Provide --seed-id or --write-splits.")

    if args.write_splits:
        splits_path = Path(args.splits_out).resolve()
        payload = write_seed_splits(splits_path)
        print(f"Wrote {splits_path}: counts={payload['counts']} canonical_split={payload['canonical_seed_split']}")

    if args.seed_id is not None:
        target = Path(args.task_dir).resolve()
        seed_data = generate_seed_data(args.seed_id)
        score = score_seed_complexity(seed_data)
        freeze_seed(args.seed_id, target, patch_verify=not args.no_patch_verify)
        print(f"Froze seed_id={args.seed_id} into {target}: {json.dumps(score)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
