from __future__ import annotations

from functools import lru_cache
import importlib.util
import logging
import os
from pathlib import Path
from datetime import date
import math
from typing import Any

logger = logging.getLogger(__name__)
_MISSING_LIB_WARNINGS: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _MISSING_LIB_WARNINGS:
        _MISSING_LIB_WARNINGS.add(key)
        logger.warning(message)


try:
    import joblib
except ImportError:  # pragma: no cover
    joblib = None
    _warn_once("joblib", "Optional ML dependency 'joblib' is not installed; falling back to baseline forecasting.")

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None
    _warn_once("numpy", "Optional ML dependency 'numpy' is not installed; falling back to baseline forecasting.")


ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = Path(os.environ.get("STOCKWISE_MODEL_DIR", ROOT / "ml" / "artifacts"))
ARTIFACT_PATH = MODEL_DIR / "indian_supermarket_xgb.joblib"
FEATURES = (
    "sku_code",
    "category_code",
    "price",
    "day_of_week",
    "doy_sin",
    "doy_cos",
    "lag_1",
    "lag_7",
    "lag_14",
    "lag_28",
    "rolling_7",
    "rolling_28",
)


def get_forecast_artifact_status() -> dict[str, Any]:
    missing_deps = [
        name
        for name, available in (
            ("joblib", joblib is not None),
            ("numpy", np is not None),
            ("xgboost", importlib.util.find_spec("xgboost") is not None),
        )
        if not available
    ]
    artifact_present = ARTIFACT_PATH.is_file()
    return {
        "ml_dependencies_available": not missing_deps,
        "missing_dependencies": missing_deps,
        "artifact_present": artifact_present,
        "artifact_path": str(ARTIFACT_PATH),
    }


def get_forecast_engine_status() -> dict[str, Any]:
    from ..config import get_settings

    requested = get_settings().forecast_engine.strip().lower()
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


@lru_cache(maxsize=1)
def load_model_bundle() -> dict | None:
    if joblib is None:
        _warn_once("bundle_joblib", "Skipping XGBoost forecast artifact load because 'joblib' is unavailable.")
        return None
    if not ARTIFACT_PATH.exists():
        _warn_once("bundle_missing", f"Forecast model artifact not found at {ARTIFACT_PATH}; falling back to baseline forecasting.")
        return None
    return joblib.load(ARTIFACT_PATH)


def feature_row(
    sku_code: int,
    category_code: int,
    price: float,
    target_date: date,
    history: list[float],
) -> Any | None:
    if np is None or len(history) < 28:
        return None
    angle = 2 * math.pi * (target_date.timetuple().tm_yday - 1) / 365.25
    return np.asarray(
        [[
            sku_code,
            category_code,
            price,
            target_date.weekday(),
            math.sin(angle),
            math.cos(angle),
            history[-1],
            history[-7],
            history[-14],
            history[-28],
            sum(history[-7:]) / 7,
            sum(history[-28:]) / 28,
        ]],
        dtype=np.float32,
    )


def predict_sku_day(
    bundle: dict,
    sku: str,
    category: str,
    price: float,
    target_date: date,
    history: list[float],
) -> float | None:
    sku_code = bundle["sku_codes"].get(sku)
    category_code = bundle["category_codes"].get(category)
    if sku_code is None or category_code is None:
        return None
    row = feature_row(sku_code, category_code, price, target_date, history)
    if row is None:
        return None
    prediction = float(bundle["model"].predict(row)[0])
    return max(0.0, prediction)
