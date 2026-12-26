"""Retrospective forecast accuracy monitoring against realized daily sales."""
from ..dates import business_today
from datetime import date, timedelta

from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from ..models import Forecast, Sale


def summarize_forecast_accuracy(
    db: Session,
    days: int = 30,
    min_samples: int = 20,
    max_wape_pct: float = 80.0,
    business_id: str | None = None,
) -> dict:
    """Return per-model accuracy for completed forecast dates in the window.

    Missing sales rows are tracked separately as ``missing_sales_days`` rather
    than being treated as zero demand.
    """
    end_date = business_today() - timedelta(days=1)
    start_date = end_date - timedelta(days=days - 1)
    scoped_business_id = db.info.get("business_id") if business_id is None else business_id

    sales_query = db.query(
        Sale.product_id.label("product_id"),
        Sale.date.label("sales_date"),
        func.sum(Sale.quantity_sold).label("actual_quantity"),
    ).filter(
        Sale.date >= start_date,
        Sale.date <= end_date,
    )
    if scoped_business_id is not None:
        sales_query = sales_query.filter(Sale.business_id == scoped_business_id)
    sales_by_day = sales_query.group_by(Sale.product_id, Sale.date).subquery()

    forecast_query = db.query(
        Forecast.model_name,
        Forecast.model_version,
        Forecast.predicted_quantity,
        sales_by_day.c.actual_quantity,
    ).outerjoin(
        sales_by_day,
        and_(
            sales_by_day.c.product_id == Forecast.product_id,
            sales_by_day.c.sales_date == Forecast.forecast_date,
        ),
    ).filter(
        Forecast.forecast_date >= start_date,
        Forecast.forecast_date <= end_date,
    )
    if scoped_business_id is not None:
        forecast_query = forecast_query.filter(Forecast.business_id == scoped_business_id)
    rows = forecast_query.all()

    grouped: dict[tuple[str, str], list[tuple[float, float]]] = {}
    missing_by_model: dict[tuple[str, str], int] = {}
    for model_name, version, predicted, actual in rows:
        key = (model_name, version)
        if actual is None:
            missing_by_model[key] = missing_by_model.get(key, 0) + 1
            grouped.setdefault(key, [])
            continue
        grouped.setdefault(key, []).append((float(predicted or 0), float(actual)))

    results = []
    total_missing = 0
    for (model_name, version), pairs in sorted(grouped.items()):
        missing_days = missing_by_model.get((model_name, version), 0)
        total_missing += missing_days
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
            "missing_sales_days": missing_days,
            "mae": round(absolute_error / len(pairs), 4) if pairs else None,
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
        "total_missing_sales_days": total_missing,
        "models": results,
    }
