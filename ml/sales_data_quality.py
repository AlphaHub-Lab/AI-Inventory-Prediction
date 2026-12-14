"""Validation and normalization for the daily SKU-level sales import format."""
from __future__ import annotations

import math

import pandas as pd


SALES_COLUMNS = {"date", "SKU", "quantity_sold", "selling_price", "promotion_flag", "holiday_flag"}
CATALOG_COLUMNS = {
    "Product_ID", "Product_Name", "Category", "Supplier", "Quantity_in_Stock",
    "Reorder_Level", "Selling_Price_INR",
}


def _flag(value, *, field: str, row_number: int) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {"true", "yes", "1"}:
        return True
    if normalized in {"false", "no", "0"}:
        return False
    raise ValueError(f"Sales row {row_number}: {field} must be a boolean or 0/1")


def prepare_daily_sales_dataset(sales: pd.DataFrame, catalog: pd.DataFrame):
    """Return normalized frames and a summary, raising on incomplete or unsafe input."""
    missing_sales = sorted(SALES_COLUMNS - set(sales.columns))
    missing_catalog = sorted(CATALOG_COLUMNS - set(catalog.columns))
    if missing_sales or missing_catalog:
        raise ValueError(f"Missing required columns: sales={missing_sales}; catalog={missing_catalog}")
    sales = sales.copy()
    catalog = catalog.copy()
    if sales.empty or catalog.empty:
        raise ValueError("Sales history and catalog must both contain at least one row")

    sales["date"] = pd.to_datetime(sales["date"], errors="coerce").dt.normalize()
    if sales["date"].isna().any():
        raise ValueError("Sales history contains blank or invalid dates")
    sales["SKU"] = sales["SKU"].fillna("").astype(str).str.strip()
    catalog["Product_ID"] = catalog["Product_ID"].fillna("").astype(str).str.strip()
    if (sales["SKU"] == "").any() or (catalog["Product_ID"] == "").any():
        raise ValueError("Sales SKU and catalog Product_ID values must be present")
    if catalog["Product_ID"].duplicated().any():
        duplicates = catalog.loc[catalog["Product_ID"].duplicated(), "Product_ID"].head(10).tolist()
        raise ValueError(f"Catalog contains duplicate Product_ID values: {duplicates}")
    if sales.duplicated(["date", "SKU"]).any():
        duplicates = sales.loc[sales.duplicated(["date", "SKU"], keep=False), ["date", "SKU"]].head(10)
        raise ValueError(f"Sales history contains duplicate SKU/date rows: {duplicates.to_dict('records')}")

    for frame, field in ((sales, "quantity_sold"), (sales, "selling_price"),
                         (catalog, "Quantity_in_Stock"), (catalog, "Reorder_Level"),
                         (catalog, "Selling_Price_INR")):
        frame[field] = pd.to_numeric(frame[field], errors="coerce")
        if frame[field].isna().any() or not frame[field].map(math.isfinite).all():
            raise ValueError(f"{field} contains missing or non-finite values")
    if (sales["quantity_sold"] < 0).any() or (sales["quantity_sold"] % 1 != 0).any():
        raise ValueError("quantity_sold must be a non-negative whole number; use explicit zero rows for no sales")
    if (sales["selling_price"] < 0).any() or (catalog["Selling_Price_INR"] < 0).any():
        raise ValueError("Selling prices cannot be negative")
    if ((catalog["Quantity_in_Stock"] < 0) | (catalog["Reorder_Level"] < 0)).any():
        raise ValueError("Catalog stock and reorder levels cannot be negative")
    for field in ("Product_Name", "Category", "Supplier"):
        if catalog[field].isna().any() or catalog[field].astype(str).str.strip().eq("").any():
            raise ValueError(f"Catalog {field} values cannot be blank")
    sales["promotion_flag"] = [
        _flag(value, field="promotion_flag", row_number=index + 2)
        for index, value in enumerate(sales["promotion_flag"])
    ]
    sales["holiday_flag"] = [
        _flag(value, field="holiday_flag", row_number=index + 2)
        for index, value in enumerate(sales["holiday_flag"])
    ]

    sales_skus, catalog_skus = set(sales["SKU"]), set(catalog["Product_ID"])
    if sales_skus != catalog_skus:
        raise ValueError(
            f"Sales/catalog SKU mismatch: missing sales={sorted(catalog_skus - sales_skus)[:10]}, "
            f"missing catalog={sorted(sales_skus - catalog_skus)[:10]}"
        )
    calendar = pd.date_range(sales["date"].min(), sales["date"].max(), freq="D")
    expected_rows = len(calendar) * len(catalog_skus)
    observed = sales.groupby("SKU")["date"].nunique()
    if len(sales) != expected_rows or not observed.eq(len(calendar)).all():
        short_skus = observed[observed != len(calendar)].head(10).to_dict()
        raise ValueError(
            f"Daily panel is incomplete: expected {expected_rows} SKU/day rows, found {len(sales)}; "
            f"SKU coverage examples={short_skus}. Include explicit zero-sale rows."
        )

    sales["quantity_sold"] = sales["quantity_sold"].astype("int64")
    sales["date"] = sales["date"].dt.date
    catalog["Quantity_in_Stock"] = catalog["Quantity_in_Stock"].astype("int64")
    catalog["Reorder_Level"] = catalog["Reorder_Level"].astype("int64")
    summary = {
        "sales_rows": int(len(sales)), "sku_count": int(len(catalog_skus)),
        "first_day": sales["date"].min().isoformat(), "last_day": sales["date"].max().isoformat(),
        "days_per_sku": len(calendar), "complete_daily_panel": True,
    }
    return sales, catalog, summary
