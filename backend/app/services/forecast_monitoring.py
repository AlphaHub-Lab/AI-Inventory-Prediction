"""Retrospective forecast accuracy monitoring against realized daily sales."""
from datetime import date, timedelta

from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from ..models import Forecast, Sale


def summarize_forecast_accuracy(
    db: Session,
    days: int = 30,
    min_samples: int = 20,
    max_wape_pct: float = 80.0,
) -> dict:
    """Return per-model accuracy for completed forecast dates in the window."""
    end_date = date.today() - timedelta(days=1)
    start_date = end_date - timedelta(days=days - 1)
    sales_by_day = db.query(
        Sale.product_id.label("product_id"),
        Sale.date.label("sales_date"),
        func.sum(Sale.quantity_sold).label("actual_quantity"),
    ).filter(
        Sale.date >= start_date,
        Sale.date <= end_date,
    ).group_by(Sale.product_id, Sale.date).subquery()

    rows = db.query(
        Forecast.model_name,
        Forecast.model_version,
        Forecast.predicted_quantity,
        func.coalesce(sales_by_day.c.actual_quantity, 0),
    ).outerjoin(
        sales_by_day,
        and_(
            sales_by_day.c.product_id == Forecast.product_id,
            sales_by_day.c.sales_date == Forecast.forecast_date,
        ),
    ).filter(
        Forecast.forecast_date >= start_date,
        Forecast.forecast_date <= end_date,
    ).all()

    grouped: dict[tuple[str, str], list[tuple[float, float]]] = {}
    for model_name, version, predicted, actual in rows:
        grouped.setdefault((model_name, version), []).append((float(predicted or 0), float(actual or 0)))

    results = []
    for (model_name, version), pairs in sorted(grouped.items()):
        absolute_error = sum(abs(predicted - actual) for predicted, actual in pairs)
        actual_total = sum(actual for _, actual in pairs)
        wape = absolute_error / actual_total * 100 if actual_total else None
        if len(pairs) < min_samples or wape is None:
            status = "insufficient_data"
        elif wape > max_wape_pct:
            status = "alert"
        else:
            status = "healthy"
        results.append({
            "model_name": model_name,
            "model_version": version,
            "sample_count": len(pairs),
            "mae": round(absolute_error / len(pairs), 4),
            "wape_pct": round(wape, 2) if wape is not None else None,
            "actual_units": round(actual_total, 2),
            "status": status,
        })

    return {
        "window_start": start_date.isoformat(),
        "window_end": end_date.isoformat(),
        "days": days,
        "minimum_samples": min_samples,
        "maximum_wape_pct": max_wape_pct,
        "models": results,
    }
