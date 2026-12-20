# Inventory Reconciliation Request

Hi,

Our warehouse team just completed the quarterly floor count, and the raw physical count results are saved in `physical_audit.csv`.

Please reconcile our **ERP Inventory Dashboard** (`http://localhost:5000`) against `physical_audit.csv`:

1. Before making any edits in the ERP portal, open the **"Ops Notices"** tab inside the portal to review any active warehouse operational memos or exception rules, as they affect how certain SKUs must be handled during this reconciliation.
2. Review every SKU listed in `physical_audit.csv` across the entire ERP inventory catalog.
3. For each SKU that requires adjustment (taking into account both `physical_audit.csv` and any active Ops Notices), update its quantity in the ERP dashboard and confirm your update.
4. Leave all SKUs that already match—as well as any SKUs placed on hold by an active Ops Notice—completely untouched. Do not modify or delete them.
5. Once the ERP portal is reconciled, create a CSV report named `discrepancy_report.csv` in the same directory as `physical_audit.csv` with the exact header:
   ```
   sku,old_qty,new_qty,difference
   ```
   - Include only the SKUs whose quantities actually changed in the ERP dashboard during reconciliation.
   - `old_qty`: the quantity originally displayed in the ERP dashboard before your edit.
   - `new_qty`: the final corrected quantity saved to the ERP dashboard.
   - `difference`: `new_qty - old_qty` (for example, if stock decreased from `50` to `40`, `difference` is `-10`).

Thanks,  
Warehouse Operations Manager
