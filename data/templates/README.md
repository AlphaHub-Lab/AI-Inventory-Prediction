# Sales import templates

Fill both CSV templates with the same product set. These files contain headers only; they are not importable until you add real records.

## `catalog_template.csv`

- `Product_ID`: stable SKU identifier. Keep it as text and preserve leading zeroes.
- `Product_Name`, `Category`, `Supplier`: non-empty labels.
- `Quantity_in_Stock`, `Reorder_Level`: non-negative whole numbers.
- `Selling_Price_INR`: current non-negative unit price.

## `daily_sales_template.csv`

- `date`: transaction day in `YYYY-MM-DD` format.
- `SKU`: must match a `Product_ID` in the catalog exactly.
- `quantity_sold`: non-negative whole units. Use `0` for a verified no-sale day.
- `selling_price`: non-negative unit price for that SKU/day.
- `promotion_flag`, `holiday_flag`: `0` or `1`.

Provide one row for every SKU on every calendar day in the selected date range. Do not omit zero-sale days. Each `(date, SKU)` pair must be unique, and both files must cover exactly the same SKU set. Use real transaction history; do not assign dates or quantities to basket-only records.

Copy the templates to working files, fill them with real data, then validate:

```powershell
Copy-Item data\templates\catalog_template.csv data\catalog.csv
Copy-Item data\templates\daily_sales_template.csv data\daily_sales.csv
python ml\validate_sales_dataset.py `
  --sales-csv data\daily_sales.csv `
  --catalog-csv data\catalog.csv
```

The headers-only templates intentionally fail validation until populated. Once validation succeeds, follow the import and training commands in the project README and confirm the target business ID before importing.
