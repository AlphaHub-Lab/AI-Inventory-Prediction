from datetime import date, datetime
from typing import Any, Optional, Union
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: "UserRead"


class UserRead(ORMModel):
    id: Any
    email: EmailStr
    full_name: str
    role: str
    is_active: bool
    business_id: Any = None
    business_name: str | None = None
    business_type: str | None = None


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=12, max_length=128)
    role: str = Field(default="associate", pattern="^(admin|business_owner|associate)$")
    business_id: Any = None

    @field_validator("password")
    @classmethod
    def password_needs_variety(cls, value: str) -> str:
        if not any(char.islower() for char in value) or not any(char.isupper() for char in value) or not any(char.isdigit() for char in value):
            raise ValueError("Password must include lowercase, uppercase, and numeric characters")
        return value


class AdminUserUpdate(BaseModel):
    role: str = Field(pattern="^(admin|business_owner|associate)$")
    is_active: bool
    business_id: Any = None


class BusinessCreate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    business_type: str = Field(pattern="^(medical|grocery|restaurant|food|stationery|dairy|clothing|others)$")
    owner_name: str = Field(min_length=2, max_length=120)
    owner_email: EmailStr
    owner_personal_email: EmailStr
    owner_phone: str = Field(min_length=5, max_length=40)
    phone: str = Field(default="", max_length=40)
    address: str = Field(default="", max_length=500)
    email_verification_code: str = Field(min_length=6, max_length=6)
    owner_password: str = Field(min_length=12, max_length=128)

    @field_validator("owner_password")
    @classmethod
    def owner_password_needs_variety(cls, value: str) -> str:
        if not any(char.islower() for char in value) or not any(char.isupper() for char in value) or not any(char.isdigit() for char in value):
            raise ValueError("Password must include lowercase, uppercase, and numeric characters")
        return value


class OwnerEmailCodeRequest(BaseModel):
    email: EmailStr


class OwnerEmailCodeVerify(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)


class PermissionUpdate(BaseModel):
    permissions: list[str] = Field(max_length=40)


class BusinessStatusUpdate(BaseModel):
    is_active: bool
    business_type: str | None = Field(default=None, pattern="^(medical|grocery|restaurant|food|stationery|dairy|clothing|others)$")


class SupplierInput(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    email: str = ""
    phone: str = ""
    lead_time_days: int = Field(default=3, ge=0, le=365)
    minimum_order_quantity: int = Field(default=1, ge=1)
    reliability_score: float = Field(default=.9, ge=0, le=1)


class SupplierRead(SupplierInput, ORMModel):
    id: str


class CategoryInput(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    is_grocery: bool = False
    default_weight_unit: str = Field(default="kg", pattern="^(kg|g)$")
    default_weight_g: int = Field(default=1000, gt=0, le=1000000)
    weight_increment_g: int = Field(default=500, gt=0, le=1000000)
    minimum_weight_g: int = Field(default=100, gt=0, le=1000000)
    maximum_weight_g: int = Field(default=100000, gt=0, le=10000000)

    @field_validator("maximum_weight_g")
    @classmethod
    def maximum_weight_must_cover_minimum(cls, value: int, info):
        minimum = info.data.get("minimum_weight_g", 1)
        if value < minimum:
            raise ValueError("Maximum weight must be greater than or equal to minimum weight")
        return value


class CategoryRead(CategoryInput, ORMModel):
    id: int


class ProductInput(BaseModel):
    # SKU is assigned by the API so each business has its own serial sequence.
    sku: str | None = Field(default=None, min_length=2, max_length=50)
    name: str = Field(min_length=2, max_length=180)
    category_id: int
    unit: str = "unit"
    price: float = Field(gt=0)
    supplier_id: str
    manufacturing_date: date | None = None
    expiry_date: date | None = None
    current_stock: int = Field(ge=0)
    minimum_stock: int = Field(ge=0)
    maximum_stock: int = Field(ge=0)
    reorder_point: int = Field(ge=0)
    safety_stock: int = Field(ge=0)
    target_service_level: float = Field(default=0.95, ge=0.5, le=0.999)
    lead_time_days: int = Field(default=3, ge=0)
    status: str = "active"
    is_weight_based: bool = False
    weight_unit: str | None = Field(default=None, pattern="^(kg|g)$")
    default_weight_g: int | None = Field(default=None, gt=0, le=1000000)
    weight_increment_g: int | None = Field(default=None, gt=0, le=1000000)
    minimum_weight_g: int | None = Field(default=None, gt=0, le=1000000)
    maximum_weight_g: int | None = Field(default=None, gt=0, le=10000000)
    weight_stock_g: int | None = Field(default=None, ge=0, le=1000000000)

    @field_validator("maximum_weight_g")
    @classmethod
    def maximum_weight_must_cover_minimum(cls, value: int | None, info):
        minimum = info.data.get("minimum_weight_g")
        if value is not None and minimum is not None and value < minimum:
            raise ValueError("Maximum weight must be greater than or equal to minimum weight")
        return value


class ProductRead(ProductInput, ORMModel):
    id: int
    category_name: str | None = None
    supplier_name: str | None = None


class StockAdjustment(BaseModel):
    quantity_delta: int = Field(ge=-100000, le=100000)
    transaction_type: str = Field(pattern="^(receipt|sale|adjustment|waste|transfer)$")
    note: str = Field(default="", max_length=500)

    @field_validator("quantity_delta")
    @classmethod
    def delta_must_be_nonzero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Quantity adjustment must be non-zero")
        return value


class SaleInput(BaseModel):
    date: date
    product_id: int
    quantity_sold: int = Field(gt=0)
    unit_price: float = Field(gt=0)
    discount: float = Field(default=0, ge=0, le=1)
    promotion: bool = False
    holiday: bool = False
    channel: str = "store"
    location: str = "Main Store"


class CheckoutLineInput(BaseModel):
    product_id: int
    quantity: int = Field(gt=0, le=100000)
    selected_weight_g: int | None = Field(default=None, gt=0, le=100000000)
    weight_unit: str | None = Field(default=None, pattern="^(kg|g)$")
    unit_price: float | None = Field(default=None, ge=0, le=100000000)


class CheckoutInput(BaseModel):
    items: list[CheckoutLineInput] = Field(min_length=1)
    discount: float = Field(default=0, ge=0)
    tax: float = Field(default=0, ge=0)
    customer_name: str = Field(default="Walk-in Customer", min_length=1, max_length=180)
    customer_phone: str | None = Field(default=None, max_length=40)
    customer_id: str | None = Field(default=None, max_length=80)
    customer_prescribed_by: str | None = Field(default=None, max_length=180)
    customer_address: str | None = Field(default=None, max_length=500)
    payment_method: str = Field(pattern="^(cash|upi|card|other)$")
    amount_received: float | None = Field(default=None, ge=0)

    @field_validator("discount", "tax", "amount_received", mode="before")
    @classmethod
    def finite_money(cls, value):
        if value is not None and (not isinstance(value, (int, float)) or value != value or value in (float("inf"), float("-inf"))):
            raise ValueError("Amount must be a finite number")
        return value


class WeightStockAdjustment(BaseModel):
    weight_delta_g: int = Field(ge=-100000000, le=100000000)
    transaction_type: str = Field(default="adjustment", pattern="^(receipt|sale|adjustment|waste|transfer)$")
    note: str = Field(default="", max_length=500)

    @field_validator("weight_delta_g")
    @classmethod
    def weight_delta_must_be_nonzero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Weight adjustment must be non-zero")
        return value


class CheckoutItemRead(BaseModel):
    product_id: int
    name: str
    sku: str
    quantity: int
    unit_price: float
    total: float
    selected_weight_g: int | None = None
    weight_unit: str | None = None


class CheckoutRead(BaseModel):
    invoice_id: str
    customer: dict
    items: list[CheckoutItemRead]
    subtotal: float
    discount: float
    tax: float
    total: float
    payment_method: str
    payment_status: str
    created_at: datetime


class SaleRead(SaleInput, ORMModel):
    id: int
    revenue: float


class ForecastRequest(BaseModel):
    product_id: int | None = None
    horizon_days: int = Field(default=7, ge=1, le=30)


class ReorderAction(BaseModel):
    status: str = Field(pattern="^(approved|rejected)$")


class POItemInput(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)
    unit_price: float = Field(gt=0)


class PurchaseOrderInput(BaseModel):
    supplier_id: str
    expected_delivery: date | None = None
    items: list[POItemInput] = Field(min_length=1)


class StatusUpdate(BaseModel):
    status: str = Field(pattern="^(draft|approved|ordered|cancelled)$")


class POReceiveLine(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    received_quantity: int = Field(gt=0)
    lot_number: str = Field(min_length=1, max_length=80)
    expiry_date: date | None = None


class POReceiveInput(BaseModel):
    items: list[POReceiveLine] = Field(min_length=1)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: int | None = None


class WhatIfRequest(BaseModel):
    product_id: int
    demand_change_pct: float = Field(default=0, ge=-50, le=100)
    price_change_pct: float = Field(default=0, ge=-50, le=100)
    promotion: bool = False
    lead_time_days: int | None = Field(default=None, ge=0, le=365)


class BatchInput(BaseModel):
    product_id: int
    lot_number: str = Field(min_length=1, max_length=80)
    quantity: int = Field(gt=0)
    received_date: date = Field(default_factory=date.today)
    expiry_date: date | None = None


class BulkBatchInput(BaseModel):
    batches: list[BatchInput] = Field(min_length=1, max_length=100)


class ConvertReordersInput(BaseModel):
    recommendation_ids: list[int] = Field(min_length=1)
