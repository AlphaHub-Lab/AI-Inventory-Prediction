from datetime import date, timedelta
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.db import Base, TenantAwareSession, get_db
from app.dependencies import get_admin_db
from app.main import app
from app.models import AuthSession, Business, Category, Forecast, Product, Supplier, User
from app.security import hash_password



@pytest.fixture
def api_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=TenantAwareSession, expire_on_commit=False)
    db = session_factory()
    db.info["super_admin"] = True

    business = Business(id="api-test-business", name="API Test Business", owner_email="owner@example.test")
    category = Category(business_id=business.id, name="Grocery")
    supplier = Supplier(business_id=business.id, name="Test Supplier", lead_time_days=2, minimum_order_quantity=1)
    user = User(
        email="admin@inventory.example.com",
        full_name="Test Administrator",
        password_hash=hash_password("Admin123!"),
        role="admin",
        is_active=True,
    )
    db.add_all([business, category, supplier, user])
    db.flush()

    for index in range(30):
        product = Product(
            business_id=business.id,
            category_id=category.id,
            supplier_id=supplier.id,
            sku=f"SKU-{index + 1:04d}",
            name=f"Test Product {index + 1:02d}",
            price=10 + index,
            current_stock=0 if index == 0 else 20,
            reorder_point=10,
            safety_stock=2,
            status="active",
        )
        db.add(product)
        db.flush()
        db.add_all([
            Forecast(
                business_id=business.id,
                product_id=product.id,
                forecast_date=date.today() + timedelta(days=offset),
                predicted_quantity=1,
                model_name="test-baseline",
                model_version="v1",
                horizon_days=7,
            )
            for offset in range(1, 8)
        ])
    db.commit()

    def override_db():
        yield db

    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_admin_db] = override_db
    monkeypatch.setattr("app.main.engine", engine)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def login(client: TestClient) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"email": "admin@inventory.example.com", "password": "Admin123!"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_health_and_authentication(api_client):
    assert api_client.get("/health").json()["status"] == "ok"
    assert api_client.get("/api/products").status_code == 401
    headers = login(api_client)
    assert api_client.get("/api/auth/me", headers=headers).json()["role"] == "admin"


def test_dashboard_and_live_chat_tools(api_client):
    headers = login(api_client)
    dashboard = api_client.get("/api/dashboard", headers=headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["kpis"]["total_products"] >= 30
    chat = api_client.post("/api/chat", headers=headers, json={"message": "Which products are below their reorder point?", "business_id": "api-test-business"})
    assert chat.status_code == 200
    assert chat.json()["intent"] == "low_stock"
    assert chat.json()["tool_data"]["products"]


def test_forecast_and_reorder_explanation(api_client):
    headers = login(api_client)
    product = api_client.get("/api/products?page_size=1", headers=headers).json()["items"][0]
    forecasts = api_client.get(f"/api/forecasts?product_id={product['id']}&horizon_days=7", headers=headers)
    assert forecasts.status_code == 200
    assert len(forecasts.json()) == 7
    reply = api_client.post("/api/chat", headers=headers, json={"message": f"How much {product['name']} should I order next week?", "business_id": "api-test-business"})
    assert reply.status_code == 200
    assert reply.json()["intent"] == "reorder"
    assert "safety stock" in reply.json()["response"]
