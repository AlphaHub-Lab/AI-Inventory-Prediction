"""Seed and serve the API against the disposable SQLite database from Playwright."""

from datetime import date
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import Base, SessionLocal, engine
from app.models import (Business, Category, KnowledgeChunk, KnowledgeDocument, Product,
                        PurchaseOrder, PurchaseOrderItem, Supplier, User)
from app.security import hash_password


def seed_database() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        business = Business(
            id="e2e-business", name="Test Grocery", business_type="grocery",
            master_database_name="master_grocery", owner_email="owner@stockwise-e2e.com",
        )
        db.add(business)
        db.flush()

        second_business = Business(
            id="e2e-business-2", name="Other Test Grocery", business_type="grocery",
            master_database_name="master_grocery", owner_email="owner@other-e2e.com",
        )
        db.add(second_business)
        db.flush()

        owner = User(
            id="e2e-owner", business_id=business.id, email="owner@stockwise-e2e.com",
            full_name="Test Owner", password_hash=hash_password("test-password"),
            role="business_owner", is_active=True,
        )
        associate = User(
            id="e2e-associate", business_id=business.id, email="associate@stockwise-e2e.com",
            full_name="Test Associate", password_hash=owner.password_hash,
            role="associate", is_active=True,
        )
        second_owner = User(
            id="e2e-owner-2", business_id=second_business.id, email="owner@other-e2e.com",
            full_name="Other Test Owner", password_hash=owner.password_hash,
            role="business_owner", is_active=True,
        )
        admin = User(
            id="e2e-admin", business_id=None, email="admin@stockwise-e2e.com",
            full_name="Test Administrator", password_hash=hash_password("test-password"),
            role="admin", is_active=True,
        )
        category = Category(id=1, business_id=business.id, name="Grocery", is_grocery=True)
        second_category = Category(business_id=second_business.id, name="Grocery", is_grocery=True)
        supplier = Supplier(
            id="e2e-supplier", business_id=business.id, name="Fresh Farms",
            email="supplier@example.test", phone="0000000000",
        )
        second_supplier = Supplier(
            id="e2e-supplier-2", business_id=second_business.id, name="Other Fresh Farms",
            email="supplier@other-e2e.com", phone="0000000001",
        )
        db.add_all([owner, associate, second_owner, admin, category, second_category, supplier, second_supplier])
        db.flush()

        milk = Product(
            id=1, business_id=business.id, sku="MILK-1", name="Milk", category_id=category.id,
            unit="unit", price=50, supplier_id=supplier.id, current_stock=4,
            minimum_stock=0, maximum_stock=100, reorder_point=8, safety_stock=3,
        )
        bread = Product(
            id=2, business_id=business.id, sku="BREAD-1", name="Bread", category_id=category.id,
            unit="unit", price=30, supplier_id=supplier.id, current_stock=3,
            minimum_stock=0, maximum_stock=100, reorder_point=6, safety_stock=0,
        )
        tea = Product(
            id=3, business_id=business.id, sku="TEA-1", name="Tea", category_id=category.id,
            unit="unit", price=100, supplier_id=supplier.id, current_stock=1,
            minimum_stock=0, maximum_stock=100, reorder_point=8, safety_stock=3,
        )
        other_milk = Product(
            id=99, business_id=second_business.id, sku="OTHER-MILK-1", name="Other Milk",
            category_id=second_category.id, unit="unit", price=55, supplier_id=second_supplier.id,
            current_stock=9, minimum_stock=0, maximum_stock=100, reorder_point=0, safety_stock=0,
        )
        order = PurchaseOrder(
            id=101, business_id=business.id, supplier_id=supplier.id,
            status="ordered", expected_delivery=date(2027, 4, 12), created_by=owner.id,
        )
        db.add_all([milk, bread, tea, other_milk, order])
        db.flush()
        owner_doc = KnowledgeDocument(
            id=1, business_id=business.id, title="Grocery Return Policy",
            body="The grocery return policy requires a temperature log for chilled goods.",
        )
        second_doc = KnowledgeDocument(
            id=2, business_id=second_business.id, title="Stationery Return Policy",
            body="The stationery return policy accepts unopened notebooks within seven days.",
        )
        db.add_all([owner_doc, second_doc])
        db.flush()
        db.add_all([
            PurchaseOrderItem(id=11, business_id=business.id, purchase_order_id=order.id,
                              product_id=milk.id, quantity=10, received_quantity=0, unit_price=40),
            PurchaseOrderItem(id=12, business_id=business.id, purchase_order_id=order.id,
                              product_id=bread.id, quantity=5, received_quantity=0, unit_price=20),
            KnowledgeChunk(id=1, business_id=business.id, document_id=owner_doc.id,
                           content=owner_doc.body, metadata_json={"section": "Returns"}),
            KnowledgeChunk(id=2, business_id=second_business.id, document_id=second_doc.id,
                           content=second_doc.body, metadata_json={"section": "Returns"}),
        ])
        db.commit()


if __name__ == "__main__":
    seed_database()
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.getenv("E2E_BACKEND_PORT", "8765")), log_level="warning")
