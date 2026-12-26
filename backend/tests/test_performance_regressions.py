"""Isolated functional regressions for batching and product responses."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import Base
from app.models import Business, Category, Product, Sale, Supplier
from app.routers.api import _import_sales_rows, _next_product_sku, product_data, what_if
from app.schemas import WhatIfRequest
from app.services.shared_receipts import serialize_receipt


def test_business_day_follows_india_calendar_at_utc_rollover():
    from datetime import datetime, timezone
    from app.dates import business_today

    assert business_today(datetime(2026, 1, 1, 20, tzinfo=timezone.utc)) == date(2026, 1, 2)


def test_history_can_skip_both_sections_without_querying():
    from app.services.reorder_service import build_shared_history

    result = build_shared_history(None, include_reorders=False, include_receipts=False)
    assert result["reorders"] == []
    assert result["receiving_history"] == []


def test_product_response_omits_weight_settings_for_standard_products():
    product = SimpleNamespace(
        id=1, sku="SKU", name="Rice", category_id=1,
        category=SimpleNamespace(name="Food", is_grocery=True),
        supplier_id="s", supplier=None, unit="unit", price=10,
        manufacturing_date=None, expiry_date=None, current_stock=2,
        minimum_stock=0, maximum_stock=10, reorder_point=2, safety_stock=0,
        target_service_level=.95, lead_time_days=3, status="active",
        is_weight_based=False, weight_unit="kg", default_weight_g=1000,
        weight_increment_g=500, minimum_weight_g=100, maximum_weight_g=10000,
        weight_stock_g=1000, created_at=None, updated_at=None,
    )
    result = product_data(product)
    assert all(result[key] is None for key in (
        "weight_unit", "default_weight_g", "weight_increment_g",
        "minimum_weight_g", "maximum_weight_g", "weight_stock_g",
    ))


def test_sales_import_is_atomic_and_reports_invalid_rows():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        business = Business(id="biz", name="Store", owner_email="owner@example.test")
        category = Category(name="Food", business_id="biz")
        supplier = Supplier(name="Supplier", business_id="biz")
        db.add_all([business, category, supplier])
        db.flush()
        product = Product(name="Rice", sku="RICE", business_id="biz",
                          category_id=category.id, supplier_id=supplier.id, price=10)
        db.add(product)
        db.commit()
        db.add_all([
            Product(name="A", sku="SKU-0019", business_id="biz", category_id=category.id, supplier_id=supplier.id, price=10),
            Product(name="B", sku="SKU-INVALID", business_id="biz", category_id=category.id, supplier_id=supplier.id, price=10),
        ])
        db.commit()
        assert _next_product_sku(db, "biz") == "SKU-0020"
        raw = (f"product_id,date,quantity_sold,unit_price\n"
               f"{product.id},{date.today()},2,10\ninvalid,{date.today()},1,10\n").encode()
        result = _import_sales_rows(raw, db, SimpleNamespace(id="actor"))
        assert result["inserted"] == 0
        assert result["total_errors"] == 1
        assert db.query(Sale).count() == 0
        valid = f"product_id,date,quantity_sold,unit_price\n{product.id},{date.today()},2,10\n".encode()
        assert _import_sales_rows(valid, db, SimpleNamespace(id="actor"))["inserted"] == 1
        assert db.query(Sale).one().business_id == "biz"
    engine.dispose()


def test_receipt_summary_does_not_access_items():
    class Receipt:
        id = 1
        file_name = "invoice"
        uploaded_by = "owner"
        supplier_id = None
        supplier_name_extracted = None
        invoice_number = None
        invoice_date = None
        processing_status = "review_required"
        subtotal = gst_amount = total_amount = ai_confidence = 0
        created_at = confirmed_at = confirmed_by = None
        raw_extraction_json = None

        @property
        def items(self):
            raise AssertionError("Summary must not load receipt items")

    assert serialize_receipt(Receipt(), include_items=False)["items"] == []


def test_promotion_increases_simulated_demand(monkeypatch):
    monkeypatch.setattr("app.routers.api._forecast_sum_readonly", lambda *_: 100)
    product = SimpleNamespace(name="Rice", lead_time_days=3, current_stock=10,
                              safety_stock=0, expiry_date=None, price=10)
    db = SimpleNamespace(get=lambda *_: product)
    normal = what_if(WhatIfRequest(product_id=1), db, None)
    promo = what_if(WhatIfRequest(product_id=1, promotion=True), db, None)
    assert promo["forecast_demand_during_lead_time"] > normal["forecast_demand_during_lead_time"]



def test_dashboard_aggregates_match_product_and_sales_totals():
    from datetime import timedelta
    from app.models import Forecast
    from app.routers.api import admin_dashboard, dashboard

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        business = Business(id="biz", name="Store", owner_email="owner@example.test")
        category = Category(name="Food", business_id="biz")
        supplier = Supplier(name="Supplier", business_id="biz")
        db.add_all([business, category, supplier])
        db.flush()
        product = Product(name="Rice", sku="RICE", business_id="biz",
                          category_id=category.id, supplier_id=supplier.id,
                          price=10, current_stock=2, reorder_point=20, status="active")
        db.add(product)
        db.flush()
        db.add(Sale(business_id="biz", product_id=product.id, date=date.today(),
                    quantity_sold=8, unit_price=10, revenue=80))
        db.add(Forecast(business_id="biz", product_id=product.id,
                        forecast_date=date.today() + timedelta(days=1),
                        predicted_quantity=12, model_name="baseline", horizon_days=7))
        db.commit()
        result = dashboard(date.today(), date.today(), category.id, db, None)
        assert result["kpis"]["total_products"] == 1
        assert result["kpis"]["low_stock_products"] == 1
        assert result["kpis"]["inventory_value"] == 20
        assert result["kpis"]["revenue"] == 80
        assert result["kpis"]["expected_demand"] == 12
        admin = admin_dashboard(date.today(), date.today(), "biz", "Food", db, None)
        assert admin["kpis"]["products"] == 1
        assert admin["kpis"]["low_stock"] == 1
        assert admin["kpis"]["inventory_value"] == 20
        assert admin["kpis"]["revenue"] == 80
    engine.dispose()
