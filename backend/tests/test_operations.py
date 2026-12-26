from datetime import date, timedelta
from pathlib import Path
import sys

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.db import Base, TenantAwareSession
from app.models import (Business, Category, InventoryBatch, Product,
                        PurchaseOrder, PurchaseOrderItem, ReorderRecommendation, Supplier, User)
from app.routers.api import convert_reorders_to_pos, receive_batches, receive_po
from app.schemas import BatchInput, BulkBatchInput, ConvertReordersInput, POReceiveInput, POReceiveLine
from app.services.operations import build_reorder, evaluate_expiry
from app.security import hash_password


@pytest.fixture
def operations_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=TenantAwareSession, expire_on_commit=False)
    db = session_factory()
    business = Business(id="operations-test-business", name="Operations Test Business", owner_email="owner@example.test")
    category = Category(business_id=business.id, name="Grocery")
    supplier = Supplier(business_id=business.id, name="Test Supplier", lead_time_days=3, minimum_order_quantity=5)
    user = User(
        email="admin@example.test", full_name="Test Admin", password_hash=hash_password("test-password"),
        role="admin", is_active=True, business_id=business.id,
    )
    db.add_all([business, category, supplier, user])
    db.flush()
    product = Product(
        business_id=business.id, category_id=category.id, supplier_id=supplier.id,
        sku="SKU-OPERATIONS", name="Operations Product", price=25, current_stock=5,
        reorder_point=10, safety_stock=2, lead_time_days=3, expiry_date=date.today() + timedelta(days=30),
        status="active",
    )
    db.add(product)
    db.commit()
    db.info["business_id"] = business.id
    db.info["product_id"] = product.id
    db.info["admin_id"] = user.id
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_expiry_never_flags_future_product_as_expired(operations_db):
    product = operations_db.get(Product, operations_db.info["product_id"])

    alert = evaluate_expiry(operations_db, product)

    assert alert is None or alert.severity != "expired"


def test_reorder_formula_is_explainable(operations_db):
    product = operations_db.get(Product, operations_db.info["product_id"])

    recommendation = build_reorder(operations_db, product)

    assert recommendation.recommended_quantity >= 0
    assert "forecast demand" in recommendation.explanation
    assert "safety stock" in recommendation.explanation


def test_insight_refresh_batches_product_inputs(operations_db):
    from sqlalchemy import event
    from app.models import ExpiryAlert, Sale, WastePrediction
    from app.services.operations import refresh_operational_insights

    db = operations_db
    original = db.get(Product, db.info["product_id"])
    original.expiry_date = date.today() + timedelta(days=2)
    extra = Product(business_id=original.business_id, category_id=original.category_id,
                    supplier_id=original.supplier_id, sku="SKU-BATCHED", name="Second product",
                    price=10, current_stock=10, reorder_point=0, expiry_date=original.expiry_date, status="active")
    db.add(extra)
    db.flush()
    db.add(Sale(business_id=original.business_id, product_id=extra.id, date=date.today(),
                quantity_sold=2, unit_price=10, revenue=20))
    db.commit()
    statements = []
    engine = db.get_bind()
    def record_select(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)
    event.listen(engine, "before_cursor_execute", record_select)
    try:
        refresh_operational_insights(db)
    finally:
        event.remove(engine, "before_cursor_execute", record_select)
    assert len(statements) <= 7
    assert db.query(ExpiryAlert).count() == 2
    assert db.query(WastePrediction).count() == 2
    assert db.query(WastePrediction).filter_by(product_id=extra.id).one().units_at_risk == 6


def test_batch_receiving_and_po_workflows(operations_db):
    db = operations_db
    user = db.get(User, db.info["admin_id"])
    product = db.get(Product, db.info["product_id"])
    initial_stock = product.current_stock

    lot_no = f"TEST-LOT-{date.today().isoformat()}"
    batch_result = receive_batches(BatchInput(
        product_id=product.id,
        lot_number=lot_no,
        quantity=15,
        received_date=date.today(),
        expiry_date=date.today() + timedelta(days=60),
    ), db=db, user=user)
    assert batch_result["quantity"] == 15
    assert batch_result["current_stock"] == initial_stock + 15
    assert db.query(InventoryBatch).filter_by(lot_number=lot_no).first() is not None

    recommendation = ReorderRecommendation(
        business_id=product.business_id,
        product_id=product.id,
        forecast_demand=10,
        recommended_quantity=20,
        explanation="Test recommendation",
        status="draft",
    )
    db.add(recommendation)
    db.commit()

    converted = convert_reorders_to_pos(
        ConvertReordersInput(recommendation_ids=[recommendation.id]), db=db, user=user,
    )
    assert len(converted["created_pos"]) == 1
    purchase_order = db.get(PurchaseOrder, converted["created_pos"][0])
    assert purchase_order is not None

    stock_before_po = product.current_stock
    purchase_order.status = "ordered"
    db.commit()
    po_item = purchase_order.items[0]
    received = receive_po(purchase_order.id, POReceiveInput(items=[POReceiveLine(
        item_id=po_item.id, received_quantity=20, lot_number="SUPPLIER-LOT-20",
    )]), db=db, user=user)
    assert received["status"] == "received"
    assert len(received["items_received"]) == 1
    db.refresh(product)
    assert product.current_stock == stock_before_po + 20
    db.refresh(po_item)
    assert po_item.received_quantity == 20
    assert received["items_received"][0]["lot_number"] == "SUPPLIER-LOT-20"


def test_po_receipt_tracks_partial_delivery_and_finishes_remaining_quantity(operations_db):
    db = operations_db
    product = db.get(Product, db.info["product_id"])
    user = db.get(User, db.info["admin_id"])
    stock_before = product.current_stock
    order = PurchaseOrder(business_id=product.business_id, supplier_id=product.supplier_id, status="ordered")
    db.add(order)
    db.flush()
    item = PurchaseOrderItem(
        business_id=product.business_id, purchase_order_id=order.id, product_id=product.id,
        quantity=10, unit_price=20,
    )
    db.add(item)
    db.commit()
    db.refresh(order)

    partial = receive_po(order.id, POReceiveInput(items=[POReceiveLine(
        item_id=item.id, received_quantity=4, lot_number="LOT-PART-1", expiry_date=date.today() + timedelta(days=45),
    )]), db=db, user=user)
    assert partial["status"] == "partially_received"
    assert partial["items_received"][0]["received_total"] == 4
    assert db.get(Product, product.id).current_stock == stock_before + 4

    completed = receive_po(order.id, POReceiveInput(items=[POReceiveLine(
        item_id=item.id, received_quantity=6, lot_number="LOT-PART-2",
    )]), db=db, user=user)
    assert completed["status"] == "received"
    assert completed["items_received"][0]["received_total"] == 10
    assert db.get(Product, product.id).current_stock == stock_before + 10
    db.refresh(item)
    assert item.received_quantity == 10
    assert db.query(InventoryBatch).filter(InventoryBatch.lot_number.in_(["LOT-PART-1", "LOT-PART-2"])).count() == 2


def test_po_receipt_rejects_over_receipt_without_changing_stock(operations_db):
    db = operations_db
    product = db.get(Product, db.info["product_id"])
    user = db.get(User, db.info["admin_id"])
    stock_before = product.current_stock
    order = PurchaseOrder(business_id=product.business_id, supplier_id=product.supplier_id, status="ordered")
    db.add(order)
    db.flush()
    item = PurchaseOrderItem(
        business_id=product.business_id, purchase_order_id=order.id, product_id=product.id,
        quantity=3, unit_price=20,
    )
    db.add(item)
    db.commit()

    with pytest.raises(HTTPException) as error:
        receive_po(order.id, POReceiveInput(items=[POReceiveLine(
            item_id=item.id, received_quantity=4, lot_number="LOT-TOO-MUCH",
        )]), db=db, user=user)

    assert error.value.status_code == 422
    assert db.get(Product, product.id).current_stock == stock_before
    assert db.query(InventoryBatch).filter_by(lot_number="LOT-TOO-MUCH").first() is None


def test_bulk_batch_receipt_records_each_lot(operations_db):
    db = operations_db
    product = db.get(Product, db.info["product_id"])
    user = db.get(User, db.info["admin_id"])
    start_stock = product.current_stock
    result = receive_batches(BulkBatchInput(batches=[
        BatchInput(product_id=product.id, lot_number="BULK-LOT-A", quantity=2),
        BatchInput(product_id=product.id, lot_number="BULK-LOT-B", quantity=3),
    ]), db=db, user=user)

    assert [row["lot_number"] for row in result] == ["BULK-LOT-A", "BULK-LOT-B"]
    assert db.get(Product, product.id).current_stock == start_stock + 5
