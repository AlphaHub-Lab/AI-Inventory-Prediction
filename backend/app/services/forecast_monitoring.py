"""Retrospective forecast accuracy monitoring against realized daily sales."""
from ..dates import business_today
from datetime import date, timedelta

from sqlalchemy import and_, case, func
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

    actual_col = sales_by_day.c.actual_quantity
    predicted_col = func.coalesce(Forecast.predicted_quantity, 0)
    forecast_query = db.query(
        Forecast.model_name,
        Forecast.model_version,
        func.coalesce(func.sum(case((actual_col.is_not(None), 1), else_=0)), 0).label("sample_count"),
        func.coalesce(func.sum(case((actual_col.is_(None), 1), else_=0)), 0).label("missing_sales_days"),
        func.coalesce(func.sum(case((actual_col.is_not(None), func.abs(predicted_col - actual_col)), else_=0)), 0).label("absolute_error"),
        func.coalesce(func.sum(case((actual_col.is_not(None), actual_col), else_=0)), 0).label("actual_total"),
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
    rows = (
        forecast_query
        .group_by(Forecast.model_name, Forecast.model_version)
        .order_by(Forecast.model_name.asc(), Forecast.model_version.asc())
        .all()
    )

    results = []
    total_missing = 0
    for model_name, version, sample_count, missing_days, absolute_error, actual_total in rows:
        samples = int(sample_count or 0)
        missing = int(missing_days or 0)
        abs_err = float(absolute_error or 0.0)
        act_tot = float(actual_total or 0.0)
        total_missing += missing
        wape = abs_err / act_tot * 100 if act_tot else None
        if samples < min_samples or wape is None:
            status = "insufficient_data"
        elif wape > max_wape_pct:
            status = "alert"
        else:
            status = "healthy"
        results.append({
            "model_name": model_name,
            "model_version": version,
            "sample_count": samples,
            "missing_sales_days": missing,
            "mae": round(abs_err / samples, 4) if samples else None,
            "wape_pct": round(wape, 2) if wape is not None else None,
            "actual_units": round(act_tot, 2),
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
