# Synthetic 90-day basket holdout

**This is an assigned-date experiment, not three months of observed sales.** The source baskets contain no dates, prices, or item quantities. Baskets are sequenced in input row order across 90 synthetic days, one unit is assumed per item occurrence, and a placeholder price of INR 100 is used. These assumptions prevent interpreting the result as real-world forecast accuracy.

The split uses the first 62 days for training and only the final 28 days for testing:

- Synthetic range: 2026-09-14 through 2026-12-12.
- Training: 2026-09-14 through 2026-11-14.
- Test: 2026-11-15 through 2026-12-12.

Precision, recall, and classification accuracy treat demand of at least one unit as positive and a predicted quantity of at least one unit as a positive prediction. The model and metrics are isolated; they are not connected to the live database or scheduler.

## Holdout results

On the 28-day synthetic holdout, demand-event precision was 85.34%, recall was 81.06%, classification accuracy was 79.40%, and F1 was 83.15% at the one-unit threshold.

Quantity accuracy was weaker: XGBoost WAPE was 48.44% over the 28-day holdout, while the seasonal baseline WAPE was 45.91%. Thus the model was less accurate than the baseline at predicting quantities. All results are synthetic and should not be used to claim real-world performance.
