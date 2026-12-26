from datetime import date, timedelta
from pathlib import Path
import sys

import pytest
from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import Base, TenantAwareSession
from app.models import (Business, Category, Forecast, InventoryTransaction, Product,
                        PurchaseOrder, PurchaseOrderItem, Sale, Supplier)
from app.routers.api import daily_sales, sales_data_quality
from app.services.forecasting import (_chronos_product_forecast, _timesfm_product_forecast,
                                     average_daily_sales, forecast_product)
from app.services.forecast_monitoring import summarize_forecast_accuracy
from app.services.inventory_movements import record_inventory_movement
from app.services.operations import build_reorder


@pytest.fixture
def data_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with TenantAwareSession(bind=engine) as db:
        db.info["super_admin"] = True
        business_a = Business(id="business-a", name="Business A", owner_email="a@example.test")
        business_b = Business(id="business-b", name="Business B", owner_email="b@example.test")
        db.add_all([business_a, business_b])
        db.flush()
        category_a = Category(business_id=business_a.id, name="Category A")
        category_b = Category(business_id=business_b.id, name="Category B")
        supplier_a = Supplier(business_id=business_a.id, name="Supplier A")
        supplier_b = Supplier(business_id=business_b.id, name="Supplier B")
        db.add_all([category_a, category_b, supplier_a, supplier_b])
        db.flush()
        product_a = Product(
            business_id=business_a.id, sku="SKU-A", name="Product A", category_id=category_a.id,
            supplier_id=supplier_a.id, price=10, current_stock=5,
        )
        product_b = Product(
            business_id=business_b.id, sku="SKU-B", name="Product B", category_id=category_b.id,
            supplier_id=supplier_b.id, price=10, current_stock=5,
        )
        db.add_all([product_a, product_b])
        db.flush()
        db.add_all([
            Sale(business_id=business_a.id, date=date(2026, 1, 1), product_id=product_a.id,
                 quantity_sold=2, unit_price=10, discount=0, revenue=20, data_source="manual"),
            Sale(business_id=business_a.id, date=date(2026, 1, 1), product_id=product_a.id,
                 quantity_sold=3, unit_price=10, discount=0, revenue=30, data_source="manual"),
            Sale(business_id=business_b.id, date=date(2026, 1, 1), product_id=product_b.id,
                 quantity_sold=9, unit_price=10, discount=0, revenue=90, data_source="manual"),
        ])
        db.commit()
        db.info.pop("super_admin")
        db.info["business_id"] = business_a.id
        db.info["product_a_id"] = product_a.id
        db.info["business_a_id"] = business_a.id
        yield db
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_inventory_movement_keeps_balances_and_delta_consistent(data_session):
    product = data_session.get(Product, data_session.info["product_a_id"])
    product.current_stock = 3
    movement = record_inventory_movement(
        data_session, product, transaction_type="sale", quantity_before=5, quantity_after=3,
        source="checkout", reference_id="INV-1",
    )
    data_session.commit()

    stored = data_session.get(InventoryTransaction, movement.id)
    assert (stored.stock_before, stored.stock_after, stored.quantity_delta) == (5, 3, -2)
    assert stored.source == "checkout"
    assert stored.reference_id == "INV-1"


def test_inventory_movement_rejects_one_sided_snapshot():
    with pytest.raises(ValueError, match="provided as a pair"):
        record_inventory_movement(
            None, Product(id=1, business_id="business-a", sku="SKU-A", name="Product A",
                          category_id=1, supplier_id="supplier-a", price=10, current_stock=0),
            transaction_type="adjustment", quantity_before=2,
        )


def test_daily_sales_aggregates_transactions_and_is_tenant_scoped(data_session):
    result = daily_sales(product_id=data_session.info["product_a_id"], page=1, page_size=100,
                         db=data_session, _=None)

    assert result["total"] == 1
    assert result["items"][0]["quantity_sold"] == 5
    assert result["items"][0]["revenue"] == 50
    assert result["items"][0]["data_source"] == "manual"
    assert result["items"][0]["available_stock"] is None


def test_sales_data_quality_reports_source_and_movement_coverage(data_session):
    product = data_session.get(Product, data_session.info["product_a_id"])
    record_inventory_movement(
        data_session, product, transaction_type="opening_balance", quantity_before=0,
        quantity_after=5, source="product_create",
    )
    data_session.commit()

    report = sales_data_quality(db=data_session, _=None)

    assert report["sales"]["rows"] == 2
    assert report["sales"]["rows_by_source"] == {"manual": 2}
    assert report["products"]["rows"] == 1
    assert report["inventory_movements"] == {"rows": 1, "rows_without_balance_snapshots": 0}


def test_forecast_monitoring_compares_completed_dates_and_is_tenant_scoped(data_session):
    today = date.today()
    business_a = data_session.info["business_a_id"]
    product_a = data_session.info["product_a_id"]
    data_session.info["super_admin"] = True
    product_b = data_session.query(Product).filter(Product.business_id == "business-b").first()
    data_session.add_all([
        Forecast(business_id=business_a, product_id=product_a, forecast_date=today - timedelta(days=1),
                 predicted_quantity=3, model_name="test-model", model_version="v1", horizon_days=7),
        Forecast(business_id=business_a, product_id=product_a, forecast_date=today - timedelta(days=2),
                 predicted_quantity=0, model_name="test-model", model_version="v1", horizon_days=7),
        Forecast(business_id="business-b", product_id=product_b.id, forecast_date=today - timedelta(days=1),
                 predicted_quantity=100, model_name="test-model", model_version="v1", horizon_days=7),
        Sale(business_id=business_a, date=today - timedelta(days=1), product_id=product_a,
             quantity_sold=2, unit_price=10, discount=0, revenue=20, data_source="manual"),
        Sale(business_id="business-b", date=today - timedelta(days=1), product_id=product_b.id,
             quantity_sold=50, unit_price=10, discount=0, revenue=500, data_source="manual"),
    ])
    data_session.commit()
    data_session.info.pop("super_admin")
    data_session.info["business_id"] = business_a

    report = summarize_forecast_accuracy(data_session, days=7, min_samples=1, max_wape_pct=80)

    assert len(report["models"]) == 1
    assert report["models"][0]["sample_count"] == 1
    assert report["models"][0]["missing_sales_days"] == 1
    assert report["models"][0]["mae"] == 1.0
    assert report["models"][0]["wape_pct"] == 50.0
    assert report["models"][0]["status"] == "healthy"


def test_chronos_forecast_uses_median_and_exact_horizon(monkeypatch):
    import pandas as pd
    import app.services.forecasting as forecasting

    today = date.today()
    history = [(today - timedelta(days=offset), 4) for offset in range(28, 0, -1)]

    class Query:
        def filter(self, *_):
            return self

        def group_by(self, *_):
            return self

        def order_by(self, *_):
            return self

        def all(self):
            return history

    class FakePipeline:
        def predict_df(self, context, prediction_length, **kwargs):
            assert len(context) == 28
            assert prediction_length == 4  # one gap day plus the requested horizon
            return pd.DataFrame({
                "timestamp": pd.date_range(today + timedelta(days=1), periods=prediction_length),
                "0.1": [2.0] * prediction_length,
                "0.5": [5.0] * prediction_length,
                "0.9": [9.0] * prediction_length,
            })

    class FakeProduct:
        id = 1

    class FakeDB:
        def query(self, *_):
            return Query()

    monkeypatch.setattr(forecasting, "_load_chronos2_pipeline", lambda: FakePipeline())
    result = _chronos_product_forecast(FakeDB(), FakeProduct(), 3)

    assert result[1:] == ("chronos2_zero_shot", "amazon/chronos-2")
    assert result[0] == [
        (today + timedelta(days=1), 5.0),
        (today + timedelta(days=2), 5.0),
        (today + timedelta(days=3), 5.0),
    ]


def test_timesfm_forecast_uses_point_forecast_and_exact_horizon(monkeypatch):
    import numpy as np
    import app.services.forecasting as forecasting

    today = date.today()
    history = [(today - timedelta(days=offset), 4) for offset in range(28, 0, -1)]

    class Query:
        def filter(self, *_):
            return self

        def group_by(self, *_):
            return self

        def order_by(self, *_):
            return self

        def all(self):
            return history

    class FakeModel:
        def forecast(self, horizon, inputs):
            assert horizon == 4  # one gap day plus the requested horizon
            assert len(inputs[0]) == 28
            return np.asarray([[1.0, 5.0, 6.0, 7.0]]), np.empty((1, 4, 10))

    class FakeProduct:
        id = 1

    class FakeDB:
        def query(self, *_):
            return Query()

    monkeypatch.setattr(forecasting, "_load_timesfm25_model", lambda: FakeModel())
    result = _timesfm_product_forecast(FakeDB(), FakeProduct(), 3)

    assert result[1:] == ("timesfm25_zero_shot", "google/timesfm-2.5-200m-pytorch")
    assert result[0] == [
        (today + timedelta(days=1), 5.0),
        (today + timedelta(days=2), 6.0),
        (today + timedelta(days=3), 7.0),
    ]


def test_reorder_includes_incoming_stock_supplier_moq_and_conflict_warning(data_session, monkeypatch):
    import app.services.operations as operations

    product = data_session.get(Product, data_session.info["product_a_id"])
    supplier = data_session.get(Supplier, product.supplier_id)
    product.current_stock = 5
    product.safety_stock = 7
    product.maximum_stock = 14
    supplier.minimum_order_quantity = 8
    po = PurchaseOrder(business_id=product.business_id, supplier_id=supplier.id, status="ordered")
    data_session.add(po)
    data_session.flush()
    data_session.add(PurchaseOrderItem(
        business_id=product.business_id, purchase_order_id=po.id,
        product_id=product.id, quantity=6, unit_price=10,
    ))
    data_session.commit()
    monkeypatch.setattr(operations, "forecast_sum", lambda *_, **__: 10)

    result = build_reorder(data_session, product)

    assert result.recommended_quantity == 8
    assert "incoming approved/ordered/partially-received quantity is 6" in result.explanation
    assert "configured safety-stock fallback (7)" in result.explanation
    assert "minimum order quantity 8 exceeds remaining capacity to maximum stock (3)" in result.explanation


def test_reorder_uses_service_level_safety_stock_only_with_complete_calendar(data_session, monkeypatch):
    import app.services.operations as operations

    product = data_session.get(Product, data_session.info["product_a_id"])
    product.safety_stock = 0
    product.target_service_level = 0.99
    start = date.today() - timedelta(days=89)
    for index in range(90):
        quantity = 0 if index % 2 == 0 else 8
        data_session.add(Sale(
            business_id=product.business_id, date=start + timedelta(days=index),
            product_id=product.id, quantity_sold=quantity, unit_price=10,
            discount=0, revenue=quantity * 10, data_source="test",
        ))
    data_session.commit()
    monkeypatch.setattr(operations, "forecast_sum", lambda *_, **__: 10)

    result = build_reorder(data_session, product)

    assert "computed from 90 complete dated sales days" in result.explanation
    assert "99.0% target service level" in result.explanation


def test_seven_days_of_sales_supports_full_fourteen_day_cold_start_forecast(data_session, monkeypatch):
    db = data_session
    product = db.get(Product, db.info["product_a_id"])
    today = date.today()
    db.add_all([
        Sale(
            business_id=product.business_id,
            date=today - timedelta(days=offset),
            product_id=product.id,
            quantity_sold=2,
            unit_price=10,
            discount=0,
            revenue=20,
            data_source="test",
        )
        for offset in range(7)
    ])
    db.commit()
    monkeypatch.setattr("app.services.forecasting.load_model_bundle", lambda: None)

    assert average_daily_sales(db, product.id) == 2
    forecasts = forecast_product(db, product, horizon_days=14)

    assert len(forecasts) == 14
    assert all(row.model_name == "seasonal_baseline" and row.horizon_days == 14 for row in forecasts)
    assert [row.predicted_quantity for row in forecasts] == [
        round(2 * (1.12 if row.forecast_date.weekday() in (5, 6) else 0.96), 2)
        for row in forecasts
    ]
