"""Regression checks for tenant scoping on ORM reads and bulk writes."""
from pathlib import Path
import sys

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, update

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.db import Base, TenantAwareSession  # noqa: E402
from app.models import AuditLog, Business, Category, Product, Supplier, User  # noqa: E402
from app.routers.api import complete_checkout, create_business  # noqa: E402
from app.schemas import BusinessCreate, CheckoutInput  # noqa: E402
from app import database_manager  # noqa: E402
from app.dependencies import get_local_db  # noqa: E402
from app.models import DatabaseRegistry  # noqa: E402


@pytest.fixture
def tenant_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with TenantAwareSession(bind=engine) as db:
        db.add_all([
            Business(id="business-a", name="Business A", owner_email="a@example.test"),
            Business(id="business-b", name="Business B", owner_email="b@example.test"),
        ])
        db.flush()
        db.add_all([
            AuditLog(business_id="business-a", action="keep-a", entity="test", entity_id="1"),
            AuditLog(business_id="business-b", action="keep-b", entity="test", entity_id="2"),
        ])
        category_a = Category(business_id="business-a", name="Category A")
        category_b = Category(business_id="business-b", name="Category B")
        supplier_a = Supplier(business_id="business-a", name="Supplier A")
        supplier_b = Supplier(business_id="business-b", name="Supplier B")
        db.add_all([category_a, category_b, supplier_a, supplier_b])
        db.flush()
        product_a = Product(
            business_id="business-a", sku="SKU-A", name="Product A", category_id=category_a.id,
            supplier_id=supplier_a.id, price=10, current_stock=5,
        )
        product_b = Product(
            business_id="business-b", sku="SKU-B", name="Product B", category_id=category_b.id,
            supplier_id=supplier_b.id, price=10, current_stock=5,
        )
        owner = User(
            business_id="business-a", email="owner-a@example.test", full_name="Owner A",
            password_hash="not-used-in-test", role="business_owner",
        )
        db.add_all([product_a, product_b, owner])
        db.flush()
        db.info["other_product_id"] = product_b.id
        db.info["tenant_user"] = owner
        db.commit()
        db.info["business_id"] = "business-a"
        yield db
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_selects_are_scoped_to_the_active_business(tenant_session):
    rows = tenant_session.query(AuditLog).all()
    assert [row.action for row in rows] == ["keep-a"]


def test_bulk_update_only_changes_the_active_business(tenant_session):
    tenant_session.execute(update(AuditLog).values(action="updated"))
    tenant_session.commit()

    tenant_session.info["super_admin"] = True
    rows = tenant_session.query(AuditLog).order_by(AuditLog.business_id).all()
    assert [(row.business_id, row.action) for row in rows] == [
        ("business-a", "updated"),
        ("business-b", "keep-b"),
    ]


def test_bulk_delete_only_deletes_the_active_business(tenant_session):
    tenant_session.execute(delete(AuditLog))
    tenant_session.commit()

    tenant_session.info["super_admin"] = True
    rows = tenant_session.query(AuditLog).all()
    assert [(row.business_id, row.action) for row in rows] == [("business-b", "keep-b")]


def test_checkout_rejects_another_business_product_without_changing_stock(tenant_session):
    body = CheckoutInput(
        items=[{"product_id": tenant_session.info["other_product_id"], "quantity": 1}],
        payment_method="upi",
    )
    with pytest.raises(HTTPException) as exc_info:
        complete_checkout(body, tenant_session, tenant_session.info["tenant_user"])

    assert exc_info.value.status_code == 422
    tenant_session.info["super_admin"] = True
    stocks = {
        product.sku: product.current_stock
        for product in tenant_session.query(Product).order_by(Product.sku).all()
    }
    assert stocks == {"SKU-A": 5, "SKU-B": 5}


def test_checkout_commits_stock_sale_and_invoice_for_active_business(tenant_session):
    body = CheckoutInput(
        items=[{"product_id": tenant_session.query(Product).one().id, "quantity": 2}],
        payment_method="upi",
    )
    result = complete_checkout(body, tenant_session, tenant_session.info["tenant_user"])

    assert result["total"] == 20
    assert result["items"][0]["quantity"] == 2
    assert tenant_session.query(Product).one().current_stock == 3


def test_tenant_cannot_move_a_loaded_record_to_another_business(tenant_session):
    row = tenant_session.query(AuditLog).one()
    row.business_id = "business-b"

    with pytest.raises(ValueError, match="another business"):
        tenant_session.flush()


def test_explicit_dedicated_topology_overrides_serverless_auto_detection(monkeypatch):
    monkeypatch.setattr(database_manager.settings, "database_topology", "dedicated")
    monkeypatch.setenv("VERCEL", "1")

    assert database_manager.is_single_database_mode() is False


def test_shared_topology_refuses_unisolated_local_database_provisioning(monkeypatch):
    monkeypatch.setattr(database_manager.settings, "database_topology", "shared")

    with pytest.raises(RuntimeError, match="Dedicated per-business databases are required"):
        database_manager.provision_new_business_database(
            business_id="test-business",
            business_type="grocery",
            business_name="Test Business",
            owner_email="owner@example.test",
        )


def test_shared_topology_disables_local_operational_routes(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(database_manager.settings, "database_topology", "shared")
    user = SimpleNamespace(role="business_owner", business_id="business-a")
    local_db_dependency = get_local_db(user=user, admin_db=None)

    with pytest.raises(HTTPException) as exc_info:
        next(local_db_dependency)

    assert exc_info.value.status_code == 503


def test_business_creation_provisions_and_registers_the_dedicated_database(tenant_session, monkeypatch):
    tenant_session.info["super_admin"] = True
    monkeypatch.setattr(database_manager.settings, "database_topology", "dedicated")
    monkeypatch.setattr(
        database_manager,
        "provision_new_business_database",
        lambda **kwargs: f"local_business_{kwargs['business_id']}",
    )
    body = BusinessCreate(
        name="New Business", business_type="grocery", owner_name="Owner New",
        owner_email="new-owner@example.com", owner_personal_email="personal@example.com",
        owner_phone="+91 9000000000", email_verification_code="123456",
        owner_password="SecurePassword123",
    )
    actor = User(email="admin@example.test", full_name="Admin", password_hash="unused", role="admin")

    result = create_business(body, tenant_session, actor)

    registry = tenant_session.query(DatabaseRegistry).filter_by(business_id=result["id"]).one()
    assert registry.database_name == result["local_database_name"]
    assert registry.database_type == "local"


def test_business_creation_uses_shared_tenant_storage_without_dedicated_database(tenant_session, monkeypatch):
    tenant_session.info["super_admin"] = True
    monkeypatch.setattr(database_manager.settings, "database_topology", "shared")
    body = BusinessCreate(
        name="New Business", business_type="grocery", owner_name="Owner New",
        owner_email="new-owner@example.com", owner_personal_email="personal@example.com",
        owner_phone="+91 9000000000", email_verification_code="123456",
        owner_password="SecurePassword123",
    )
    actor = User(email="admin@example.test", full_name="Admin", password_hash="unused", role="admin")
    result = create_business(body, tenant_session, actor)

    business = tenant_session.get(Business, result["id"])
    owner = tenant_session.query(User).filter_by(email=body.owner_email).one()
    assert business is not None
    assert business.local_database_name is None
    assert owner.business_id == business.id
    assert owner.role == "business_owner"
    assert tenant_session.query(DatabaseRegistry).filter_by(business_id=business.id, database_type="local").count() == 0
