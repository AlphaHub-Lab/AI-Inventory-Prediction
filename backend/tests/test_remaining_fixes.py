"""Regression tests for latency, event-loop, security, bug, and observability fixes."""
from __future__ import annotations

import ast
import asyncio
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

BACKEND = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.db import Base, TenantAwareSession, get_db
from app.dependencies import get_admin_db
from app.main import SecurityAndCSRFMiddleware, app
from app.models import (
    AuditLog,
    Business,
    Category,
    ChatbotConversation,
    ChatbotMessage,
    Forecast,
    InventoryBatch,
    Product,
    ReorderBasketItem,
    Supplier,
    User,
)
from app.routers import admin_management_router, api as api_router
from app.schemas import WhatIfRequest
from app.security import create_token, hash_password
from app.services import chatbot, shared_receipts
from app.services.reorder_service import export_shared_reorder_csv


@pytest.fixture
def isolated_env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=TenantAwareSession, expire_on_commit=False)

    seed = session_factory()
    seed.info["super_admin"] = True
    biz_a = Business(
        id="biz-a",
        name="Store A",
        business_type="grocery",
        owner_email="owner-a@example.com",
        is_active=True,
    )
    biz_b = Business(
        id="biz-b",
        name="Store B",
        business_type="grocery",
        owner_email="owner-b@example.com",
        is_active=True,
    )
    admin = User(
        email="admin@example.com",
        full_name="Admin User",
        password_hash=hash_password("AdminPass123!"),
        role="admin",
        business_id=None,
        is_active=True,
    )
    owner_a = User(
        email="owner-a@example.com",
        full_name="Owner A",
        password_hash=hash_password("OwnerPass123!"),
        role="business_owner",
        business_id="biz-a",
        is_active=True,
    )
    cat_a = Category(business_id="biz-a", name="Dry Goods", is_grocery=False)
    sup_a = Supplier(business_id="biz-a", name="Alpha Supplier", lead_time_days=3)
    seed.add_all([biz_a, biz_b, admin, owner_a, cat_a, sup_a])
    seed.flush()

    prod_a = Product(
        business_id="biz-a",
        category_id=cat_a.id,
        supplier_id=sup_a.id,
        sku="SKU-A1",
        barcode="8900000000011",
        name="Basmati Rice",
        price=120.0,
        purchase_price=90.0,
        current_stock=50,
        minimum_stock=5,
        maximum_stock=200,
        reorder_point=20,
        safety_stock=5,
        lead_time_days=3,
        is_weight_based=False,
        status="active",
    )
    prod_archived = Product(
        business_id="biz-a",
        category_id=cat_a.id,
        supplier_id=sup_a.id,
        sku="SKU-A-ARCH",
        name="Archived Grain",
        price=50.0,
        current_stock=99,
        reorder_point=10,
        status="archived",
    )
    seed.add_all([prod_a, prod_archived])
    seed.commit()

    ids = {
        "biz_a": biz_a.id,
        "biz_b": biz_b.id,
        "admin_id": admin.id,
        "owner_a_id": owner_a.id,
        "cat_a": cat_a.id,
        "sup_a": sup_a.id,
        "prod_a": prod_a.id,
    }
    seed.close()

    def override_get_db():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr("app.db.SessionLocal", session_factory)
    monkeypatch.setattr("app.main.engine", engine)
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_admin_db] = override_get_db
    try:
        yield TestClient(app), session_factory, ids
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        Base.metadata.drop_all(engine)
        engine.dispose()


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_main_lazy_imports_alembic_and_uses_pure_asgi_middleware():
    source = (BACKEND / "app" / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    top_level_imports = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level_imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level_imports.add(node.module)
    assert "alembic" not in top_level_imports
    assert "alembic.config" not in top_level_imports
    assert any(m.cls is SecurityAndCSRFMiddleware for m in app.user_middleware)


def test_timing_headers_and_pure_asgi_csrf(isolated_env, monkeypatch):
    client, _, _ = isolated_env
    monkeypatch.setattr("app.db.reset_db_stats", lambda: None, raising=False)
    monkeypatch.setattr("app.db.get_db_stats", lambda: {"count": 2, "total_ms": 4.5}, raising=False)

    res = client.get("/ping")
    assert res.status_code == 200
    assert float(res.headers["X-Process-Time-Ms"]) >= 0.0
    assert "app;dur=" in res.headers["Server-Timing"]
    assert 'db;dur=4.5;desc="2q"' in res.headers["Server-Timing"]
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"

    # Cookie-authenticated mutating request with untrusted Origin must be rejected by pure ASGI CSRF
    client.cookies.set("access_token", "fake-cookie-value")
    blocked = client.post("/api/products", headers={"Origin": "https://evil.example"}, json={})
    assert blocked.status_code == 403
    assert blocked.json()["error"]["status"] == 403
    assert "X-Process-Time-Ms" in blocked.headers
    assert "Server-Timing" in blocked.headers
    client.cookies.clear()


def test_non_weight_product_put_returns_200_and_null_weight_fields(isolated_env):
    client, _, ids = isolated_env
    headers = _login(client, "owner-a@example.com", "OwnerPass123!")
    res = client.put(
        f"/api/products/{ids['prod_a']}",
        headers=headers,
        json={
            "name": "Basmati Rice Premium",
            "sku": "SKU-A1",
            "category_id": ids["cat_a"],
            "supplier_id": ids["sup_a"],
            "unit": "bag",
            "price": 135.0,
            "current_stock": 50,
            "minimum_stock": 5,
            "maximum_stock": 200,
            "reorder_point": 20,
            "safety_stock": 5,
            "lead_time_days": 3,
            "status": "active",
            "is_weight_based": False,
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    for field in (
        "weight_unit",
        "default_weight_g",
        "weight_increment_g",
        "minimum_weight_g",
        "maximum_weight_g",
        "weight_stock_g",
    ):
        assert body[field] is None


def test_what_if_calls_forecast_product_once_and_applies_15pct_promo(monkeypatch):
    calls: list[int] = []

    def fake_forecast(_db, _product, horizon_days, persist=False):
        calls.append(horizon_days)
        return [
            SimpleNamespace(predicted_quantity=10.0)
            for _ in range(horizon_days)
        ]

    monkeypatch.setattr(api_router, "forecast_product", fake_forecast)
    product = SimpleNamespace(
        name="Rice",
        lead_time_days=3,
        current_stock=5,
        safety_stock=0,
        expiry_date=date.today() + timedelta(days=20),
        price=100.0,
    )
    db = SimpleNamespace(get=lambda *_: product)

    base = api_router.what_if(WhatIfRequest(product_id=1, promotion=False), db, None)
    assert calls == [20]  # single call covering max(lead_time=3, shelf_span=20)
    calls.clear()
    promo = api_router.what_if(WhatIfRequest(product_id=1, promotion=True), db, None)
    assert calls == [20]
    assert base["forecast_demand_during_lead_time"] == 30
    assert promo["forecast_demand_during_lead_time"] == round(30 * 1.15)


def test_system_info_returns_version_2_and_is_production(isolated_env, monkeypatch):
    client, _, _ = isolated_env
    headers = _login(client, "admin@example.com", "AdminPass123!")
    res = client.get("/api/system/info", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["version"] == "2.0.0"
    assert isinstance(body["is_production"], bool)


def test_chatbot_active_inventory_and_consistent_low_stock(isolated_env):
    _, session_factory, ids = isolated_env
    db = session_factory()
    db.info["business_id"] = ids["biz_a"]
    try:
        inv_text, inv_data = chatbot.tool_inventory(db, "how many products are in stock?")
        assert inv_data["product_count"] == 1
        assert "1 active product records" in inv_text

        # Stock is 50/20 -> not low stock; add item with stock 10/20 (50%, still >= 20% threshold!)
        mid_prod = Product(
            business_id=ids["biz_a"],
            category_id=ids["cat_a"],
            supplier_id=ids["sup_a"],
            sku="SKU-MID",
            name="Mid Stock Item",
            price=20.0,
            current_stock=10,
            reorder_point=20,
            is_weight_based=False,
            status="active",
        )
        db.add(mid_prod)
        db.commit()

        low_text, low_data = chatbot.tool_low_stock(db)
        assert low_data["products"] == []
        assert "No active products" in low_text

        # Now add a truly low-stock item (3/20 = 15% < 20%)
        crit_prod = Product(
            business_id=ids["biz_a"],
            category_id=ids["cat_a"],
            supplier_id=ids["sup_a"],
            sku="SKU-CRIT",
            name="Critical Salt",
            price=10.0,
            current_stock=3,
            reorder_point=20,
            is_weight_based=False,
            status="active",
        )
        db.add(crit_prod)
        db.commit()

        low_text2, low_data2 = chatbot.tool_low_stock(db)
        assert low_data2["products"] == [crit_prod.id]
        assert "Critical Salt" in low_text2
    finally:
        db.close()


def test_chatbot_reuses_persistent_http_client():
    c1 = chatbot._get_http_client()
    c2 = chatbot._get_http_client()
    assert c1 is c2
    asyncio.run(chatbot.close_http_client())
    assert c1.is_closed


def test_admin_seed_data_commits_audit_log(isolated_env, monkeypatch):
    client, session_factory, _ = isolated_env
    headers = _login(client, "admin@example.com", "AdminPass123!")
    monkeypatch.setattr("app.routers.api.is_production_env", lambda *_: False)
    monkeypatch.setattr("app.seed.seed_demo_data", lambda _db: {"seeded": True})

    res = client.post("/api/admin/seed", headers=headers)
    assert res.status_code == 200, res.text

    check_db = session_factory()
    check_db.info["super_admin"] = True
    try:
        log = check_db.query(AuditLog).filter_by(action="seed_test_data").first()
        assert log is not None
    finally:
        check_db.close()


def test_export_shared_reorder_csv_orders_batches_by_received_date_and_created_at(isolated_env):
    _, session_factory, ids = isolated_env
    db = session_factory()
    db.info["business_id"] = ids["biz_a"]
    try:
        older = InventoryBatch(
            id="ffffffff-ffff-4fff-8fff-ffffffffffff",  # lexicographically highest UUID!
            business_id=ids["biz_a"],
            product_id=ids["prod_a"],
            lot_number="LOT-OLDER",
            quantity=10,
            received_date=date(2025, 1, 1),
            created_at=datetime(2025, 1, 1, 8, 0, 0),
        )
        newer = InventoryBatch(
            id="00000000-0000-4000-8000-000000000001",  # lexicographically lowest UUID!
            business_id=ids["biz_a"],
            product_id=ids["prod_a"],
            lot_number="LOT-NEWER",
            quantity=10,
            received_date=date(2026, 2, 1),
            created_at=datetime(2026, 2, 1, 12, 0, 0),
        )
        basket = ReorderBasketItem(
            business_id=ids["biz_a"],
            product_id=ids["prod_a"],
            supplier_id=ids["sup_a"],
            product_name="Basmati Rice",
            sku="SKU-A1",
            unit="unit",
            suggested_quantity=10,
            selected_quantity=10,
            purchase_price=90.0,
            status="pending",
        )
        db.add_all([older, newer, basket])
        db.commit()

        user = SimpleNamespace(business_type_val="grocery")
        csv_text, _ = export_shared_reorder_csv(db, user=user)
        assert "LOT-NEWER" in csv_text
        assert "LOT-OLDER" not in csv_text
    finally:
        db.close()


def test_admin_chat_blocks_cross_tenant_conversation_id(isolated_env, monkeypatch):
    client, session_factory, ids = isolated_env
    headers = _login(client, "admin@example.com", "AdminPass123!")

    seed = session_factory()
    seed.info["super_admin"] = True
    conv_a = ChatbotConversation(business_id=ids["biz_a"], user_id=ids["admin_id"], title="Biz A thread")
    seed.add(conv_a)
    seed.commit()
    conv_a_id = conv_a.id
    seed.close()

    async def fake_answer(_db, _msg):
        return "ok", "inventory_status", {}, []

    monkeypatch.setattr(api_router, "chatbot_answer", fake_answer)
    res = client.post(
        "/api/chat",
        headers=headers,
        json={"business_id": ids["biz_b"], "conversation_id": conv_a_id, "message": "hello"},
    )
    assert res.status_code == 404, res.text

    check = session_factory()
    check.info["super_admin"] = True
    try:
        assert check.query(ChatbotMessage).filter_by(conversation_id=conv_a_id).count() == 0
    finally:
        check.close()


def test_refresh_token_does_not_swallow_unexpected_db_errors(isolated_env, monkeypatch):
    client, _, _ = isolated_env
    token = create_token("owner-a@example.com", "business_owner", "sid-123", token_type="refresh")

    def explode(*_args, **_kwargs):
        raise RuntimeError("boom db failure")

    monkeypatch.setattr(api_router, "decode_token", explode)
    with pytest.raises(RuntimeError, match="boom db failure"):
        api_router.refresh_token(
            request=SimpleNamespace(cookies={}),
            response=SimpleNamespace(),
            body=SimpleNamespace(refresh_token=token),
            db=SimpleNamespace(rollback=lambda: None),
        )


def test_match_shared_products_skips_opening_master_db_on_local_exact_match(isolated_env):
    _, session_factory, ids = isolated_env
    db = session_factory()
    db.info["business_id"] = ids["biz_a"]
    opened = {"count": 0}

    def fail_if_opened():
        opened["count"] += 1
        raise AssertionError("master_db_factory must not be called for local exact matches")

    try:
        items = [
            {"raw_product_name": "Wrong OCR Name", "barcode": "8900000000011", "quantity": 5},
            {"raw_product_name": "Another OCR Name", "sku": "sku-a1", "quantity": 3},
        ]
        matched = shared_receipts.match_shared_products(items, db, master_db_factory=fail_if_opened)
        assert opened["count"] == 0
        assert all(m["matched_product_id"] == ids["prod_a"] for m in matched)
        assert all(m["match_source"] == "local" for m in matched)
    finally:
        db.close()


def test_smoke_deploy_cli_help():
    script = REPO_ROOT / "scripts" / "smoke_deploy.py"
    proc = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    assert "--frontend" in proc.stdout
    assert "--backend" in proc.stdout


def test_admin_catalog_summary_circuit_breaker(monkeypatch):
    from app import database_manager as real_dm

    monkeypatch.setattr(admin_management_router, "_CATALOG_SUMMARY_CACHE", {"timestamp": 0.0, "data": []})
    monkeypatch.setattr(real_dm, "_MASTER_DB_FAILURES", {})
    calls = {"count": 0}

    def failing_session(_cat):
        calls["count"] += 1
        raise ConnectionError("master offline")

    monkeypatch.setattr(admin_management_router, "get_master_session", failing_session)
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/admin-system/master-catalogs-summary",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        }
    )

    res1 = admin_management_router.get_master_catalogs_summary(request=req, user=SimpleNamespace())
    assert len(res1) == 5
    assert all(item["status"] == "error" for item in res1)
    assert calls["count"] == 5

    res2 = admin_management_router.get_master_catalogs_summary(request=req, user=SimpleNamespace())
    assert all(item["status"] == "error" for item in res2)
    assert calls["count"] == 5  # skipped due to open circuit breaker
    assert real_dm.is_master_db_unavailable("master_medical") is True
    real_dm.clear_master_db_failure("master_medical")
    assert real_dm.is_master_db_unavailable("master_medical") is False
