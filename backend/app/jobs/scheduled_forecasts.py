"""Generate and persist forecasts for every active business on a daily schedule."""
import argparse
from datetime import datetime, timedelta, timezone
import logging
import os
import time as time_module
from zoneinfo import ZoneInfo

from app.database_manager import get_admin_session, get_local_session
from app.models import Business, Product
from app.services.forecasting import forecast_product
from app.services.forecast_monitoring import summarize_forecast_accuracy

logger = logging.getLogger("scheduled_forecasts")


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value if value else default


def run_forecasts(horizon_days: int = 14) -> dict[str, int]:
    admin_db = get_admin_session()
    # This service account intentionally enumerates active businesses. Set the
    # database context so that tenant RLS permits this global registry query
    # while remaining enabled for per-business forecast sessions below.
    admin_db.info["super_admin"] = True
    totals = {"businesses": 0, "products": 0, "forecast_rows": 0, "monitoring_alerts": 0, "errors": 0}
    try:
        businesses = admin_db.query(Business).filter(Business.is_active.is_(True)).all()
        for business in businesses:
            local_db = None
            try:
                database_name = business.local_database_name or f"local_business_{business.id}"
                # Deployment migrations belong to the backend release/startup
                # path. A scheduled inference run must not attempt to heal or
                # alter a tenant schema as a side effect of opening a session.
                local_db = get_local_session(database_name, ensure_schema=False)
                local_db.info["business_id"] = business.id
                products = local_db.query(Product).filter(
                    Product.status == "active",
                    Product.business_id == business.id,
                ).all()
                totals["businesses"] += 1
                for product in products:
                    try:
                        with local_db.begin_nested():
                            count = len(forecast_product(local_db, product, horizon_days=horizon_days, persist=True, commit=False))
                        totals["forecast_rows"] += count
                        totals["products"] += 1
                    except Exception:
                        totals["errors"] += 1
                        logger.exception("Forecast failed for business %s product %s", business.id, product.id)
                local_db.commit()
                try:
                    monitoring = summarize_forecast_accuracy(
                        local_db,
                        min_samples=int(_env_str("FORECAST_MONITOR_MIN_SAMPLES", "20")),
                        max_wape_pct=float(_env_str("FORECAST_MONITOR_MAX_WAPE_PCT", "80")),
                    )
                    alert_count = sum(model["status"] == "alert" for model in monitoring["models"])
                    totals["monitoring_alerts"] += alert_count
                    logger.info(
                        "Forecast accuracy monitor for business %s: window=%s..%s alerts=%d models=%s",
                        business.id,
                        monitoring["window_start"],
                        monitoring["window_end"],
                        alert_count,
                        monitoring["models"],
                    )
                except Exception:
                    totals["errors"] += 1
                    local_db.rollback()
                    logger.exception("Forecast monitoring failed for business %s", business.id)
            except Exception:
                totals["errors"] += 1
                logger.exception("Forecast job failed for business %s", business.id)
            finally:
                if local_db is not None:
                    local_db.close()
    finally:
        admin_db.close()
    logger.info("Scheduled forecast run finished: %s", totals)
    return totals


def seconds_until_next_run(now: datetime, run_hour: int) -> float:
    zone = now.tzinfo or timezone.utc
    now_local = now.astimezone(zone)
    now_utc = now_local.astimezone(timezone.utc)
    target_date = now_local.date()
    target_local = datetime(target_date.year, target_date.month, target_date.day, run_hour, 0, tzinfo=zone)
    target_utc = target_local.astimezone(timezone.utc)
    if target_utc <= now_utc:
        next_date = target_date + timedelta(days=1)
        target_local = datetime(next_date.year, next_date.month, next_date.day, run_hour, 0, tzinfo=zone)
        target_utc = target_local.astimezone(timezone.utc)
    return max(0.0, (target_utc - now_utc).total_seconds())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run immediately and exit")
    args = parser.parse_args()
    horizon_days = int(_env_str("FORECAST_HORIZON_DAYS", "14"))
    if not 1 <= horizon_days <= 90:
        raise ValueError("FORECAST_HORIZON_DAYS must be between 1 and 90")
    if args.once:
        totals = run_forecasts(horizon_days)
        if totals["errors"] > 0:
            raise SystemExit(1)
        return

    zone = ZoneInfo(_env_str("FORECAST_SCHEDULE_TIMEZONE", "Asia/Kolkata"))
    run_hour = int(_env_str("FORECAST_SCHEDULE_HOUR", "2"))
    if not 0 <= run_hour <= 23:
        raise ValueError("FORECAST_SCHEDULE_HOUR must be between 0 and 23")
    logger.info("Daily forecast schedule: %02d:00 %s", run_hour, zone.key)
    while True:
        now = datetime.now(zone)
        delay = seconds_until_next_run(now, run_hour)
        logger.info("Next forecast run in %.0f seconds", delay)
        # Short sleeps let container stop signals be handled promptly.
        deadline = time_module.monotonic() + delay
        while time_module.monotonic() < deadline:
            time_module.sleep(min(60, deadline - time_module.monotonic()))
        try:
            run_forecasts(horizon_days)
        except Exception:
            logger.exception("Unhandled error during scheduled forecast run; will retry next cycle.")


if __name__ == "__main__":
    logging.basicConfig(level=_env_str("LOG_LEVEL", "INFO"))
    main()
