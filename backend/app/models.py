from datetime import date, datetime, timezone
import logging
from typing import Any, List, Optional
import uuid
from sqlalchemy import event
from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.types import TypeDecorator
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, with_loader_criteria
from sqlalchemy.orm.exc import DetachedInstanceError
from .db import Base, apply_database_tenant_context
from .dates import business_today

logger = logging.getLogger("models")


def utc_now() -> datetime:
    """Return naive UTC datetime compatible with SQLite and existing TIMESTAMP columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UniversalId(TypeDecorator):
    """Use native UUIDs on PostgreSQL and preserve flexible IDs on SQLite."""
    impl = String
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=False))
        return dialect.type_descriptor(String(64))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return str(value) if dialect.name == "postgresql" else value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return str(value) if dialect.name == "postgresql" else value


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, server_default=text("CURRENT_TIMESTAMP"))


class Business(Base):
    __tablename__ = "businesses"
    __table_args__ = (CheckConstraint("business_type IN ('medical', 'grocery', 'restaurant', 'food', 'stationery', 'dairy', 'clothing', 'others')", name="ck_businesses_supported_type"),)
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(180), index=True)
    business_type: Mapped[str] = mapped_column(String(30), default="grocery", index=True)
    master_database_name: Mapped[str] = mapped_column(String(63), default="master_grocery")
    local_database_name: Mapped[Optional[str]] = mapped_column(String(63), nullable=True, unique=True)
    owner_email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    owner_phone: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    owner_personal_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, server_default=text("CURRENT_TIMESTAMP"))


class DatabaseRegistry(Base):
    __tablename__ = "database_registry"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    database_name: Mapped[str] = mapped_column(String(63), unique=True, index=True)
    database_type: Mapped[str] = mapped_column(String(16), index=True)
    business_type: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    business_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("businesses.id", ondelete="CASCADE"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, server_default=text("CURRENT_TIMESTAMP"))


class BusinessScoped:
    business_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("businesses.id"), nullable=True, index=True)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(250), default="")


class UserPermission(Base):
    """Explicit operational permissions granted to an associate by their owner."""
    __tablename__ = "user_permissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Any] = mapped_column(UniversalId(), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    permission: Mapped[str] = mapped_column(String(80), index=True)
    granted_by: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    __table_args__ = (UniqueConstraint("user_id", "permission", name="uq_user_permission"),)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[Any] = mapped_column(UniversalId(), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class OwnerEmailVerification(Base):
    __tablename__ = "owner_email_verifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class User(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('admin', 'business_owner', 'associate')", name="ck_users_supported_role"),)
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(40), default="associate", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    business: Mapped[Optional[Business]] = relationship()

    @property
    def business_name(self) -> str | None:
        if hasattr(self, "business_name_val"):
            return self.business_name_val
        try:
            return self.business.name if self.business else None
        except DetachedInstanceError:
            return None

    @property
    def business_type(self) -> str | None:
        if hasattr(self, "business_type_val"):
            return self.business_type_val
        try:
            return self.business.business_type if self.business else None
        except DetachedInstanceError:
            return None


class Category(BusinessScoped, Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    is_grocery: Mapped[bool] = mapped_column(Boolean, default=False)
    default_weight_unit: Mapped[str] = mapped_column(String(2), default="kg")
    default_weight_g: Mapped[int] = mapped_column(Integer, default=1000)
    weight_increment_g: Mapped[int] = mapped_column(Integer, default=500)
    minimum_weight_g: Mapped[int] = mapped_column(Integer, default=100)
    maximum_weight_g: Mapped[int] = mapped_column(Integer, default=100000)
    __table_args__ = (UniqueConstraint("business_id", "name", name="uq_category_business_name"),)


class Supplier(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "suppliers"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(150), index=True)
    email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    gstin: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=3)
    minimum_order_quantity: Mapped[int] = mapped_column(Integer, default=1)
    reliability_score: Mapped[float] = mapped_column(Float, default=0.9)
    products: Mapped[List["Product"]] = relationship(back_populates="supplier")
    __table_args__ = (UniqueConstraint("business_id", "name", name="uq_supplier_business_name"),)


class Product(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(50), index=True)
    name: Mapped[str] = mapped_column(String(180), index=True)
    brand: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    subcategory: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    unit: Mapped[str] = mapped_column(String(30), default="unit")
    price: Mapped[float] = mapped_column(Numeric(12, 2))
    purchase_price: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    mrp: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    gst_percentage: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    barcode: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    master_product_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    pack_size: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    size: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    color: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    style: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    variant_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    supplier_id: Mapped[Any] = mapped_column(UniversalId(), ForeignKey("suppliers.id"))
    manufacturing_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    current_stock: Mapped[int] = mapped_column(Integer, default=0)
    minimum_stock: Mapped[int] = mapped_column(Integer, default=0)
    maximum_stock: Mapped[int] = mapped_column(Integer, default=0)
    reorder_point: Mapped[int] = mapped_column(Integer, default=0)
    safety_stock: Mapped[int] = mapped_column(Integer, default=0)
    target_service_level: Mapped[float] = mapped_column(Float, default=0.95, server_default="0.95")
    lead_time_days: Mapped[int] = mapped_column(Integer, default=3)
    status: Mapped[str] = mapped_column(String(30), default="active")
    is_weight_based: Mapped[bool] = mapped_column(Boolean, default=False)
    weight_unit: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    default_weight_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    weight_increment_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    minimum_weight_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    maximum_weight_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    weight_stock_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    category: Mapped["Category"] = relationship()
    supplier: Mapped["Supplier"] = relationship(back_populates="products")
    batches: Mapped[List["InventoryBatch"]] = relationship(back_populates="product", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("business_id", "sku", name="uq_product_business_sku"),)


class InventoryBatch(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "inventory_batches"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    lot_number: Mapped[str] = mapped_column(String(80), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    received_date: Mapped[date] = mapped_column(Date)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    product: Mapped["Product"] = relationship(back_populates="batches")


class InventoryTransaction(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "inventory_transactions"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity_delta: Mapped[int] = mapped_column(Integer)
    stock_before: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stock_after: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    weight_delta_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    weight_before_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    weight_after_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    transaction_type: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(30), default="api", server_default="legacy")
    reference_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    user_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("users.id"), nullable=True)


class Sale(BusinessScoped, Base):
    __tablename__ = "sales"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    date: Mapped[date] = mapped_column(Date, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity_sold: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2))
    discount: Mapped[float] = mapped_column(Float, default=0)
    promotion: Mapped[bool] = mapped_column(Boolean, default=False)
    holiday: Mapped[bool] = mapped_column(Boolean, default=False)
    channel: Mapped[str] = mapped_column(String(40), default="store")
    location: Mapped[str] = mapped_column(String(100), default="Main Store")
    revenue: Mapped[float] = mapped_column(Numeric(12, 2))
    data_source: Mapped[str] = mapped_column(String(30), default="manual", server_default="legacy")


class CheckoutTransaction(BusinessScoped, Base):
    __tablename__ = "checkout_transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    customer_name: Mapped[str] = mapped_column(String(180), default="Walk-in Customer")
    customer_phone: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    customer_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    customer_prescribed_by: Mapped[Optional[str]] = mapped_column(String(180), nullable=True)
    customer_address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    subtotal: Mapped[float] = mapped_column(Numeric(12, 2))
    discount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    tax: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    total: Mapped[float] = mapped_column(Numeric(12, 2))
    payment_method: Mapped[str] = mapped_column(String(20))
    payment_status: Mapped[str] = mapped_column(String(20), default="PAID")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    business: Mapped[Optional[Business]] = relationship()
    items: Mapped[List["CheckoutItem"]] = relationship(back_populates="transaction", cascade="all, delete-orphan")


class CheckoutItem(BusinessScoped, Base):
    __tablename__ = "checkout_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("checkout_transactions.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    product_name: Mapped[str] = mapped_column(String(180))
    product_sku: Mapped[str] = mapped_column(String(50), default="")
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2))
    line_total: Mapped[float] = mapped_column(Numeric(12, 2))
    selected_weight_g: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    weight_unit: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    transaction: Mapped["CheckoutTransaction"] = relationship(back_populates="items")


class Forecast(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "forecasts"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    forecast_date: Mapped[date] = mapped_column(Date, index=True)
    predicted_quantity: Mapped[float] = mapped_column(Float)
    model_name: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(40), default="baseline-v1")
    horizon_days: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("product_id", "forecast_date", "model_name", name="uq_forecast"),)


class WastePrediction(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "waste_predictions"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    risk_level: Mapped[str] = mapped_column(String(12))
    units_at_risk: Mapped[int] = mapped_column(Integer)
    estimated_value: Mapped[float] = mapped_column(Numeric(12, 2))
    recommendation: Mapped[str] = mapped_column(String(500))
    calculated_for: Mapped[date] = mapped_column(Date, default=business_today)


class ExpiryAlert(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "expiry_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    severity: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="open")
    expiry_date: Mapped[date] = mapped_column(Date)
    recommendation: Mapped[str] = mapped_column(String(400))


class ReorderRecommendation(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "reorder_recommendations"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    forecast_demand: Mapped[int] = mapped_column(Integer)
    recommended_quantity: Mapped[int] = mapped_column(Integer)
    explanation: Mapped[str] = mapped_column(String(600))
    status: Mapped[str] = mapped_column(String(20), default="draft")


class ReorderBasketItem(BusinessScoped, Base, TimestampMixin):
    """Tenant-owned replenishment basket entries used by the shared topology."""
    __tablename__ = "reorder_basket_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id"), nullable=True)
    supplier_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("suppliers.id"), nullable=True)
    product_name: Mapped[str] = mapped_column(String(180))
    sku: Mapped[str] = mapped_column(String(50), default="")
    barcode: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    unit: Mapped[str] = mapped_column(String(30), default="unit")
    suggested_quantity: Mapped[int] = mapped_column(Integer, default=1)
    selected_quantity: Mapped[int] = mapped_column(Integer, default=1)
    received_quantity: Mapped[int] = mapped_column(Integer, default=0)
    purchase_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    source: Mapped[str] = mapped_column(String(40), default="manual")
    reason: Mapped[str] = mapped_column(String(300), default="Manual replenishment")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    product: Mapped[Optional[Product]] = relationship()
    supplier: Mapped[Optional[Supplier]] = relationship()
    __table_args__ = (
        Index("ix_reorder_basket_business_status", "business_id", "status"),
        Index("ix_reorder_basket_product", "business_id", "product_id"),
    )


class PurchaseOrder(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "purchase_orders"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    supplier_id: Mapped[Any] = mapped_column(UniversalId(), ForeignKey("suppliers.id"))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    expected_delivery: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_by: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("users.id"), nullable=True)
    items: Mapped[List["PurchaseOrderItem"]] = relationship(back_populates="purchase_order", cascade="all, delete-orphan")
    supplier: Mapped["Supplier"] = relationship()


class PurchaseOrderItem(BusinessScoped, Base):
    __tablename__ = "purchase_order_items"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    purchase_order_id: Mapped[Any] = mapped_column(UniversalId(), ForeignKey("purchase_orders.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    received_quantity: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2))
    purchase_order: Mapped["PurchaseOrder"] = relationship(back_populates="items")


class Purchase(BusinessScoped, Base, TimestampMixin):
    """A completed supplier delivery, including deliveries imported from a receipt."""
    __tablename__ = "supplier_purchases"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[Any] = mapped_column(UniversalId(), ForeignKey("suppliers.id"))
    invoice_number: Mapped[str] = mapped_column(String(100))
    purchase_date: Mapped[date] = mapped_column(Date)
    subtotal: Mapped[float] = mapped_column(Numeric(14, 2))
    gst_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    total_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    payment_status: Mapped[str] = mapped_column(String(30), default="PAID")
    source: Mapped[str] = mapped_column(String(30), default="receipt_ai")
    items: Mapped[List["PurchaseItem"]] = relationship(back_populates="purchase", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("business_id", "supplier_id", "invoice_number", name="uq_purchase_business_invoice"),)


class PurchaseItem(BusinessScoped, Base):
    __tablename__ = "supplier_purchase_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("supplier_purchases.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    product_name: Mapped[str] = mapped_column(String(180))
    quantity: Mapped[float] = mapped_column(Numeric(12, 3))
    unit: Mapped[str] = mapped_column(String(30), default="unit")
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2))
    mrp: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    gst_percentage: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    line_total: Mapped[float] = mapped_column(Numeric(14, 2))
    batch_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    purchase: Mapped["Purchase"] = relationship(back_populates="items")


class ReceiptImport(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "tenant_receipt_imports"
    id: Mapped[int] = mapped_column(primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    duplicate_warning: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_by: Mapped[str] = mapped_column(String(255))
    supplier_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("suppliers.id"), nullable=True)
    supplier_name_extracted: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    invoice_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    invoice_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    processing_status: Mapped[str] = mapped_column(String(50), default="review_required")
    subtotal: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    gst_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    total_amount: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    ai_confidence: Mapped[float] = mapped_column(Numeric(5, 2), default=0)
    raw_extraction_json: Mapped[dict] = mapped_column(JSON, default=dict)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confirmed_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    items: Mapped[List["ReceiptImportItem"]] = relationship(back_populates="receipt", cascade="all, delete-orphan")


class ReceiptImportItem(BusinessScoped, Base):
    __tablename__ = "tenant_receipt_import_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_import_id: Mapped[int] = mapped_column(ForeignKey("tenant_receipt_imports.id", ondelete="CASCADE"), index=True)
    raw_product_name: Mapped[str] = mapped_column(String(255))
    matched_product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    match_source: Mapped[str] = mapped_column(String(50), default="new_unmatched")
    master_product_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    quantity: Mapped[float] = mapped_column(Numeric(12, 3), default=1)
    unit: Mapped[str] = mapped_column(String(30), default="unit")
    barcode: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    serial_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    size: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    color: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    mrp: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    purchase_price: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    gst_percentage: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    batch_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    confidence_score: Mapped[float] = mapped_column(Numeric(5, 2), default=0)
    confidence_level: Mapped[str] = mapped_column(String(50), default="UNKNOWN")
    review_status: Mapped[str] = mapped_column(String(50), default="pending")
    edited_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    receipt: Mapped["ReceiptImport"] = relationship(back_populates="items")
    matched_product: Mapped[Optional["Product"]] = relationship(foreign_keys=[matched_product_id])


class KnowledgeDocument(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "knowledge_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(180))
    body: Mapped[str] = mapped_column(Text)


class KnowledgeChunk(BusinessScoped, Base):
    __tablename__ = "knowledge_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("knowledge_documents.id"))
    content: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)


class ChatbotConversation(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "chatbot_conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("users.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(150), default="New conversation")


class ChatbotMessage(BusinessScoped, Base):
    __tablename__ = "chatbot_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("chatbot_conversations.id"))
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    intent: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class ModelRun(BusinessScoped, Base, TimestampMixin):
    __tablename__ = "model_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    model_name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(50))
    train_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    train_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    mae: Mapped[float] = mapped_column(Float)
    rmse: Mapped[float] = mapped_column(Float)
    mape: Mapped[float] = mapped_column(Float)
    r2: Mapped[float] = mapped_column(Float)
    horizon_days: Mapped[int] = mapped_column(Integer)


class AuditLog(BusinessScoped, Base):
    __tablename__ = "audit_logs"
    id: Mapped[Any] = mapped_column(UniversalId(), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[Optional[Any]] = mapped_column(UniversalId(), ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    entity: Mapped[str] = mapped_column(String(100))
    entity_id: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


@event.listens_for(Session, "do_orm_execute")
def scope_business_queries(execute_state) -> None:
    session = execute_state.session
    apply_database_tenant_context(session)
    business_id = session.info.get("business_id")
    is_scoped_statement = execute_state.is_select or execute_state.is_update or execute_state.is_delete
    if is_scoped_statement and business_id is not None and not session.info.get("super_admin"):
        logger.debug("Applying business_id scope (%s) to ORM statement", business_id)
        execute_state.statement = execute_state.statement.options(
            with_loader_criteria(
                BusinessScoped,
                lambda row: row.business_id == business_id,
                include_aliases=True,
            )
        )
    elif is_scoped_statement and business_id is None and not session.info.get("super_admin"):
        logger.debug("Executing ORM statement without tenant scoping (no business_id on session)")


@event.listens_for(Session, "before_flush")
def assign_business_to_new_records(session: Session, _flush_context, _instances) -> None:
    apply_database_tenant_context(session)
    business_id = session.info.get("business_id")
    if session.info.get("super_admin"):
        for row in session.new:
            if isinstance(row, BusinessScoped) and row.business_id is None and not (isinstance(row, User) and row.role == "admin") and not isinstance(row, AuditLog):
                logger.error("Super-admin attempted creating tenant record without business_id: %s", type(row).__name__)
                raise ValueError("Choose a business workspace before creating tenant data")
        return
    if business_id is None:
        # Unscoped sessions (e.g., auth lookup or CLI utilities) must not silently
        # create orphaned tenant records. Log a warning so callers are caught.
        for row in session.new:
            if isinstance(row, BusinessScoped) and row.business_id is None and not (isinstance(row, User) and row.role == "admin") and not isinstance(row, AuditLog):
                logger.warning("Record of type %s created with business_id=None while session has no business context", type(row).__name__)
        return
    for row in session.new.union(session.dirty):
        if isinstance(row, BusinessScoped):
            if isinstance(row, User) and row.role == "admin":
                continue
            allowed_business_id = (
                row.business_id in (None, business_id)
                if row in session.new
                else row.business_id == business_id
            )
            if not allowed_business_id:
                logger.error("Tenant isolation violation: record business_id %s != session business_id %s on %s", row.business_id, business_id, type(row).__name__)
                raise ValueError("Cannot write a record for another business")
            if row in session.new:
                row.business_id = business_id
