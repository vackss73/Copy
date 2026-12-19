# Inventory Reconciliation Request

Hi,

Our warehouse team just finished a full physical floor count, and the verified quantities are recorded in `physical_audit.csv`.

Please reconcile our **ERP Inventory Dashboard** (`http://localhost:5000`) against `physical_audit.csv`:

1. Review the current stock quantities in the ERP dashboard for every SKU listed in `physical_audit.csv`.
2. For any SKU whose ERP stock quantity does not match `physical_audit.csv`, update its quantity in the ERP dashboard to the physical audit count and save your changes.
3. Leave any SKUs that already match `physical_audit.csv` untouched—do not modify or delete them.
4. Once the ERP portal is reconciled, create a CSV report named `discrepancy_report.csv` in the same directory as `physical_audit.csv` with the exact header:
   ```
   sku,old_qty,new_qty,difference
   ```
   - Include only the SKUs whose quantities changed during reconciliation.
   - `old_qty`: the quantity originally displayed in the ERP dashboard before your edit.
   - `new_qty`: the corrected physical count saved to the ERP dashboard.
   - `difference`: `new_qty - old_qty` (for example, if stock decreased from `50` to `40`, `difference` is `-10`).

Thanks,  
Warehouse Operations Manager
