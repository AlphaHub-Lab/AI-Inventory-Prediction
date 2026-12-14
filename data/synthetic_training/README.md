# Synthetic forecast training experiment

**All generated rows are synthetic. They are not recovered or estimated actual sales. Do not import this dataset into a live business or present its evaluation scores as real-world accuracy.**

This isolated experiment fills a 365-day daily panel from 2025-12-12 through 2026-12-11 for the active product catalog that was available when it was generated. Two existing observed sale rows are preserved and marked `observed`; every other row is marked `synthetic_gap_fill`. Generated values use a fixed random seed, weekly and annual patterns, a gentle trend, synthetic promotion markers, and Poisson noise.

The model is trained against `synthetic_training.db`; output artifacts and metrics are written under the ignored `artifacts/` directory. The live hosted database and the scheduler's model-artifact directory are not modified. The model's promotion decision is only a result within this synthetic experiment and does not make it suitable for production.

The XGBoost candidate was rejected by the promotion gate. Its WAPE was 50.57% versus the seasonal baseline's 44.38% at 7 days, and 46.13% versus 44.76% at 28 days. No serving artifact was promoted. These scores only compare models on the generated panel; they do not measure expected real-world accuracy.

Files:

- `synthetic_catalog.csv`: catalog snapshot used for the experiment.
- `synthetic_daily_sales.csv`: complete date-by-SKU panel, with `record_origin` for provenance.
- `synthetic_training.db`: isolated training database; generated locally and ignored by Git.
- `unpromoted_candidate.joblib`: final XGBoost fit for experimentation only; it did not pass validation and is not connected to the live scheduler.
- `training_metrics.json`: rolling-origin comparison with seasonal baseline.
- `artifacts/training_metrics.json`: original trainer output; the candidate artifact is absent because the promotion gate rejected it.
