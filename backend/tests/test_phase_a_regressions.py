"""Phase A regression & isolated end-to-end staging workflow tests."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app import database_manager
from app.db import Base, TenantAwareSession, get_db
from app.dependencies import get_admin_db, get_catalog_business_db, get_master_db
from app.main import app
from app.models import Business, Category, InventoryTransaction, Product, Supplier, User
from app.security import hash_password


@pytest.fixture
def staging_env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=TenantAwareSession, expire_on_commit=False)

    # Seed business, owner, associate, category, supplier, and product
    seed_db = session_factory()
    seed_db.info["super_admin"] = True
    biz = Business(
        id="staging-biz-1",
        name="Staging Medical Store",
        business_type="medical",
        master_database_name="master_medical",
        owner_email="owner@staging.example.com",
        is_active=True,
    )
    seed_db.add(biz)
    seed_db.flush()

    cat = Category(business_id=biz.id, name="MASTER-CAT-999")
    sup = Supplier(business_id=biz.id, name="Alpha Pharma", email="alpha@staging.example.com", lead_time_days=2)
    owner = User(
        email="owner@staging.example.com",
        full_name="Staging Owner",
        password_hash=hash_password("StrongOwner123!"),
        role="business_owner",
        business_id=biz.id,
        is_active=True,
    )
    seed_db.add_all([cat, sup, owner])
    seed_db.flush()

    # Deliberately set category name to "MASTER-CAT-999" and master_product_id to "MED-REAL-1"
    # to verify catalog search checks master_product_id, NOT category name.
    prod = Product(
        business_id=biz.id,
        category_id=cat.id,
        supplier_id=sup.id,
        sku="MED-LOCAL-001",
        barcode="8901234567890",
        master_product_id="MED-REAL-1",
        name="Paracetamol 500mg",
        price=10.0,
        purchase_price=6.5,
        current_stock=20,
        reorder_point=50,
        safety_stock=10,
        status="active",
    )
    seed_db.add(prod)
    seed_db.commit()
    ids = {"business_id": biz.id, "category_id": cat.id, "supplier_id": sup.id, "product_id": prod.id}
    seed_db.close()

    def override_db():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    def override_catalog_biz_db():
        s = session_factory()
        s.info["business_id"] = ids["business_id"]
        try:
            yield s
        finally:
            s.close()

    class FakeResult:
        def fetchall(self):
            return [
                # Matches product.master_product_id -> MUST be already_imported=True
                ("MED-REAL-1", "SKU-M1", "8901234567890", "Paracetamol 500mg", "BrandA", "OTC", "Pain", "Desc"),
                # Matches category name ONLY -> MUST be already_imported=False
                ("MASTER-CAT-999", "SKU-M2", "8909999999999", "Amoxicillin 250mg", "BrandB", "OTC", "Antibiotic", "Desc"),
            ]

    class FakeMasterDB:
        def execute(self, *_args, **_kwargs):
            return FakeResult()

        def rollback(self):
            return None

        def close(self):
            return None

    def override_master_db():
        yield FakeMasterDB()

    monkeypatch.setattr(database_manager.settings, "database_topology", "shared")
    monkeypatch.setattr("app.db.SessionLocal", session_factory)
    monkeypatch.setattr("app.main.engine", engine)
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_admin_db] = override_db
    app.dependency_overrides[get_catalog_business_db] = override_catalog_biz_db
    app.dependency_overrides[get_master_db] = override_master_db

    try:
        yield TestClient(app), session_factory, ids
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        Base.metadata.drop_all(engine)
        engine.dispose()


def _login_owner(client: TestClient) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"email": "owner@staging.example.com", "password": "StrongOwner123!"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_unified_404_and_405_error_envelope(staging_env):
    client, _, _ = staging_env
    r404 = client.get("/api/definitely-does-not-exist")
    assert r404.status_code == 404
    assert r404.json()["error"]["status"] == 404
    assert "message" in r404.json()["error"]

    r405 = client.delete("/ping")
    assert r405.status_code == 405
    assert r405.json()["error"]["status"] == 405


def test_forecast_engine_status_endpoint(staging_env):
    client, _, _ = staging_env
    assert client.get("/api/forecasts/engine-status").status_code == 401
    headers = _login_owner(client)
    res = client.get("/api/forecasts/engine-status", headers=headers)
    assert res.status_code == 200, res.text
    payload = res.json()
    for key in (
        "requested_engine",
        "active_engine",
        "fallback_active",
        "fallback_reason",
        "ml_dependencies_available",
        "artifact_present",
    ):
        assert key in payload


def test_catalog_search_shared_mode_uses_master_product_id(staging_env):
    client, _, _ = staging_env
    headers = _login_owner(client)
    res = client.get("/api/catalog/search?q=a", headers=headers)
    assert res.status_code == 200, res.text
    by_id = {row["master_id"]: row for row in res.json()["master_products"]}
    assert by_id["MED-REAL-1"]["already_imported"] is True
    assert by_id["MASTER-CAT-999"]["already_imported"] is False


def test_staging_end_to_end_workflows(staging_env):
    client, session_factory, ids = staging_env

    # 1. Auth: login -> me -> refresh rotation -> logout revocation
    login_res = client.post("/api/auth/login", json={"email": "owner@staging.example.com", "password": "StrongOwner123!"})
    assert login_res.status_code == 200, login_res.text
    access = login_res.json()["access_token"]
    refresh = login_res.json()["refresh_token"]
    headers = {"Authorization": f"Bearer {access}"}

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "business_owner"
    assert isinstance(me.json()["permissions"], list)

    refreshed = client.post("/api/auth/refresh", json={"refresh_token": refresh})
    assert refreshed.status_code == 200, refreshed.text
    new_access = refreshed.json()["access_token"]
    headers = {"Authorization": f"Bearer {new_access}"}
    # Old refresh token must be revoked after rotation
    assert client.post("/api/auth/refresh", json={"refresh_token": refresh}).status_code == 401

    # 2. Product create (with purchase_price) + exact float checkout tender (0.1 + 0.2 = 0.30)
    p_res = client.post(
        "/api/products",
        headers=headers,
        json={
            "name": "Penny Item",
            "sku": "PENNY-001",
            "category_id": ids["category_id"],
            "supplier_id": ids["supplier_id"],
            "unit": "unit",
            "price": 0.1,
            "purchase_price": 0.05,
            "current_stock": 10,
            "minimum_stock": 1,
            "maximum_stock": 100,
            "reorder_point": 2,
            "safety_stock": 1,
            "lead_time_days": 2,
            "status": "active",
        },
    )
    assert p_res.status_code == 201, p_res.text
    penny_id = p_res.json()["id"]

    co_res = client.post(
        "/api/checkout/sales",
        headers=headers,
        json={
            "customer_name": "Walk-in",
            "payment_method": "cash",
            "discount": 0,
            "tax": 0,
            "amount_received": 0.30,
            "items": [{"product_id": penny_id, "quantity": 3, "unit_price": 0.1}],
        },
    )
    assert co_res.status_code == 201, co_res.text
    invoice_id = co_res.json()["invoice_id"]
    assert client.get(f"/api/checkout/invoices/{invoice_id}", headers=headers).status_code == 200

    # Verify stock deducted from 10 -> 7
    p_after = client.get(f"/api/products/{penny_id}", headers=headers)
    assert p_after.status_code == 200 and p_after.json()["current_stock"] == 7

    # 3. Receipt upload (CSV) -> confirm -> verify InventoryTransaction attribution
    csv_body = b"product_name,quantity,purchase_price,selling_price,mrp,gst_percentage,batch_number,expiry_date\nParacetamol 500mg,5,6.50,10.00,12.00,5,B-REC-1,2028-12-31\n"
    up_res = client.post(
        "/api/receipts/upload",
        headers=headers,
        files={"file": ("supplier_bill.csv", csv_body, "text/csv")},
    )
    assert up_res.status_code == 201, up_res.text
    import_id = up_res.json()["import_id"]
    detail = client.get(f"/api/receipts/{import_id}", headers=headers).json()
    assert detail["processing_status"] == "review_required"

    conf_res = client.post(
        f"/api/receipts/{import_id}/confirm",
        headers=headers,
        json={
            "supplier_id": ids["supplier_id"],
            "supplier_name": "Alpha Pharma",
            "invoice_number": "INV-STAGE-001",
            "invoice_date": date.today().isoformat(),
            "items": [
                {
                    "id": detail["items"][0]["id"],
                    "raw_product_name": "Paracetamol 500mg",
                    "matched_product_id": ids["product_id"],
                    "quantity": 5,
                    "unit": "unit",
                    "purchase_price": 6.5,
                    "selling_price": 10.0,
                    "mrp": 12.0,
                    "gst_percentage": 5,
                    "batch_number": "B-REC-1",
                    "expiry_date": (date.today() + timedelta(days=365)).isoformat(),
                }
            ],
        },
    )
    assert conf_res.status_code == 200, conf_res.text
    check_db = session_factory()
    check_db.info["business_id"] = ids["business_id"]
    tx = check_db.query(InventoryTransaction).filter_by(product_id=ids["product_id"]).order_by(InventoryTransaction.created_at.desc()).first()
    assert tx is not None and tx.user_id is not None
    check_db.close()

    # 4. Reorder basket add -> receive partial -> create PO (draft) -> approve -> order -> receive
    add_res = client.post(
        "/api/reorders/item",
        headers=headers,
        json={
            "product_id": ids["product_id"],
            "quantity": 10,
            "supplier_id": ids["supplier_id"],
            "reason": "Staging reorder test",
        },
    )
    assert add_res.status_code in (200, 201), add_res.text
    overview = client.get("/api/reorders/overview", headers=headers).json()
    basket_id = overview["pending_reorders"][0]["id"]

    rec_res = client.post(
        "/api/reorders/receive",
        headers=headers,
        json={"items": [{"reorder_id": basket_id, "product_id": ids["product_id"], "received_quantity": 4, "batch_number": "B-REO-1"}]},
    )
    assert rec_res.status_code == 200, rec_res.text

    po_create = client.post(
        "/api/reorders/create-po",
        headers=headers,
        json={"reorder_item_ids": [basket_id], "supplier_id": ids["supplier_id"]},
    )
    assert po_create.status_code == 200, po_create.text
    po_body = po_create.json()
    assert po_body["po_numbers"], po_body
    po_number = po_body["po_numbers"][0]
    po_list = client.get("/api/purchase-orders", headers=headers)
    assert po_list.status_code == 200, po_list.text
    po_data = next(p for p in po_list.json() if f"PO-{str(p['id'])[:8].upper()}" == po_number)
    po_id = po_data["id"]
    assert client.post(f"/api/purchase-orders/{po_id}/status", headers=headers, json={"status": "approved"}).status_code == 200
    assert client.post(f"/api/purchase-orders/{po_id}/status", headers=headers, json={"status": "ordered"}).status_code == 200
    receive_res = client.post(
        f"/api/purchase-orders/{po_id}/receive",
        headers=headers,
        json={
            "items": [
                {
                    "item_id": po_data["items"][0]["id"],
                    "received_quantity": po_data["items"][0]["quantity"],
                    "lot_number": "LOT-STAGE-001",
                }
            ]
        },
    )
    assert receive_res.status_code == 200, receive_res.text
    assert receive_res.json()["status"] == "received"
    # Backward transition from received -> draft must be rejected
    assert client.post(f"/api/purchase-orders/{po_id}/status", headers=headers, json={"status": "draft"}).status_code in (400, 409)

    # 5. Logout revokes session
    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401
