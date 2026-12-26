from ..dates import business_today
from datetime import date, timedelta
from functools import lru_cache
import importlib.util
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Forecast, Product, Sale
from .forecast_model import ARTIFACT_PATH, get_forecast_artifact_status, load_model_bundle, predict_sku_day

_ENGINE_STATUS_CACHE_TTL_S = 60.0
_ENGINE_STATUS_LOCK = threading.Lock()
_ENGINE_STATUS_CACHE: tuple[float, tuple[Any, ...], dict[str, Any]] | None = None


def clear_forecast_engine_status_cache() -> None:
    """Clear the cached engine status descriptor (used by tests or after model deployment)."""
    global _ENGINE_STATUS_CACHE
    with _ENGINE_STATUS_LOCK:
        _ENGINE_STATUS_CACHE = None


def _artifact_mtime_ns() -> int | None:
    try:
        return Path(ARTIFACT_PATH).stat().st_mtime_ns
    except OSError:
        return None


def _hf_model_cached(model_id: str) -> bool:
    project_cache = Path(__file__).resolve().parents[3] / ".hf_cache"
    hf_home = Path(os.environ.get("HF_HOME", str(project_cache)))
    snapshots = hf_home / "hub" / f"models--{model_id.replace('/', '--')}" / "snapshots"
    try:
        return any(entry.is_dir() and any(entry.iterdir()) for entry in snapshots.iterdir())
    except OSError:
        return False


def get_forecast_engine_status() -> dict[str, Any]:
    global _ENGINE_STATUS_CACHE
    settings = get_settings()
    requested = settings.forecast_engine.strip().lower()
    cache_key = (
        requested,
        settings.chronos_model_id,
        settings.timesfm_model_id,
        os.environ.get("HF_HOME", ""),
        _artifact_mtime_ns(),
    )
    now = time.monotonic()
    with _ENGINE_STATUS_LOCK:
        if _ENGINE_STATUS_CACHE is not None:
            cached_at, cached_key, cached_val = _ENGINE_STATUS_CACHE
            if cached_key == cache_key and (now - cached_at) < _ENGINE_STATUS_CACHE_TTL_S:
                return dict(cached_val)

    result = _compute_forecast_engine_status(settings, requested)
    with _ENGINE_STATUS_LOCK:
        _ENGINE_STATUS_CACHE = (now, cache_key, dict(result))
    return result


def _compute_forecast_engine_status(settings: Any, requested: str) -> dict[str, Any]:
    if requested in {"xgboost", "auto"}:
        artifact = get_forecast_artifact_status()
        deps_ok = bool(artifact["ml_dependencies_available"])
        artifact_ok = bool(artifact["artifact_present"])
        if deps_ok and artifact_ok:
            return {
                "requested_engine": requested,
                "active_engine": "xgboost",
                "fallback_active": False,
                "fallback_reason": None,
                "ml_dependencies_available": True,
                "artifact_present": True,
            }
        reasons: list[str] = []
        if artifact["missing_dependencies"]:
            reasons.append(f"Missing ML dependencies: {', '.join(artifact['missing_dependencies'])}")
        if not artifact_ok:
            reasons.append(f"Forecast artifact not found at {artifact['artifact_path']}")
        return {
            "requested_engine": requested,
            "active_engine": "seasonal_baseline",
            "fallback_active": True,
            "fallback_reason": "; ".join(reasons) if reasons else "XGBoost forecast model unavailable",
            "ml_dependencies_available": deps_ok,
            "artifact_present": artifact_ok,
        }

    if requested == "chronos2":
        missing = [pkg for pkg in ("chronos", "pandas") if importlib.util.find_spec(pkg) is None]
        deps_ok = not missing
        artifact_ok = _hf_model_cached(settings.chronos_model_id)
        return {
            "requested_engine": requested,
            "active_engine": "chronos2" if deps_ok else "unavailable",
            "fallback_active": False,
            "fallback_reason": (
                None
                if deps_ok
                else f"Missing optional Chronos-2 dependencies ({', '.join(missing)}); install ml/requirements-chronos.txt"
            ),
            "ml_dependencies_available": deps_ok,
            "artifact_present": artifact_ok,
        }

    if requested in {"timesfm25", "timesfm-2.5"}:
        missing = [pkg for pkg in ("timesfm", "numpy") if importlib.util.find_spec(pkg) is None]
        deps_ok = not missing
        artifact_ok = _hf_model_cached(settings.timesfm_model_id)
        return {
            "requested_engine": requested,
            "active_engine": "timesfm25" if deps_ok else "unavailable",
            "fallback_active": False,
            "fallback_reason": (
                None
                if deps_ok
                else f"Missing optional TimesFM 2.5 dependencies ({', '.join(missing)}); install ml/requirements-timesfm.txt"
            ),
            "ml_dependencies_available": deps_ok,
            "artifact_present": artifact_ok,
        }

    return {
        "requested_engine": requested,
        "active_engine": "unavailable",
        "fallback_active": False,
        "fallback_reason": f"Unsupported FORECAST_ENGINE '{requested}'",
        "ml_dependencies_available": False,
        "artifact_present": False,
    }


@lru_cache(maxsize=1)
def _load_chronos2_pipeline():
    project_cache = Path(__file__).resolve().parents[3] / ".hf_cache"
    os.environ.setdefault("HF_HOME", str(project_cache))
    try:
        from chronos import Chronos2Pipeline
    except ImportError as exc:
        raise RuntimeError("Chronos-2 is selected but optional dependencies are missing; install ml/requirements-chronos.txt") from exc
    return Chronos2Pipeline.from_pretrained(
        get_settings().chronos_model_id,
        device_map=get_settings().chronos_device,
    )


def _chronos_product_forecast(db: Session, product: Product, horizon_days: int):
    import pandas as pd

    today = business_today()
    rows = db.query(Sale.date, func.sum(Sale.quantity_sold)).filter(
        Sale.product_id == product.id,
        Sale.date >= today - timedelta(days=90),
        Sale.date <= today,
    ).group_by(Sale.date).order_by(Sale.date).all()
    if len(rows) < 28 or (today - rows[-1][0]).days > 7:
        return None
    observed = {day: float(quantity) for day, quantity in rows}
    latest = rows[-1][0]
    history_dates = [latest - timedelta(days=offset) for offset in range(27, -1, -1)]
    if any(day not in observed for day in history_dates):
        return None

    gap_days = (today - latest).days
    context = pd.DataFrame({
        "item_id": [str(product.id)] * len(history_dates),
        "timestamp": pd.to_datetime(history_dates),
        "target": [observed[day] for day in history_dates],
    })
    prediction_length = gap_days + horizon_days
    forecast = _load_chronos2_pipeline().predict_df(
        context,
        prediction_length=prediction_length,
        quantile_levels=[0.1, 0.5, 0.9],
        id_column="item_id",
        timestamp_column="timestamp",
        target="target",
    )
    quantile_columns = []
    for column in forecast.columns:
        try:
            quantile = float(column)
        except (TypeError, ValueError):
            continue
        if 0 <= quantile <= 1:
            quantile_columns.append((abs(quantile - 0.5), column))
    if not quantile_columns:
        raise RuntimeError("Chronos-2 output did not include a median quantile column")
    median_column = min(quantile_columns)[1]
    forecast = forecast.sort_values("timestamp")
    if len(forecast) < prediction_length:
        raise RuntimeError("Chronos-2 returned fewer forecast steps than requested")
    selected = forecast.iloc[gap_days:gap_days + horizon_days]
    predictions = [
        (today + timedelta(days=index + 1), max(0.0, float(value)))
        for index, value in enumerate(selected[median_column].tolist())
    ]
    if len(predictions) != horizon_days:
        raise RuntimeError("Chronos-2 forecast horizon is incomplete")
    version = get_settings().chronos_model_id
    return predictions, "chronos2_zero_shot", version[:40]


@lru_cache(maxsize=1)
def _load_timesfm25_model():
    project_cache = Path(__file__).resolve().parents[3] / ".hf_cache"
    os.environ.setdefault("HF_HOME", str(project_cache))
    try:
        import timesfm
    except ImportError as exc:
        raise RuntimeError("TimesFM 2.5 is selected but optional dependencies are missing; install ml/requirements-timesfm.txt") from exc
    model_id = get_settings().timesfm_model_id
    model = timesfm.TimesFM_2p5_200M_torch.from_pretrained(model_id)
    model.compile(timesfm.ForecastConfig(
        max_context=90,
        max_horizon=256,
        normalize_inputs=True,
        per_core_batch_size=1,
        use_continuous_quantile_head=True,
        force_flip_invariance=True,
        infer_is_positive=True,
        fix_quantile_crossing=True,
    ))
    return model


def _timesfm_product_forecast(db: Session, product: Product, horizon_days: int):
    import numpy as np

    today = business_today()
    rows = db.query(Sale.date, func.sum(Sale.quantity_sold)).filter(
        Sale.product_id == product.id,
        Sale.date >= today - timedelta(days=90),
        Sale.date <= today,
    ).group_by(Sale.date).order_by(Sale.date).all()
    if len(rows) < 28 or (today - rows[-1][0]).days > 7:
        return None
    observed = {day: float(quantity) for day, quantity in rows}
    latest = rows[-1][0]
    history_dates = [latest - timedelta(days=offset) for offset in range(27, -1, -1)]
    if any(day not in observed for day in history_dates):
        return None
    gap_days = (today - latest).days
    forecast_length = gap_days + horizon_days
    point_forecast, _ = _load_timesfm25_model().forecast(
        horizon=forecast_length,
        inputs=[np.asarray([observed[day] for day in history_dates], dtype=np.float32)],
    )
    values = np.asarray(point_forecast)[0].tolist()
    selected = values[gap_days:gap_days + horizon_days]
    if len(selected) != horizon_days:
        raise RuntimeError("TimesFM 2.5 returned fewer forecast steps than requested")
    predictions = [
        (today + timedelta(days=index + 1), max(0.0, float(value)))
        for index, value in enumerate(selected)
    ]
    version = get_settings().timesfm_model_id
    return predictions, "timesfm25_zero_shot", version[:40]


def average_daily_sales(db: Session, product_id: int, lookback: int = 28) -> float:
    start = business_today() - timedelta(days=lookback - 1)
    total, first_sale_day = db.query(
        func.coalesce(func.sum(Sale.quantity_sold), 0), func.min(Sale.date),
    ).filter(
        Sale.product_id == product_id,
        Sale.date >= start,
        Sale.date <= business_today(),
    ).one()
    if first_sale_day is None:
        return 0.0
    observed_days = min(lookback, (business_today() - first_sale_day).days + 1)
    return float(total or 0) / max(1, observed_days)


def _trained_product_forecast(db: Session, product: Product, horizon_days: int):
    bundle = load_model_bundle()
    if not bundle or product.sku not in bundle["sku_codes"]:
        return None

    today = business_today()
    rows = db.query(Sale.date, func.sum(Sale.quantity_sold)).filter(
        Sale.product_id == product.id,
        Sale.date >= today - timedelta(days=60),
        Sale.date <= today,
    ).group_by(Sale.date).order_by(Sale.date).all()
    if not rows:
        return None
    observed = {day: float(quantity) for day, quantity in rows}
    latest = max(observed)
    if (today - latest).days > 7:
        return None

    history_start = latest - timedelta(days=27)
    history_dates = [history_start + timedelta(days=offset) for offset in range(28)]
    if any(day not in observed for day in history_dates):
        return None
    history = [observed[day] for day in history_dates]
    category = product.category.name if product.category else ""

    # Bring the observed history to today before forecasting future dates.
    while latest < today:
        target = latest + timedelta(days=1)
        prediction = predict_sku_day(bundle, product.sku, category, float(product.price), target, history)
        if prediction is None:
            return None
        history.append(prediction)
        history = history[-28:]
        latest = target

    model_horizon = min(horizon_days, int(bundle.get("horizon_days", 7)))
    generated = []
    for offset in range(1, model_horizon + 1):
        target = today + timedelta(days=offset)
        prediction = predict_sku_day(bundle, product.sku, category, float(product.price), target, history)
        if prediction is None:
            return None
        generated.append((target, prediction))
        history.append(prediction)
        history = history[-28:]
    return generated, bundle["model_name"], bundle["version"]


def forecast_product(
    db: Session,
    product: Product,
    horizon_days: int = 7,
    persist: bool = True,
    commit: bool = True,
) -> list[Forecast]:
    engine = get_settings().forecast_engine
    if engine == "chronos2":
        trained = _chronos_product_forecast(db, product, horizon_days)
    elif engine in {"timesfm25", "timesfm-2.5"}:
        trained = _timesfm_product_forecast(db, product, horizon_days)
    elif engine in {"xgboost", "auto"}:
        trained = _trained_product_forecast(db, product, horizon_days)
    else:
        raise ValueError("FORECAST_ENGINE must be xgboost, auto, chronos2, or timesfm25")
    if trained:
        model_predictions, trained_name, trained_version = trained
        predictions = [
            (target, quantity, trained_name, trained_version)
            for target, quantity in model_predictions
        ]
        fallback_start = len(model_predictions) + 1
    else:
        predictions = []
        fallback_start = 1

    if not trained or len(predictions) < horizon_days:
        velocity = average_daily_sales(db, product.id)
        for offset in range(fallback_start, horizon_days + 1):
            target = business_today() + timedelta(days=offset)
            weekend_factor = 1.12 if target.weekday() in (5, 6) else 0.96
            predictions.append((target, max(0.0, round(velocity * weekend_factor, 2)), "seasonal_baseline", "v1"))

    if not persist:
        return [
            Forecast(
                business_id=product.business_id,
                product_id=product.id,
                forecast_date=target,
                predicted_quantity=round(predicted, 2),
                model_name=model_name,
                model_version=version,
                horizon_days=horizon_days,
            )
            for target, predicted, model_name, version in predictions
        ]

    dates = [target for target, _, _, _ in predictions]
    existing_rows = db.query(Forecast).filter(
        Forecast.product_id == product.id,
        Forecast.forecast_date.in_(dates),
    ).all()
    desired_keys = {(target, model_name) for target, _, model_name, _ in predictions}
    existing = {
        (row.forecast_date, row.model_name): row
        for row in existing_rows
    }
    for key, row in existing.items():
        if key not in desired_keys:
            db.delete(row)
    generated = []
    for target, predicted, model_name, version in predictions:
        row = existing.get((target, model_name))
        if row is None:
            row = Forecast(
                business_id=product.business_id,
                product_id=product.id,
                forecast_date=target,
                predicted_quantity=round(predicted, 2),
                model_name=model_name,
                model_version=version,
                horizon_days=horizon_days,
            )
            db.add(row)
        else:
            row.predicted_quantity = round(predicted, 2)
            row.horizon_days = horizon_days
        generated.append(row)
    if commit:
        product_id = product.id
        db.commit()
        return (
            db.query(Forecast)
            .filter(
                Forecast.product_id == product_id,
                Forecast.forecast_date.in_(dates),
            )
            .order_by(Forecast.forecast_date.asc())
            .all()
        )
    return generated


def forecast_sum(
    db: Session,
    product: Product,
    days: int,
    persist: bool = True,
    commit: bool = True,
) -> int:
    rows = forecast_product(db, product, max(days, 1), persist=persist, commit=commit)
    return int(math.ceil(sum(row.predicted_quantity for row in rows[:days])))
