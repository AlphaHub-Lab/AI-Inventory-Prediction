"""Tests for Business Owner workflow overhaul backend updates."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app import database_manager
from app.dates import business_today
from app.db import Base, TenantAwareSession, get_db
from app.dependencies import get_admin_db
from app.main import app
from app.models import (
    AuditLog,
    AuthSession,
    Business,
    Category,
    Forecast,
    InventoryBatch,
    InventoryTransaction,
    Product,
    Purchase,
    PurchaseOrder,
    PurchaseOrderItem,
    ReceiptImport,
    ReceiptImportItem,
    ReorderBasketItem,
    Supplier,
    User,
)
from app.routers import reorders_router
from app.routers.api import product_data
from app.security import create_token, hash_password


@pytest.fixture
def owner_env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=TenantAwareSession, expire_on_commit=False)

    seed = session_factory()
    seed.info["super_admin"] = True
    biz = Business(
        id="biz-owner-test",
        name="Owner Test Pharmacy",
        business_type="medical",
        master_database_name="master_medical",
        owner_email="owner@testbiz.example.com",
        is_active=True,
    )
    owner = User(
        email="owner@testbiz.example.com",
        full_name="Test Owner",
        password_hash=hash_password("StrongOwner123!"),
        role="business_owner",
        business_id=biz.id,
        is_active=True,
    )
    cat = Category(business_id=biz.id, name="Medicines", is_grocery=False)
    sup = Supplier(
        business_id=biz.id,
        name="Prime Distributors",
        email="prime@example.com",
        gstin="27AABCP1234A1Z5",
        lead_time_days=3,
    )
    seed.add_all([biz, owner, cat, sup])
    seed.flush()

    prod = Product(
        business_id=biz.id,
        category_id=cat.id,
        supplier_id=sup.id,
        sku="SKU-0001",
        name="Amoxicillin 500mg",
        barcode="8901112223334",
        brand="Cipla",
        subcategory="Antibiotic",
        description="Capsules strip of 10",
        unit="strip",
        price=120.0,
        purchase_price=80.0,
        mrp=135.0,
        gst_percentage=12.0,
        expiry_date=business_today() + timedelta(days=90),
        current_stock=1,
        minimum_stock=5,
        maximum_stock=100,
        reorder_point=20,
        safety_stock=5,
        lead_time_days=3,
        status="active",
    )
    seed.add(prod)
    seed.commit()
    ids = {
        "business_id": biz.id,
        "owner_id": owner.id,
        "category_id": cat.id,
        "supplier_id": sup.id,
        "product_id": prod.id,
    }
    seed.close()

    def override_db(request: Request):
        existing = getattr(request.state, "_primary_db", None)
        if existing is not None:
            yield existing
            return
        s = session_factory()
        request.state._primary_db = s
        try:
            yield s
        finally:
            if getattr(request.state, "_primary_db", None) is s:
                request.state._primary_db = None
            s.close()

    monkeypatch.setattr(database_manager.settings, "database_topology", "shared")
    monkeypatch.setattr("app.db.SessionLocal", session_factory)
    monkeypatch.setattr("app.main.engine", engine)
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_admin_db] = override_db

    try:
        yield TestClient(app), session_factory, ids
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        Base.metadata.drop_all(engine)
        engine.dispose()


def _login_owner(session_factory, ids: dict) -> dict[str, str]:
    sid = f"sid-owner-test-{id(session_factory)}"
    with session_factory() as db:
        db.info["super_admin"] = True
        db.add(
            AuthSession(
                id=sid,
                user_id=ids["owner_id"],
                expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1),
            )
        )
        db.commit()
    token = create_token("owner@testbiz.example.com", "business_owner", sid)
    return {"Authorization": f"Bearer {token}"}


def test_products_extended_fields_and_preserve_on_put(owner_env):
    client, session_factory, ids = owner_env
    headers = _login_owner(session_factory, ids)

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        prod = db.get(Product, ids["product_id"])
        serialized = product_data(prod)
        assert serialized["barcode"] == "8901112223334"
        assert serialized["purchase_price"] == 80.0
        assert serialized["mrp"] == 135.0
        assert serialized["brand"] == "Cipla"
        assert serialized["subcategory"] == "Antibiotic"
        assert serialized["description"] == "Capsules strip of 10"
        assert serialized["gst_percentage"] == 12.0
        assert serialized["expiry_date"] == business_today() + timedelta(days=90)

    create_res = client.post(
        "/api/products",
        headers=headers,
        json={
            "name": "Vitamin D3",
            "category_id": ids["category_id"],
            "supplier_id": ids["supplier_id"],
            "unit": "bottle",
            "price": 250.0,
            "purchase_price": 160.0,
            "barcode": "8909998887776",
            "mrp": 275.0,
            "brand": "HealthPlus",
            "gst_percentage": 5.0,
            "expiry_date": (business_today() + timedelta(days=180)).isoformat(),
            "current_stock": 15,
            "minimum_stock": 2,
            "maximum_stock": 50,
            "reorder_point": 10,
            "safety_stock": 3,
            "lead_time_days": 2,
            "status": "active",
        },
    )
    assert create_res.status_code == 201, create_res.text
    created = create_res.json()
    assert created["barcode"] == "8909998887776"
    assert created["purchase_price"] == 160.0
    assert created["mrp"] == 275.0
    assert created["brand"] == "HealthPlus"
    assert created["gst_percentage"] == 5.0

    # PUT omitting barcode, mrp, brand, gst_percentage, purchase_price must preserve existing values.
    put_res = client.put(
        f"/api/products/{created['id']}",
        headers=headers,
        json={
            "name": "Vitamin D3 Forte",
            "category_id": ids["category_id"],
            "supplier_id": ids["supplier_id"],
            "unit": "bottle",
            "price": 260.0,
            "current_stock": 15,
            "minimum_stock": 2,
            "maximum_stock": 50,
            "reorder_point": 10,
            "safety_stock": 3,
            "lead_time_days": 2,
            "status": "active",
        },
    )
    assert put_res.status_code == 200, put_res.text
    updated = put_res.json()
    assert updated["name"] == "Vitamin D3 Forte"
    assert updated["barcode"] == "8909998887776"
    assert updated["purchase_price"] == 160.0
    assert updated["mrp"] == 275.0
    assert updated["brand"] == "HealthPlus"
    assert updated["gst_percentage"] == 5.0


def test_suppliers_gstin_and_duplicate_409(owner_env):
    client, session_factory, ids = owner_env
    headers = _login_owner(session_factory, ids)

    list_res = client.get("/api/suppliers", headers=headers)
    assert list_res.status_code == 200, list_res.text
    assert list_res.json()[0]["gstin"] == "27AABCP1234A1Z5"

    create_res = client.post(
        "/api/suppliers",
        headers=headers,
        json={
            "name": "MedLife Supply",
            "email": "orders@medlife.example.com",
            "phone": "9876543210",
            "gstin": "29ABCDE1234F2Z5",
        },
    )
    assert create_res.status_code == 201, create_res.text
    sup_id = create_res.json()["id"]
    assert create_res.json()["gstin"] == "29ABCDE1234F2Z5"

    dup_post = client.post(
        "/api/suppliers",
        headers=headers,
        json={"name": "MedLife Supply"},
    )
    assert dup_post.status_code == 409

    dup_put = client.put(
        f"/api/suppliers/{sup_id}",
        headers=headers,
        json={"name": "Prime Distributors"},
    )
    assert dup_put.status_code == 409


def test_purchase_orders_summary_and_receive_syncs_reorder_basket(owner_env):
    client, session_factory, ids = owner_env
    headers = _login_owner(session_factory, ids)

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        basket = ReorderBasketItem(
            business_id=ids["business_id"],
            product_id=ids["product_id"],
            supplier_id=ids["supplier_id"],
            product_name="Amoxicillin 500mg",
            sku="SKU-0001",
            unit="strip",
            suggested_quantity=10,
            selected_quantity=10,
            received_quantity=0,
            purchase_price=80.0,
            status="ordered",
        )
        po = PurchaseOrder(
            business_id=ids["business_id"],
            supplier_id=ids["supplier_id"],
            status="ordered",
            created_by=ids["owner_id"],
        )
        po.items.append(
            PurchaseOrderItem(
                business_id=ids["business_id"],
                product_id=ids["product_id"],
                quantity=10,
                received_quantity=0,
                unit_price=80.0,
            )
        )
        db.add_all([basket, po])
        db.commit()
        po_id = po.id
        po_item_id = po.items[0].id
        basket_id = basket.id

    list_res = client.get("/api/purchase-orders", headers=headers)
    assert list_res.status_code == 200, list_res.text
    po_data = list_res.json()[0]
    assert po_data["po_number"] == f"PO-{str(po_id)[:8].upper()}"
    assert po_data["total_amount"] == 800.0

    # Partial receipt updates linked ordered basket item to partially_received.
    partial_res = client.post(
        f"/api/purchase-orders/{po_id}/receive",
        headers=headers,
        json={
            "items": [
                {
                    "item_id": po_item_id,
                    "received_quantity": 4,
                    "lot_number": "LOT-PART-1",
                }
            ]
        },
    )
    assert partial_res.status_code == 200, partial_res.text
    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        b = db.get(ReorderBasketItem, basket_id)
        assert b.received_quantity == 4
        assert b.status == "partially_received"

        # Reset status to 'ordered' to test capped full sync.
        b.status = "ordered"
        db.commit()

    full_res = client.post(
        f"/api/purchase-orders/{po_id}/receive",
        headers=headers,
        json={
            "items": [
                {
                    "item_id": po_item_id,
                    "received_quantity": 6,
                    "lot_number": "LOT-PART-2",
                }
            ]
        },
    )
    assert full_res.status_code == 200, full_res.text
    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        b = db.get(ReorderBasketItem, basket_id)
        assert b.received_quantity == 10
        assert b.status == "received"


def test_receipt_tracking_pending_manual_lines_and_mark_paid(owner_env):
    client, session_factory, ids = owner_env
    headers = _login_owner(session_factory, ids)
    exp_early = (business_today() + timedelta(days=120)).isoformat()
    exp_late = (business_today() + timedelta(days=300)).isoformat()

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        receipt = ReceiptImport(
            business_id=ids["business_id"],
            file_name="invoice_pending.csv",
            uploaded_by="owner@testbiz.example.com",
            supplier_name_extracted="Prime Distributors",
            invoice_number="INV-PEND-101",
            invoice_date=business_today(),
            processing_status="review_required",
            duplicate_warning=True,
        )
        line_keep = ReceiptImportItem(
            business_id=ids["business_id"],
            raw_product_name="Amoxicillin 500mg",
            matched_product_id=ids["product_id"],
            quantity=5,
            unit="strip",
            purchase_price=80.0,
        )
        line_remove = ReceiptImportItem(
            business_id=ids["business_id"],
            raw_product_name="Removed Line",
            quantity=2,
            unit="strip",
            purchase_price=10.0,
        )
        receipt.items.extend([line_keep, line_remove])
        db.add(receipt)
        db.commit()
        import_id = receipt.id
        keep_id = line_keep.id
        removed_id = line_remove.id

    # Mark-paid before import returns 409; missing returns 404.
    assert client.post("/api/receipts/99999/mark-paid", headers=headers).status_code == 404
    assert client.post(f"/api/receipts/{import_id}/mark-paid", headers=headers).status_code == 409

    # Confirm with PENDING payment, blank batch (triggers backfill), removed line omitted, and 1 manual line added.
    confirm_res = client.post(
        f"/api/receipts/{import_id}/confirm",
        headers=headers,
        json={
            "supplier_name": "Prime Distributors",
            "invoice_number": "INV-PEND-101",
            "invoice_date": business_today().isoformat(),
            "payment_status": "PENDING",
            "items": [
                {
                    "id": keep_id,
                    "raw_product_name": "Amoxicillin 500mg",
                    "matched_product_id": ids["product_id"],
                    "quantity": 5,
                    "unit": "strip",
                    "purchase_price": 80.0,
                    "batch_number": "",
                    "expiry_date": exp_late,
                },
                {
                    "id": None,
                    "raw_product_name": "Manual Cough Syrup",
                    "quantity": 3,
                    "unit": "bottle",
                    "purchase_price": 50.0,
                    "selling_price": 90.0,
                    "batch_number": "B-MAN-1",
                    "expiry_date": exp_early,
                },
            ],
        },
    )
    assert confirm_res.status_code == 200, confirm_res.text
    confirm_body = confirm_res.json()
    assert confirm_body["payment_status"] == "PENDING"
    purchase_id = confirm_body["purchase_id"]

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        assert db.get(ReceiptImportItem, removed_id) is None
        saved_keep = db.get(ReceiptImportItem, keep_id)
        assert saved_keep.batch_number == "INV-INV-PEND-101"
        saved_purchase = db.get(Purchase, purchase_id)
        assert saved_purchase.payment_status == "PENDING"

    list_res = client.get("/api/receipts", headers=headers)
    assert list_res.status_code == 200, list_res.text
    summary = next(row for row in list_res.json() if row["id"] == import_id)
    assert summary["purchase_id"] == purchase_id
    assert summary["payment_status"] == "PENDING"
    assert summary["supplier_id"] == ids["supplier_id"]
    assert summary["duplicate_warning"] is True
    assert summary["updated_at"] is not None
    assert summary["item_count"] == 2
    assert summary["earliest_expiry"] == exp_early
    assert "B-MAN-1" in summary["batch_summary"]
    assert "INV-INV-PEND-101" in summary["batch_summary"]

    paid_res = client.post(f"/api/receipts/{import_id}/mark-paid", headers=headers)
    assert paid_res.status_code == 200, paid_res.text
    paid_detail = paid_res.json()
    assert paid_detail["payment_status"] == "PAID"
    assert paid_detail["item_count"] == 2
    assert len(paid_detail["items"]) == 2

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        log = db.query(AuditLog).filter_by(action="RECEIPT_PAYMENT_CONFIRMED", entity_id=str(import_id)).first()
        assert log is not None


def test_forecasts_returns_stock_fields_and_horizon_filter(owner_env):
    client, session_factory, ids = owner_env
    headers = _login_owner(session_factory, ids)

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        for offset in range(1, 4):
            db.add(
                Forecast(
                    business_id=ids["business_id"],
                    product_id=ids["product_id"],
                    forecast_date=business_today() + timedelta(days=offset),
                    predicted_quantity=4.0,
                    model_name="m-7",
                    horizon_days=7,
                )
            )
        db.add(
            Forecast(
                business_id=ids["business_id"],
                product_id=ids["product_id"],
                forecast_date=business_today() + timedelta(days=1),
                predicted_quantity=9.0,
                model_name="m-14",
                horizon_days=14,
            )
        )
        db.commit()

    res7 = client.get("/api/forecasts?horizon_days=7", headers=headers)
    assert res7.status_code == 200, res7.text
    rows7 = res7.json()
    assert len(rows7) == 3
    assert all(r["horizon_days"] == 7 for r in rows7)
    assert rows7[0]["current_stock"] == 1
    assert rows7[0]["reorder_point"] == 20
    assert rows7[0]["unit"] == "strip"

    # Horizon 30 has no exact match -> falls back cleanly to seeded rows in range.
    res30 = client.get("/api/forecasts?horizon_days=30", headers=headers)
    assert res30.status_code == 200, res30.text
    assert len(res30.json()) == 4


def test_reorder_overview_draft_pos_reasons_and_expiry_dates(owner_env):
    client, session_factory, ids = owner_env
    headers = _login_owner(session_factory, ids)
    prod_expiry = business_today() + timedelta(days=90)
    batch_expiry = business_today() + timedelta(days=45)

    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        draft_po = PurchaseOrder(
            business_id=ids["business_id"],
            supplier_id=ids["supplier_id"],
            status="draft",
            created_by=ids["owner_id"],
        )
        draft_po.items.append(
            PurchaseOrderItem(
                business_id=ids["business_id"],
                product_id=ids["product_id"],
                quantity=5,
                received_quantity=0,
                unit_price=80.0,
            )
        )
        batch = InventoryBatch(
            business_id=ids["business_id"],
            product_id=ids["product_id"],
            lot_number="LOT-EXP-1",
            quantity=5,
            received_date=business_today(),
            expiry_date=batch_expiry,
        )
        tx = InventoryTransaction(
            business_id=ids["business_id"],
            product_id=ids["product_id"],
            quantity_delta=5,
            stock_before=0,
            stock_after=5,
            transaction_type="receipt",
            source="reorder",
            reference_id="LOT-EXP-1",
            note="Test receipt",
            user_id=ids["owner_id"],
        )
        db.add_all([draft_po, batch, tx])
        db.commit()
        draft_po_id = str(draft_po.id)

    # Overview before adding to basket: low-stock item appears in suggested_reorders with reason.
    ov1 = client.get("/api/reorders/overview", headers=headers)
    assert ov1.status_code == 200, ov1.text
    body1 = ov1.json()
    assert any(po["id"] == draft_po_id and po["status"] == "draft" for po in body1["completed_reorders"])
    assert len(body1["suggested_reorders"]) == 1
    assert "Low stock" in body1["suggested_reorders"][0]["reason"]
    hist_row = next(r for r in body1["receiving_history"] if r["lot_number"] == "LOT-EXP-1")
    assert hist_row["expiry_date"] == batch_expiry.isoformat()

    # Add to basket -> pending_reorders carries product expiry_date.
    with session_factory() as db:
        db.info["business_id"] = ids["business_id"]
        db.add(
            ReorderBasketItem(
                business_id=ids["business_id"],
                product_id=ids["product_id"],
                supplier_id=ids["supplier_id"],
                product_name="Amoxicillin 500mg",
                sku="SKU-0001",
                unit="strip",
                suggested_quantity=10,
                selected_quantity=10,
                purchase_price=80.0,
                status="pending",
            )
        )
        db.commit()

    ov2 = client.get("/api/reorders/overview", headers=headers).json()
    assert ov2["pending_reorders"][0]["expiry_date"] == prod_expiry.isoformat()


def test_dedicated_create_po_groups_multiple_suppliers():
    class FakeResult:
        def __init__(self, rows=None, scalar_row=None):
            self._rows = rows or []
            self._scalar_row = scalar_row

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._scalar_row

    class FakeLocalDB:
        def __init__(self):
            self.po_inserts = []
            self.committed = False
            self._next_po_id = 100

        def execute(self, statement, params=None):
            sql = str(statement)
            if "FROM reorder_list rl" in sql:
                return FakeResult(
                    rows=[
                        (1, 11, "Prod A", 5.0, 10.0, 1),
                        (2, 22, "Prod B", 3.0, 20.0, 2),
                        (3, 33, "Prod C", 2.0, 5.0, None),
                    ]
                )
            if "INSERT INTO purchase_orders" in sql:
                self._next_po_id += 1
                self.po_inserts.append((self._next_po_id, params["sid"], params["tot"]))
                return FakeResult(scalar_row=(self._next_po_id,))
            return FakeResult()

        def commit(self):
            self.committed = True

    fake_db = FakeLocalDB()
    body = reorders_router.CreatePOFromReorderInput(supplier_id=1, reorder_item_ids=[1, 2, 3])
    user = SimpleNamespace(email="owner@example.com")
    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/reorders/create-po",
            "headers": [],
            "client": ("127.0.0.1", 0),
        }
    )
    res = reorders_router.create_purchase_order_from_reorder(
        request=req,
        body=body,
        user=user,
        local_db=fake_db,
    )
    assert fake_db.committed is True
    assert len(fake_db.po_inserts) == 2
    assert len(res["po_numbers"]) == 2
    assert res["items_count"] == 3
    assert res["total_amount"] == 120.0
