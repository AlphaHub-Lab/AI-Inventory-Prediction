from datetime import date, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.db import Base, TenantAwareSession, get_db
from app.dependencies import get_admin_db, get_current_user
from app.main import app
from app.models import Business, Category, Forecast, Product, Sale, Supplier


def test_forecast_monitoring_api_returns_tenant_scoped_accuracy():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=TenantAwareSession, expire_on_commit=False)
    db = session_factory()
    db.info["super_admin"] = True
    business = Business(id="monitoring-business", name="Monitoring Business", owner_email="owner@example.test")
    db.add(business)
    db.flush()
    category = Category(business_id=business.id, name="Test Category")
    supplier = Supplier(business_id=business.id, name="Test Supplier")
    db.add_all([category, supplier])
    db.flush()
    product = Product(
        business_id=business.id, category_id=category.id, supplier_id=supplier.id, sku="SKU-MONITOR",
        name="Monitor Product", price=10, current_stock=5,
    )
    db.add(product)
    db.flush()
    yesterday = date.today() - timedelta(days=1)
    db.add(Forecast(
        business_id=business.id, product_id=product.id, forecast_date=yesterday,
        predicted_quantity=3, model_name="api-test-model", model_version="v1", horizon_days=7,
    ))
    db.add(Sale(
        business_id=business.id, product_id=product.id, date=yesterday,
        quantity_sold=2, unit_price=10, discount=0, revenue=20, data_source="manual",
    ))
    db.commit()
    db.info.pop("super_admin")
    db.info["business_id"] = business.id

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_admin_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="test-admin", role="admin", business_id=None,
    )
    try:
        response = TestClient(app).get(
            "/api/models/monitoring?days=7&min_samples=1&max_wape_pct=80"
        )
    finally:
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()

    assert response.status_code == 200
    result = response.json()
    assert len(result["models"]) == 1
    assert result["models"][0]["model_name"] == "api-test-model"
    assert result["models"][0]["sample_count"] == 1
    assert result["models"][0]["wape_pct"] == 50.0
