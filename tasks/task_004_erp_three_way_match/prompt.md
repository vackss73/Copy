# Three-Way Match & Multi-Module ERP Reconciliation

Hi,

Today's incoming vendor invoices have been logged in `/app/vendor_invoices.csv` (`vendor_invoices.csv`). Please perform a complete three-way match across all five modules of the **Enterprise ERP Portal** (`http://localhost:5000`), apply every required portal update, and write the reconciliation report CSV.

## Workflow & Policy Instructions

1. **Inspect All Five ERP Modules Before Editing:**
   - **Ops Notices (`/notices`):** Memos are intentionally NOT shown in chronological order. Read every memo and its `Posted:` UTC timestamp carefully to resolve all multi-hop superseding override chains (SKU quarantine overrides, vendor case-pack multipliers, FX conversion rates to USD, price variance dispute threshold, escalation dollar threshold, rollback/recall/duplicate policies, and any active audit freeze).
   - **Goods Receipts (`/grns`):** Cross-check every invoice's `grn_id` for `received_qty`, `damaged_qty`, `lot_status` (`Active`, `Expired`, `Recalled`), and `receipt_type` (`Delivery`, `Rollback`, `Return`).
   - **Purchase Orders (`/pos`):** Inspect each PO's `ordered_qty`, `po_unit_price`, and `currency`.
   - **Vendor Invoices (`/invoices`):** Inspect each invoice's `record_type` (`Active` vs `DuplicateDecoy`) and current `approval_status`.

2. **Exact Reconciliation Rules & Precedence:**
   - **Skip completely (do NOT edit Inventory, PO, or Invoice; exclude from CSV):**
     1. Any SKU or PO placed under an active **Audit Freeze** notice.
     2. Any invoice marked `record_type = DuplicateDecoy` on `/invoices`.
   - **Rollback GRN (`receipt_type = Rollback`):**
     - Do **NOT** modify Inventory (`added_available = 0`, `added_quarantine = 0`; leave the SKU row untouched).
     - Set the linked PO status on `/pos` to `OnHold`.
     - Set the linked invoice approval status on `/invoices` to `Rejected`.
     - Include the row in `/app/reconciliation_summary.csv` with `net_payable_amount = 0.00`, `dispute_flag = false`, `reason_code = ROLLBACK_REVERSAL`, and `price_variance_pct` computed from the standard formula below.
   - **Active Non-Rollback Deliveries:**
     - Convert GRN `received_qty` and `damaged_qty` using the vendor's active case-pack multiplier from `/notices` (`1` unless overridden; `ordered_qty`, `billed_qty`, and all unit prices are always in individual units).
     - Convert non-USD `po_unit_price` and `invoice_unit_price` to USD using the active Treasury FX rates from `/notices` (rounding each USD unit price to 2 decimal places with standard half-up rounding, `ROUND_HALF_UP`) before computing variance or payable totals.
     - Compute `price_variance_pct = ((invoice_unit_price_usd - po_unit_price_usd) / po_unit_price_usd) * 100`, rounded to 2 decimal places using standard half-up rounding (`ROUND_HALF_UP`).
     - Compute `is_overbilled = (billed_qty > converted_received_qty)` and `is_price_dispute = (price_variance_pct > active_variance_threshold)` (comparing the rounded 2-decimal `price_variance_pct`). Set `dispute_flag = true` if either is true, else `false`.
     - **Inventory Quantities (`/`):** If `lot_status = Recalled` OR the latest chronological memo for that SKU mandates quarantine, route 100% of `converted_received_qty` (both intact and damaged) to `quarantine_qty` (`added_available = 0`). Otherwise add intact units (`converted_received_qty - converted_damaged_qty`) to `available_qty` and `converted_damaged_qty` to `quarantine_qty`. Click `Save` on the SKU row, select the exact audit reason button in `#confirm-modal`, and click `Confirm Update`.
     - **Reason Code Precedence (highest wins):** `LOT_RECALL` > `CASE_CONVERSION` > `DAMAGE_SPLIT` > `SHORT_SHIP_HOLD` (when `converted_received_qty < ordered_qty`) > `RECEIPT_OK`.
     - **PO Status (`/pos`):** `Disputed` if `dispute_flag` is `true`; else `Closed` if `converted_received_qty >= ordered_qty`; else `Partial`.
     - **Net Payable Amount (USD):** `0.00` for Rollback or Recalled/quarantine-override deliveries; otherwise `min(billed_qty, converted_intact_qty) * invoice_unit_price_usd`, rounded to 2 decimal places using standard half-up rounding (`ROUND_HALF_UP`).
     - **Invoice Approval Status (`/invoices`):** `Escalated` if `dispute_flag` is `true` OR `net_payable_amount >= active_escalation_threshold_usd`; else `Quarantined` if `Recalled` lot or active SKU quarantine override; else `Approved`.
   - Leave all frozen items, duplicate decoys, historical invoices, unrelated decoy POs, and unaffected catalog SKUs completely untouched. Verify exact SKU IDs carefully (lookalike SKUs exist).

3. **Create `/app/reconciliation_summary.csv`:**
   - Write `/app/reconciliation_summary.csv` with the exact header:
     ```
     invoice_id,po_id,sku,added_available,added_quarantine,final_po_status,final_invoice_status,net_payable_amount,price_variance_pct,dispute_flag,reason_code
     ```
   - Include one row per processed invoice from `vendor_invoices.csv` (including Rollback invoices; excluding Audit Freeze and `DuplicateDecoy` invoices).
   - Sort rows in ascending order by `invoice_id`.
   - Format `net_payable_amount` and `price_variance_pct` with 2 decimal places (e.g., `0.00`, `4.30`, `1850.00`; signed for `price_variance_pct`, e.g., `-2.15`, never `-0.00` or leading `+`).
   - Format `dispute_flag` as lowercase `true` or `false`.

Thanks,  
Accounts Payable & Warehouse Operations
