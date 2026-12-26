"""Calendar dates used for the store's daily inventory and forecasts."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

STORE_TIMEZONE = ZoneInfo("Asia/Kolkata")


def business_today(now: datetime | None = None) -> date:
    if now is not None and now.tzinfo is None:
        raise ValueError("An explicit time must include its timezone")
    return (now or datetime.now(STORE_TIMEZONE)).astimezone(STORE_TIMEZONE).date()
