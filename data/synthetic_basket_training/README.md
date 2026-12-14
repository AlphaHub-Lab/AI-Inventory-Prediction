# Synthetic training experiment from grocery baskets

**This is not dated sales history. Every date, unit quantity, and price below is an explicit synthetic assumption. Do not import this dataset into a live business or interpret its model scores as real-world accuracy.**

The source baskets contain item names and co-occurrence only. For an isolated training experiment, the 9,835 basket rows were assigned in row order, evenly across 365 days from 2025-12-12 through 2026-12-11. Each item occurrence was treated as one unit sold on its assigned day. Every item receives an explicit zero row on days when it does not occur. Prices are placeholders of INR 100 per unit; promotion and holiday flags are set to zero because the source contains no such information. The catalog labels and stock fields are placeholders.

The 169 item names form synthetic SKUs. A separate SQLite database and model artifact directory are used. The hosted database, live forecast rows, and daily scheduler are not modified.

On this generated panel, XGBoost beat the seasonal baseline's WAPE at 7 days (77.54% vs. 86.50%) and 28 days (77.10% vs. 82.28%). The trainer promoted the candidate **only inside this synthetic experiment**. The WAPE remains high, and the experiment's promotion result does not apply to real sales or production. The saved artifact under `artifacts/` must not be copied into the live model directory.

For a demand-occurrence classification view, positive means actual quantity of at least one unit and predicted quantity of at least one unit. On the same rolling-origin folds, 7-day accuracy/precision/recall/F1 were 79.15%/80.71%/50.71%/62.28%; 28-day scores were 78.15%/83.20%/47.49%/60.46%. These classification scores depend on that one-unit threshold and share the synthetic-data limitations above.

Files:

- `synthetic_catalog.csv`: synthetic catalog with placeholder values.
- `synthetic_daily_sales.csv`: complete date-by-SKU panel with `record_origin` and `data_source` provenance columns.
- `synthetic_basket_training.db`: isolated trainer database, generated locally and ignored by Git.
- `synthetic_forecasts_14d.csv`: 14-day inference output for all 169 synthetic SKUs.
- `training_metrics.json`: rolling-origin comparison with an explicit synthetic-only scope marker.
- `artifacts/indian_supermarket_xgb.joblib`: model trained and promoted only inside this isolated experiment; never mounted by the live scheduler.
