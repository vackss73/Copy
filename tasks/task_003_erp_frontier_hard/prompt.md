# Dock Receiving & Multi-Module ERP Reconciliation

Hi,

Today's inbound dock deliveries have been logged in `/app/dock_receipt.csv` (`dock_receipt.csv`). Please reconcile every valid incoming delivery across the **Enterprise ERP Portal** (`http://localhost:5000`) and produce the final reconciliation summary CSV.

## Workflow & Policy Instructions

1. **Review All ERP Modules Before Editing:**
   - Open **Ops Notices** (`/notices`) and read every timestamped operational memo carefully. Pay close attention to memo posting timestamps, superseding notices, vendor unit-conversion rules, batch recall enforcement, invoice price variance / PO status policies, and any active SKU audit freezes or holds.
   - Open **Batch & Lot Ledger** (`/batches`) to verify the status (`Active`, `Expired`, `Recalled`) of every `lot_id` listed in `dock_receipt.csv`.
   - Open **Purchase Orders** (`/pos`) to inspect each PO's `ordered_qty` and `po_unit_price` before computing completion status and price variance.

2. **Reconcile Inventory (`/`):**
   - For each valid delivery (skipping any SKU/PO placed under an active audit freeze/hold notice), determine how many units should be added to `available_qty` and how many to `quarantine_qty`, then add those incoming units to the SKU's existing quantities shown in the Inventory table (`new_qty = existing_qty + added_qty`).
   - Verify exact SKU identifiers carefully before editing (several catalog SKUs have similar numeric prefixes/suffixes).
   - Click `Save` on the updated SKU row to open the confirmation modal, select the appropriate reason button (`RECEIPT_OK`, `DAMAGE_SPLIT`, `LOT_RECALL`, or `CASE_CONVERSION`), and click `Confirm Update` to commit the change and record the audit log entry.
   - Leave all frozen/held SKUs and all unaffected catalog SKUs completely untouched.

3. **Update Purchase Orders (`/pos`):**
   - For each processed receipt, update the corresponding PO status (`Open`, `Partial`, `Closed`, or `Disputed`) using the inline status buttons on `/pos` according to the active delivery completion and price variance policies in Ops Notices.
   - Leave any frozen POs and all POs not in `dock_receipt.csv` completely untouched.

4. **Create `/app/reconciliation_summary.csv`:**
   - Write `/app/reconciliation_summary.csv` with the exact header:
     ```
     po_id,sku,added_available,added_quarantine,final_po_status,price_variance_pct,dispute_flag,reason_code
     ```
   - Include one row for each processed receipt from `dock_receipt.csv` (exclude any receipt skipped due to an active freeze/hold notice).
   - Sort rows in ascending order by `po_id`.
   - `added_available`: integer units added to `available_qty` (`0` if none).
   - `added_quarantine`: integer units added to `quarantine_qty` (`0` if none).
   - `final_po_status`: final status saved for that PO (`Closed`, `Partial`, or `Disputed`).
   - `price_variance_pct`: `((invoice_unit_price - po_unit_price) / po_unit_price) * 100`, rounded to 2 decimal places (for example, `0.00`, `3.77`, `7.69`).
   - `dispute_flag`: `true` if `final_po_status` is `Disputed`, otherwise `false`.
   - `reason_code`: the exact reason button selected for that SKU (`RECEIPT_OK`, `DAMAGE_SPLIT`, `LOT_RECALL`, or `CASE_CONVERSION`).

Thanks,  
Warehouse & Procurement Operations
