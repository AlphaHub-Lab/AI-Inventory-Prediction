# Phase 3 data readiness

## Supplied grocery files

The two supplied files contain the same 9,835 baskets in the same order:

| File | Format | Rows |
| --- | --- | ---: |
| `groceries.csv` | Headerless, variable-length list of item names per basket | 9,835 |
| `groceries - groceries.csv` | `Item(s)` count plus up to 32 item slots | 9,835 |

The expanded file's `Item(s)` value matches the number of populated item slots in every row. Together the files contain 169 distinct item names and 43,367 item occurrences.

They have no transaction date, SKU/product ID, item quantity, unit price, discount, store, inventory balance, or stockout flag. They are suitable for co-purchase/market-basket analysis after product identity mapping. They are not suitable for dated sales forecasting, daily SKU aggregation, revenue analysis, or inventory movement reconstruction. No dates or quantities should be inferred from row order or basket membership.

Use `ml/validate_market_basket_data.py` to confirm both encodings match before a future association-analysis import. It reports basket dimensions and explicitly marks the data as unsuitable for demand forecasting.

## Live database snapshot

The local `inventory` database currently has 30 demo SKUs and 10,950 seeded sales rows from 2025-12-12 through 2026-12-11. The rows are generated demo history, not the supplied basket data or verified business sales. Before the Phase 3 movement changes, the database had no `inventory_transactions`, so those old product balances cannot be reconstructed as a trustworthy historical movement ledger.

The hosted database check on 2026-12-12 found six active businesses and two active products. Only one product had dated sales, with two rows covering 2026-10-01 through 2026-10-02. Persisted forecasts at that check comprised 35 `seasonal_baseline` rows and two `LightGBM-v2` rows; the latest scheduled-job cycle added 28 rows without errors. This volume is not enough to validate or train a reliable SKU demand model. The current baseline fallback keeps the pipeline running, but its outputs should be treated as provisional until more dated sales are loaded.

## Import requirements

`ml/validate_sales_dataset.py` validates the existing daily SKU-panel format before import. It requires a complete calendar panel with explicit zero-sale rows; unique catalog SKUs; matching sales/catalog SKU sets; valid dates; non-negative whole-number quantities; finite non-negative prices and stock levels; and valid promotion/holiday flags. The importing and training commands require an explicit business ID and set the tenant context before database access.

To train demand forecasts, supply dated sales records with SKU and quantity, plus a matching catalog. The basket files can be retained for a future, separate association-analysis workflow.

For the next live-modeling stage, import a matching catalog and daily sales history with stable SKU identifiers, transaction dates, and quantities. Include explicit zero-sale days for each active SKU and enough consecutive history for chronological evaluation; validate the files with `ml/validate_sales_dataset.py` before importing or training. Do not derive dates or daily quantities from the basket CSVs.

The application can produce a provisional 7- or 14-day cold-start forecast from live sales before a trained SKU model is usable. The fallback averages over the calendar span from the first recorded sale through today (up to 28 days) and applies a weekday/weekend adjustment, so the first seven days are no longer diluted by 21 assumed prior zero-sale days. A persisted XGBoost model still needs a matching trained SKU profile and 28 consecutive days of recent history; the short-history baseline is operational coverage, not a validated accuracy claim.

Starter CSV headers are available in [`data/templates`](data/templates/README.md). Keep SKU values as text, especially when they contain leading zeroes; the validator and importer now preserve the `SKU` column as text when reading CSV files.

## Synthetic gap-fill training experiment

At the user's request, a separate 365-day synthetic daily panel was generated for the two active products, using 2025-12-12 through 2026-12-11. It contains 730 SKU/day rows: 728 generated rows and the two observed rows preserved from the hosted database. The data is stored under [`data/synthetic_training`](data/synthetic_training/README.md) and was trained from an isolated SQLite copy; no synthetic rows were written to the hosted database.

The XGBoost candidate did not pass the promotion gate. Its WAPE was 50.57% versus the seasonal baseline's 44.38% at 7 days, and 46.13% versus 44.76% at 28 days. The experiment's candidate artifact is retained only for isolated review and is not connected to the live scheduler. These synthetic evaluation scores do not establish real-world accuracy; production training still needs dated sales history from the business.

Following the request to assign a date sequence to the supplied grocery baskets, a second isolated experiment was trained from all 9,835 baskets and 169 item names. Basket rows were evenly assigned in row order over the same synthetic 365-day range, each item occurrence was counted as one unit, and placeholder prices were used. This produced 61,685 complete SKU/day rows. XGBoost beat the seasonal baseline on this generated panel (WAPE 77.54% vs. 86.50% at 7 days; 77.10% vs. 82.28% at 28 days), so the trainer saved an artifact only in [`data/synthetic_basket_training/artifacts`](data/synthetic_basket_training/README.md). The live database and serving model remain unchanged. Because both dates and quantities were invented, these scores must not be treated as evidence of production forecast accuracy.

The isolated candidate also generated a 14-day forecast for all 169 synthetic SKUs, producing 2,366 forecast rows in the staging database and [`synthetic_forecasts_14d.csv`](data/synthetic_basket_training/synthetic_forecasts_14d.csv). This completes a pipeline smoke demonstration only; production modeling still requires real dated SKU sales and actual price/catalog inputs.

The basket rows were assigned across a 90-day synthetic range (2026-09-14 through 2026-12-12), then split as requested: 62 training days (through 2026-11-14) and the final 28 days for testing (2026-11-15 through 2026-12-12). At a one-unit demand-event threshold, holdout precision/recall/accuracy were 85.34%/81.06%/79.40%. Quantity WAPE was 48.44% for XGBoost versus 45.91% for the seasonal baseline, so XGBoost still lost on quantity forecasting. See [`data/synthetic_basket_90d`](data/synthetic_basket_90d/README.md) and [`training_metrics.json`](data/synthetic_basket_90d/training_metrics.json). This remains a synthetic row-order exercise, not observed three-month sales.
