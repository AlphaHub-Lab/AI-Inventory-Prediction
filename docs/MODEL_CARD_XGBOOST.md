# Model card: SKU demand forecast

## Summary

The optional XGBoost model estimates daily unit demand for known supermarket SKUs. It supports inventory planning and forecast display. It does not place orders, change stock, set prices, or make an autonomous purchasing decision.

## Model and inputs

- Estimator: `XGBRegressor` with a Poisson objective, trained recursively one day at a time.
- Features: SKU and category codes, price, weekday and annual seasonality, lagged sales (1, 7, 14, and 28 days), and trailing 7/28 day means.
- Forecast horizons: evaluated at 7 and 28 days; deployed artifact supports up to 28 days.
- Training data: daily date, SKU, quantity sold, and matching SKU catalog with category and price. The trainer rejects incomplete SKU/day panels, mismatched catalogs, duplicate daily records, and short histories.

## Evaluation and promotion

Evaluation uses expanding-window rolling origins and recursive predictions, with up to three origins per horizon. MAE, RMSE, MAPE on nonzero-sale days, WAPE, and R² are recorded for the candidate and a seasonal-naive baseline. A candidate replaces the serving artifact only when its WAPE is no worse than the baseline at both 7 and 28 days. Rejected candidates retain evaluation records but do not replace the artifact.

No accuracy claim is made for a business until its own dated sales panel has been evaluated. The seeded supermarket history is demo data. Basket/co-purchase CSVs are not valid training data for this model.

## Intended users and limitations

The output is intended for store owners and inventory staff as decision support. It can underperform when sales history is sparse or incomplete, SKU identity changes, prices/categories are stale, or demand shifts abruptly. Current features do not explicitly model promotions, holidays, stockout censoring, or supplier constraints. Products absent from the trained SKU map use the seasonal baseline.

## Operational monitoring

The `/api/models/monitoring` endpoint compares completed stored forecasts with actual daily sales by model and version. It reports MAE, WAPE, sample count, and status. The default alert threshold is WAPE above 80% with at least 20 forecast/date samples; these are operational defaults, not statistically calibrated guarantees. See [deployment notes](DEPLOYMENT.md) for the scheduled job and configuration.

## Versioning

Each training candidate gets a timestamped version. Promoted artifacts are written atomically to `ml/artifacts/indian_supermarket_xgb.joblib`; local candidate metrics are written to `ml/artifacts/training_metrics.json`. Optional MLflow tracking can retain evaluation runs and promoted artifacts when `MLFLOW_TRACKING_URI` is configured.
