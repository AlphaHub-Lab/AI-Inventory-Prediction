from ..dates import business_today
from datetime import date, datetime, timedelta, timezone
from typing import Any
from io import StringIO
import csv
import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import uuid
from email.message import EmailMessage
from math import ceil
from decimal import Decimal, ROUND_HALF_UP
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import Numeric, String, case, cast, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from ..config import cookie_params, get_settings, is_production_env
from ..db import Base, engine, get_db
from ..dependencies import get_current_user, require_permission, require_roles
from ..models import (AuditLog, AuthSession, Business, Category, ChatbotConversation, ChatbotMessage, CheckoutItem, CheckoutTransaction, DatabaseRegistry, ExpiryAlert, Forecast, InventoryBatch, InventoryTransaction, OwnerEmailVerification,
                      KnowledgeChunk, KnowledgeDocument, ModelRun, Product, PurchaseOrder, PurchaseOrderItem, ReorderBasketItem, ReorderRecommendation,
                      Sale, Supplier, User, UserPermission, WastePrediction)
from ..schemas import (AdminUserUpdate, BatchInput, BulkBatchInput, BusinessCreate, BusinessStatusUpdate, OwnerEmailCodeRequest, OwnerEmailCodeVerify, CategoryInput, ChatRequest, CheckoutInput, ConvertReordersInput, ForecastRequest, KnowledgeInput, LoginRequest, PermissionUpdate, POReceiveInput, ProductInput, PurchaseOrderInput,
                       RefreshRequest, ReorderAction, SaleInput, StatusUpdate, StockAdjustment, SupplierInput, TokenResponse, UserCreate, UserRead, WeightStockAdjustment,
                       WhatIfRequest)
from ..security import InvalidTokenError, create_token, decode_token, hash_password, verify_password
from ..services.chatbot import answer as chatbot_answer
from ..services.forecasting import forecast_product, get_forecast_engine_status
from ..services.forecast_monitoring import summarize_forecast_accuracy
from ..services.inventory_movements import record_inventory_movement
from ..services.operations import refresh_operational_insights
from ..rate_limit import limiter

api = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)

MAX_SALES_IMPORT_BYTES = 10 * 1024 * 1024
MAX_SALES_IMPORT_ROWS = 50_000
# Precomputed dummy bcrypt hash of random bytes to equalize login verify cost for missing/inactive accounts.
_DUMMY_PASSWORD_HASH = "$2b$12$h8GFZ8UjLiOIqndOrgmsV.XGGdO/1eN9vkSpMMzZVHtsXmI0CE.52"
VALID_REORDER_STATUSES = {"draft", "approved", "rejected"}
PO_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"approved", "cancelled"},
    "approved": {"ordered", "cancelled"},
    "ordered": {"cancelled"},
    "partially_received": set(),
    "received": set(),
    "cancelled": set(),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _parse_id(db: Session, value: Any, label: str = "identifier") -> Any:
    raw = str(value).strip()
    if not raw:
        raise HTTPException(400, f"Invalid {label}")
    if db.get_bind().dialect.name == "postgresql":
        try:
            return str(uuid.UUID(raw))
        except ValueError as exc:
            raise HTTPException(400, f"Invalid {label} format") from exc
    return raw


def _user_permissions(db: Session, user: User) -> list[str]:
    if user.role != "associate":
        return []
    return [
        perm
        for (perm,) in db.query(UserPermission.permission)
        .filter(UserPermission.user_id == user.id)
        .order_by(UserPermission.permission)
        .all()
    ]


def _user_payload(db: Session, user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "business_id": user.business_id,
        "business_name": user.business_name,
        "business_type": user.business_type,
        "permissions": _user_permissions(db, user),
    }


def _forecast_sum_readonly(db: Session, product: Product, days: int) -> int:
    span = max(days, 1)
    rows = forecast_product(db, product, span, persist=False)
    return int(ceil(sum(float(row.predicted_quantity) for row in rows[:days])))


_default_forecast_sum_readonly = _forecast_sum_readonly


def _low_stock_filters():
    return (
        Product.is_weight_based.is_(False),
        Product.reorder_point > 0,
        Product.current_stock * 5 < Product.reorder_point,
    )


def owner_code_hash(code: str) -> str:
    secret_key = get_settings().secret_key
    return hmac.new(secret_key.encode("utf-8"), code.encode("utf-8"), hashlib.sha256).hexdigest()


def audit(db: Session, user: User | None, action: str, entity: str, entity_id: int | str, payload: dict | None = None) -> None:
    db.add(AuditLog(user_id=user.id if user else None, action=action, entity=entity, entity_id=str(entity_id), payload=payload or {}))


def product_data(product: Product) -> dict:
    purchase_price = getattr(product, "purchase_price", None)
    mrp = getattr(product, "mrp", None)
    gst_percentage = getattr(product, "gst_percentage", None)
    return {"id": product.id, "sku": product.sku, "name": product.name, "category_id": product.category_id, "category_name": product.category.name if product.category else None,
            "barcode": getattr(product, "barcode", None), "brand": getattr(product, "brand", None),
            "subcategory": getattr(product, "subcategory", None), "description": getattr(product, "description", None),
            "unit": product.unit, "price": float(product.price),
            "purchase_price": float(purchase_price) if purchase_price is not None else None,
            "mrp": float(mrp) if mrp is not None else None,
            "gst_percentage": float(gst_percentage) if gst_percentage is not None else None,
            "supplier_id": product.supplier_id, "supplier_name": product.supplier.name if product.supplier else None,
            "manufacturing_date": product.manufacturing_date, "expiry_date": product.expiry_date, "current_stock": product.current_stock, "minimum_stock": product.minimum_stock,
            "maximum_stock": product.maximum_stock, "reorder_point": product.reorder_point, "safety_stock": product.safety_stock, "target_service_level": product.target_service_level, "lead_time_days": product.lead_time_days,
            "status": product.status, "is_weight_based": product.is_weight_based, "category_is_grocery": bool(product.category and product.category.is_grocery),
            "weight_unit": (product.weight_unit or (product.category.default_weight_unit if product.category else "kg")) if product.is_weight_based else None,
            "default_weight_g": (product.default_weight_g or (product.category.default_weight_g if product.category else 1000)) if product.is_weight_based else None,
            "weight_increment_g": (product.weight_increment_g or (product.category.weight_increment_g if product.category else 500)) if product.is_weight_based else None,
            "minimum_weight_g": (product.minimum_weight_g or (product.category.minimum_weight_g if product.category else 100)) if product.is_weight_based else None,
            "maximum_weight_g": (product.maximum_weight_g or (product.category.maximum_weight_g if product.category else 100000)) if product.is_weight_based else None,
            "weight_stock_g": product.weight_stock_g if product.is_weight_based else None, "created_at": product.created_at, "updated_at": product.updated_at}


def validate_product_weight(body: ProductInput, category: Category) -> None:
    if body.is_weight_based and not category.is_grocery:
        raise HTTPException(422, "Weight-based selling is available only for grocery categories")
    if body.is_weight_based and body.weight_stock_g is None:
        raise HTTPException(422, "Set available weight stock in grams for weight-based products")
    if not body.is_weight_based and any(value is not None for value in (body.weight_unit, body.default_weight_g, body.weight_increment_g, body.minimum_weight_g, body.maximum_weight_g, body.weight_stock_g)):
        raise HTTPException(422, "Weight settings can only be set for weight-based grocery products")
    if body.is_weight_based:
        minimum = body.minimum_weight_g or category.minimum_weight_g
        maximum = body.maximum_weight_g or category.maximum_weight_g
        default = body.default_weight_g or category.default_weight_g
        if maximum < minimum or not minimum <= default <= maximum:
            raise HTTPException(422, "Default and maximum weights must be within the configured minimum and maximum")


def sale_data(sale: Sale) -> dict:
    return {"id": sale.id, "date": sale.date, "product_id": sale.product_id, "quantity_sold": sale.quantity_sold, "unit_price": float(sale.unit_price), "discount": sale.discount,
            "promotion": sale.promotion, "holiday": sale.holiday, "channel": sale.channel, "location": sale.location,
            "revenue": float(sale.revenue), "data_source": sale.data_source}


def parse_csv_flag(value: str | None) -> bool:
    normalized = str(value or "false").strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no", ""}:
        return False
    raise ValueError("Expected a boolean value")


@api.post("/auth/login", response_model=TokenResponse, tags=["auth"])
@limiter.limit("15/minute")
def login(request: Request, body: LoginRequest, response: Response, db: Session = Depends(get_db)):
    email = str(body.email).strip().lower()
    db.info["auth_email"] = email
    user = db.query(User).options(joinedload(User.business)).filter(func.lower(User.email) == email).first()
    if not user or not user.is_active:
        verify_password(body.password, _DUMMY_PASSWORD_HASH)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    if user.role != "admin" and (not user.business or not user.business.is_active):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your business workspace is inactive or missing")
    db.info["auth_email"] = user.email
    if user.role == "admin":
        db.info["super_admin"] = True
    elif user.business_id is not None:
        db.info["business_id"] = user.business_id
    settings = get_settings()
    session_id = secrets.token_urlsafe(32)
    db.add(AuthSession(id=session_id, user_id=user.id, expires_at=_utcnow() + timedelta(days=settings.refresh_token_days)))
    db.commit()

    access_token = create_token(user.email, user.role, session_id)
    refresh_token = create_token(user.email, user.role, session_id, "refresh")

    is_prod = is_production_env(settings)
    cparams = cookie_params(is_prod)
    access_max_age = settings.access_token_minutes * 60
    refresh_max_age = settings.refresh_token_days * 86400
    response.set_cookie(key="access_token", value=access_token, max_age=access_max_age, **cparams)
    response.set_cookie(key="session_token", value=access_token, max_age=access_max_age, **cparams)
    response.set_cookie(key="refresh_token", value=refresh_token, max_age=refresh_max_age, **cparams)

    return {"access_token": access_token, "refresh_token": refresh_token, "user": _user_payload(db, user)}


@api.post("/auth/refresh", tags=["auth"])
def refresh_token(request: Request, response: Response, body: RefreshRequest | None = None, db: Session = Depends(get_db)):
    settings = get_settings()
    raw_refresh = (body.refresh_token if body and body.refresh_token else None) or request.cookies.get("refresh_token")
    if not raw_refresh:
        raise HTTPException(401, "Invalid refresh token")
    try:
        payload = decode_token(raw_refresh, settings.secret_key)
        if payload.get("type") != "refresh" or not payload.get("sid") or not payload.get("sub"):
            raise ValueError
        email = str(payload.get("sub")).strip().lower()
        db.info["auth_email"] = email
        user = db.query(User).options(joinedload(User.business)).filter(func.lower(User.email) == email, User.is_active.is_(True)).first()
        if not user:
            raise ValueError
        if user.role != "admin" and (not user.business or not user.business.is_active):
            raise ValueError
        db.info["auth_email"] = user.email
        if user.role == "admin":
            db.info["super_admin"] = True
        elif user.business_id is not None:
            db.info["business_id"] = user.business_id
        session = (
            db.query(AuthSession)
            .filter_by(id=payload["sid"], user_id=user.id, revoked_at=None)
            .with_for_update()
            .first()
        )
        now = _utcnow()
        if not session or session.expires_at <= now:
            raise ValueError
        # Rotate refresh session atomically so the previous token cannot be replayed.
        session.revoked_at = now
        new_session_id = secrets.token_urlsafe(32)
        db.add(AuthSession(
            id=new_session_id,
            user_id=user.id,
            expires_at=now + timedelta(days=settings.refresh_token_days),
        ))
        db.commit()
    except (InvalidTokenError, ValueError, KeyError):
        db.rollback()
        raise HTTPException(401, "Invalid refresh token")
    access_token = create_token(user.email, user.role, new_session_id)
    rotated_refresh = create_token(user.email, user.role, new_session_id, "refresh")
    is_prod = is_production_env(settings)
    cparams = cookie_params(is_prod)
    access_max_age = settings.access_token_minutes * 60
    refresh_max_age = settings.refresh_token_days * 86400
    for cookie_name in ("access_token", "session_token"):
        response.set_cookie(cookie_name, access_token, max_age=access_max_age, **cparams)
    response.set_cookie("refresh_token", rotated_refresh, max_age=refresh_max_age, **cparams)
    return {"access_token": access_token, "refresh_token": rotated_refresh, "token_type": "bearer"}


@api.post("/auth/logout", tags=["auth"])
def logout(response: Response, request: Request, db: Session = Depends(get_db)):
    settings = get_settings()
    is_prod = is_production_env(settings)
    cparams = cookie_params(is_prod)
    for cookie_name in ("access_token", "session_token", "refresh_token"):
        response.delete_cookie(key=cookie_name, **cparams)

    candidates = []
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        candidates.append(auth_header[7:].strip())
    for cookie_name in ("access_token", "session_token", "refresh_token"):
        cookie_val = request.cookies.get(cookie_name)
        if cookie_val:
            candidates.append(cookie_val)

    session_ids: set[str] = set()
    for tok in candidates:
        try:
            payload = decode_token(tok, settings.secret_key, verify_exp=False)
            sid = payload.get("sid")
            sub = payload.get("sub")
            if sid and sub:
                db.info["auth_email"] = str(sub).strip().lower()
                session_ids.add(str(sid))
        except Exception:
            continue

    if session_ids:
        try:
            db.query(AuthSession).filter(
                AuthSession.id.in_(session_ids),
                AuthSession.revoked_at.is_(None),
            ).update({AuthSession.revoked_at: _utcnow()}, synchronize_session=False)
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("Failed to revoke auth session on logout", exc_info=True)

    return {"message": "Logged out successfully"}


@api.get("/auth/me", response_model=UserRead, tags=["auth"])
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _user_payload(db, user)


@api.get("/users", tags=["users"])
def list_users(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "business_owner"}:
        raise HTTPException(403, "Insufficient permissions")
    users = db.query(User).options(joinedload(User.business)).order_by(User.full_name).all()
    user_ids = [u.id for u in users]
    perms = db.query(UserPermission).filter(UserPermission.user_id.in_(user_ids)).order_by(UserPermission.permission).all() if user_ids else []
    perm_map: dict = {}
    for p in perms:
        perm_map.setdefault(p.user_id, []).append(p.permission)
    return [{"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active, "business_id": u.business_id, "business_name": u.business_name,
             "permissions": perm_map.get(u.id, [])}
            for u in users]


@api.post("/users", status_code=201, tags=["users"])
def create_user(body: UserCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == "admin":
        business_id = _parse_id(db, body.business_id, "business_id") if body.business_id is not None else None
        business = db.get(Business, business_id) if business_id else None
        if body.role != "admin" and (not business or not business.is_active):
            raise HTTPException(422, "Choose an active business for this account")
        if body.role == "admin" and business_id is not None:
            raise HTTPException(422, "Super administrator accounts are not assigned to a business")
        if body.role == "business_owner":
            raise HTTPException(422, "Create a business and its owner through the business workspace")
    else:
        raise HTTPException(403, "Only an administrator can create user accounts")
    email = str(body.email).strip().lower()
    if db.query(User).filter(func.lower(User.email) == email).first():
        raise HTTPException(409, "Email already exists")
    created = User(email=email, full_name=body.full_name, password_hash=hash_password(body.password), role=body.role, business_id=business_id)
    db.add(created)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Email already exists") from exc
    audit(db, user, "create", "user", created.id); db.commit()
    return {"id": created.id, "email": created.email, "full_name": created.full_name, "role": created.role, "is_active": created.is_active, "business_id": created.business_id, "business_name": created.business_name}


ASSOCIATE_PERMISSIONS = {
    "inventory.view", "inventory.create", "inventory.update", "sales.view", "sales.create",
    "orders.view", "orders.create", "customers.view", "suppliers.view", "reports.view",
    "reorder.view", "reorder.create", "reorder.update", "receipt.scan", "receipt.extract",
    "receipt.review", "receipt.import",
}


@api.put("/users/{user_id}/permissions", tags=["users"])
def set_associate_permissions(user_id: Any, body: PermissionUpdate, db: Session = Depends(get_db), owner: User = Depends(require_roles("business_owner"))):
    parsed_user_id = _parse_id(db, user_id, "user_id")
    target = db.query(User).filter(User.id == parsed_user_id, User.business_id == owner.business_id, User.role == "associate").first()
    if not target:
        raise HTTPException(404, "Associate not found in your business")
    requested = set(body.permissions)
    invalid = requested - ASSOCIATE_PERMISSIONS
    if invalid:
        raise HTTPException(422, f"Unsupported associate permissions: {', '.join(sorted(invalid))}")
    db.query(UserPermission).filter(UserPermission.user_id == target.id).delete(synchronize_session=False)
    db.add_all(UserPermission(user_id=target.id, permission=name, granted_by=owner.id) for name in sorted(requested))
    audit(db, owner, "permissions_update", "user", target.id, {"permissions": sorted(requested)})
    db.commit()
    return {"user_id": target.id, "permissions": sorted(requested)}


@api.put("/admin/users/{user_id}", tags=["administrator"])
def update_admin_user(user_id: Any, body: AdminUserUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    parsed_user_id = _parse_id(db, user_id, "user_id")
    target = db.get(User, parsed_user_id)
    if not target:
        raise HTTPException(404, "User not found")
    if target.id == actor.id and (body.role != "admin" or not body.is_active):
        raise HTTPException(409, "You cannot remove your own administrator access")
    requested_business_id = _parse_id(db, body.business_id, "business_id") if body.business_id is not None else None
    next_business_id = None if body.role == "admin" else (requested_business_id if requested_business_id is not None else target.business_id)
    next_business = db.get(Business, next_business_id) if next_business_id else None
    if body.role != "admin" and (not next_business or not next_business.is_active):
        raise HTTPException(422, "Choose an active business for this account")
    if target.role == "admin" and target.is_active and (body.role != "admin" or not body.is_active):
        active_admins = db.query(User).filter_by(role="admin", is_active=True).count()
        if active_admins <= 1:
            raise HTTPException(409, "The last active administrator cannot be disabled or demoted")
    if target.role == "business_owner" and target.is_active and (body.role != "business_owner" or not body.is_active or next_business_id != target.business_id):
        other_owners = db.query(User).filter(User.business_id == target.business_id, User.role == "business_owner", User.is_active.is_(True), User.id != target.id).count()
        if other_owners == 0:
            raise HTTPException(409, "The last active business owner cannot be disabled or reassigned")
    previous = {"role": target.role, "is_active": target.is_active, "business_id": target.business_id}
    target.role = body.role
    target.is_active = body.is_active
    target.business_id = next_business_id
    audit(db, actor, "admin_update", "user", target.id, {"before": previous, "after": {"role": body.role, "is_active": body.is_active, "business_id": next_business_id}})
    db.commit()
    return {"id": target.id, "email": target.email, "full_name": target.full_name, "role": target.role, "is_active": target.is_active, "business_id": target.business_id, "business_name": target.business_name}


@api.get("/admin/overview", tags=["administrator"])
def admin_overview(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    try:
        count_sql = text("""
            SELECT 'businesses' as k, COUNT(*) as c FROM businesses
            UNION ALL SELECT 'accounts', COUNT(*) FROM users
            UNION ALL SELECT 'products', COUNT(*) FROM products
            UNION ALL SELECT 'sales', COUNT(*) FROM sales
            UNION ALL SELECT 'inventory_movements', COUNT(*) FROM inventory_transactions
            UNION ALL SELECT 'batches', COUNT(*) FROM inventory_batches
            UNION ALL SELECT 'suppliers', COUNT(*) FROM suppliers
            UNION ALL SELECT 'categories', COUNT(*) FROM categories
            UNION ALL SELECT 'purchase_orders', COUNT(*) FROM purchase_orders
            UNION ALL SELECT 'purchase_order_items', COUNT(*) FROM purchase_order_items
            UNION ALL SELECT 'forecasts', COUNT(*) FROM forecasts
            UNION ALL SELECT 'reorder_recommendations', COUNT(*) FROM reorder_recommendations
            UNION ALL SELECT 'waste_predictions', COUNT(*) FROM waste_predictions
            UNION ALL SELECT 'expiry_alerts', COUNT(*) FROM expiry_alerts
            UNION ALL SELECT 'knowledge_documents', COUNT(*) FROM knowledge_documents
            UNION ALL SELECT 'knowledge_chunks', COUNT(*) FROM knowledge_chunks
            UNION ALL SELECT 'chat_conversations', COUNT(*) FROM chatbot_conversations
            UNION ALL SELECT 'chat_messages', COUNT(*) FROM chatbot_messages
            UNION ALL SELECT 'audit_events', COUNT(*) FROM audit_logs
            UNION ALL SELECT 'model_runs', COUNT(*) FROM model_runs
        """)
        rows = db.execute(count_sql).fetchall()
        counts = {r[0]: r[1] for r in rows}
    except Exception:
        db.rollback()
        counts = {
            "businesses": db.query(Business).count(),
            "accounts": db.query(User).count(),
            "products": db.query(Product).count(),
            "sales": db.query(Sale).count(),
            "inventory_movements": db.query(InventoryTransaction).count(),
            "batches": db.query(InventoryBatch).count(),
            "suppliers": db.query(Supplier).count(),
            "categories": db.query(Category).count(),
            "purchase_orders": db.query(PurchaseOrder).count(),
            "purchase_order_items": db.query(PurchaseOrderItem).count(),
            "forecasts": db.query(Forecast).count(),
            "reorder_recommendations": db.query(ReorderRecommendation).count(),
            "waste_predictions": db.query(WastePrediction).count(),
            "expiry_alerts": db.query(ExpiryAlert).count(),
            "knowledge_documents": db.query(KnowledgeDocument).count(),
            "knowledge_chunks": db.query(KnowledgeChunk).count(),
            "chat_conversations": db.query(ChatbotConversation).count(),
            "chat_messages": db.query(ChatbotMessage).count(),
            "audit_events": db.query(AuditLog).count(),
            "model_runs": db.query(ModelRun).count(),
        }
    active_accounts = db.query(User).filter_by(is_active=True).count()
    revenue = db.query(func.coalesce(func.sum(Sale.revenue), 0)).scalar() or 0
    dialect = engine.dialect.name
    if dialect == "sqlite":
        storage_bytes = (db.execute(text("PRAGMA page_count")).scalar() or 0) * (db.execute(text("PRAGMA page_size")).scalar() or 0)
    elif dialect == "postgresql":
        try:
            storage_bytes = db.execute(text("SELECT pg_database_size(current_database())")).scalar() or 0
        except Exception:
            storage_bytes = None
    else:
        storage_bytes = None
    return {"counts": counts, "active_accounts": active_accounts, "sales_revenue": float(revenue), "database_engine": dialect, "database_bytes": storage_bytes}


@api.get("/admin/dashboard", tags=["administrator"])
def admin_dashboard(
    start: date | None = None,
    end: date | None = None,
    business_id: Any = None,
    category: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("admin")),
):
    end = end or business_today()
    start = start or (end - timedelta(days=30))
    if start > end:
        raise HTTPException(422, "Start date must be before end date")
    if business_id is not None:
        business_id = _parse_id(db, business_id, "business_id")
        if not db.get(Business, business_id):
            raise HTTPException(404, "Business workspace not found")

    products_query = db.query(Product).filter(Product.status == "active")
    if business_id is not None:
        products_query = products_query.filter(Product.business_id == business_id)
    if category:
        products_query = products_query.join(Category).filter(Category.name == category)
    product_ids = products_query.with_entities(Product.id).subquery()
    product_scope = Product.id.in_(select(product_ids.c.id))
    product_count, low_stock, inventory_value = products_query.with_entities(
        func.count(Product.id),
        func.coalesce(func.sum(case((
            Product.is_weight_based.is_(False) & (Product.reorder_point > 0) &
            (Product.current_stock * 5 < Product.reorder_point), 1
        ), else_=0)), 0),
        func.coalesce(func.sum(Product.current_stock * Product.price), 0),
    ).one()

    sales_query = db.query(Sale).join(Product, Sale.product_id == Product.id).filter(Sale.date >= start, Sale.date <= end)
    if business_id is not None:
        sales_query = sales_query.filter(Product.business_id == business_id)
    if category:
        sales_query = sales_query.join(Category, Product.category_id == Category.id).filter(Category.name == category)
    revenue = float(sales_query.with_entities(func.coalesce(func.sum(Sale.revenue), 0)).scalar() or 0)
    trend_rows = sales_query.with_entities(Sale.date, func.sum(Sale.revenue), func.sum(Sale.quantity_sold)).group_by(Sale.date).order_by(Sale.date).all()
    category_rows = db.query(Category.name, func.sum(Sale.revenue)).join(Product, Product.category_id == Category.id).join(Sale, Sale.product_id == Product.id).filter(Sale.date >= start, Sale.date <= end)
    if business_id is not None:
        category_rows = category_rows.filter(Product.business_id == business_id)
    if category:
        category_rows = category_rows.filter(Category.name == category)
    category_rows = category_rows.group_by(Category.name).order_by(func.sum(Sale.revenue).desc()).all()

    expected_demand = db.query(func.coalesce(func.sum(Sale.quantity_sold), 0)).join(Product, Sale.product_id == Product.id).filter(
        Sale.date >= end - timedelta(days=27), Sale.date <= end, product_scope
    ).scalar() or 0
    expected_demand = round(float(expected_demand) / 4)
    waste_query = db.query(func.coalesce(func.sum(WastePrediction.estimated_value), 0)).filter(
        WastePrediction.calculated_for == business_today(), WastePrediction.product_id.in_(select(product_ids.c.id))
    )
    reorder_query = db.query(func.count(ReorderRecommendation.id)).join(Product, ReorderRecommendation.product_id == Product.id).filter(ReorderRecommendation.status == "draft", product_scope)
    accounts_query = db.query(User).filter(User.is_active.is_(True))
    if business_id is not None:
        accounts_query = accounts_query.filter(User.business_id == business_id)

    business_rows = db.query(Business).order_by(Business.name).all()
    business_product_stats = {
        business_key: (int(product_count), int(low_count))
        for business_key, product_count, low_count in db.query(
            Product.business_id,
            func.count(Product.id),
            func.coalesce(func.sum(case((Product.is_weight_based.is_(False), case((Product.reorder_point > 0, case((Product.current_stock * 5 < Product.reorder_point, 1), else_=0)), else_=0)), else_=0)), 0),
        ).filter(Product.status == "active").group_by(Product.business_id).all()
    }
    business_account_counts = dict(db.query(User.business_id, func.count(User.id)).group_by(User.business_id).all())
    branch_sales_query = db.query(
        Product.business_id, func.coalesce(func.sum(Sale.revenue), 0), func.count(Sale.id)
    ).join(Product, Sale.product_id == Product.id).filter(Sale.date >= start, Sale.date <= end)
    if category:
        branch_sales_query = branch_sales_query.join(Category, Product.category_id == Category.id).filter(Category.name == category)
    branch_sales_stats = {business_key: (float(branch_revenue or 0), int(branch_transactions))
                          for business_key, branch_revenue, branch_transactions in branch_sales_query.group_by(Product.business_id).all()}
    business_performance = []
    for business in business_rows:
        product_count, low_count = business_product_stats.get(business.id, (0, 0))
        branch_revenue, branch_transactions = branch_sales_stats.get(business.id, (0.0, 0))
        business_performance.append({
            "id": business.id, "name": business.name, "owner_email": business.owner_email,
            "is_active": business.is_active,
            "accounts": business_account_counts.get(business.id, 0),
            "products": product_count,
            "low_stock": low_count,
            "transactions": branch_transactions,
            "revenue": float(branch_revenue or 0),
        })

    return {
        "last_updated": _utcnow(), "range": {"start": start, "end": end},
        "selected_business_id": business_id, "selected_category": category,
        "businesses": [{"id": b.id, "name": b.name, "is_active": b.is_active} for b in business_rows],
        "categories": [row[0] for row in db.query(Category.name).distinct().order_by(Category.name).all()],
        "business_performance": business_performance,
        "kpis": {
            "businesses": sum(1 for b in business_rows if b.is_active),
            "accounts": accounts_query.count(),
            "products": int(product_count), "low_stock": int(low_stock), "revenue": revenue,
            "recommended_orders": reorder_query.scalar() or 0, "expected_demand": expected_demand,
            "predicted_waste_value": float(waste_query.scalar() or 0), "inventory_value": float(inventory_value or 0),
        },
        "sales_trend": [{"date": day, "revenue": float(amount or 0), "units": int(units or 0)} for day, amount, units in trend_rows],
        "category_sales": [{"name": name, "value": float(amount or 0)} for name, amount in category_rows],
    }


@api.get("/admin/businesses", tags=["administrator"])
def admin_businesses(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    rows = db.query(Business).order_by(Business.created_at.desc()).all()
    account_counts = dict(db.query(User.business_id, func.count(User.id)).group_by(User.business_id).all())
    product_counts = dict(db.query(Product.business_id, func.count(Product.id)).group_by(Product.business_id).all())
    sales_counts = dict(db.query(Product.business_id, func.count(Sale.id)).join(Product, Sale.product_id == Product.id).group_by(Product.business_id).all())
    return [{
        "id": business.id, "name": business.name, "business_type": business.business_type,
        "master_database_name": business.master_database_name, "local_database_name": business.local_database_name,
        "owner_email": business.owner_email, "owner_phone": business.owner_phone,
        "owner_personal_email": business.owner_personal_email, "phone": business.phone, "address": business.address,
        "is_active": business.is_active, "created_at": business.created_at,
        "accounts": account_counts.get(business.id, 0),
        "products": product_counts.get(business.id, 0),
        "sales": sales_counts.get(business.id, 0),
    } for business in rows]


@api.post("/admin/businesses", status_code=201, tags=["administrator"])
def create_business(body: BusinessCreate, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    owner_email = str(body.owner_email).strip().lower()
    owner_personal_email = str(body.owner_personal_email).strip().lower()
    if db.query(User).filter(func.lower(User.email) == owner_email).first():
        raise HTTPException(409, "An account with this owner email already exists")

    from ..database_manager import is_single_database_mode, master_database_name_for, provision_new_business_database
    shared_topology = is_single_database_mode()

    settings = get_settings()
    is_prod = is_production_env(settings)
    smtp_configured = bool(settings.smtp_host and settings.smtp_username and settings.smtp_password and settings.smtp_from_email)

    verification = None
    if body.email_verification_code:
        expected_hash = owner_code_hash(body.email_verification_code.strip())
        candidates = db.query(OwnerEmailVerification).filter(
            func.lower(OwnerEmailVerification.email) == owner_personal_email,
            OwnerEmailVerification.verified_at.is_not(None),
            OwnerEmailVerification.consumed_at.is_(None),
            OwnerEmailVerification.expires_at > _utcnow(),
        ).order_by(OwnerEmailVerification.id.desc()).with_for_update().all()
        verification = next((row for row in candidates if hmac.compare_digest(row.code_hash, expected_hash)), None)

    if (is_prod or smtp_configured) and not verification:
        raise HTTPException(400, "Verify the owner's personal email before creating the business")

    business_type = body.business_type
    business = Business(
        name=body.name.strip(), owner_email=owner_email, business_type=business_type,
        owner_phone=body.owner_phone.strip(), owner_personal_email=owner_personal_email,
        phone=body.phone.strip() or None, address=body.address.strip() or None,
        master_database_name=master_database_name_for(business_type), is_active=True,
    )
    db.add(business)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A business with this owner email already exists") from exc
    local_database_name = None
    if not shared_topology:
        try:
            local_database_name = provision_new_business_database(
                business_id=business.id,
                business_type=business_type,
                business_name=business.name,
                owner_email=business.owner_email,
            )
        except Exception as exc:
            db.rollback()
            logger.exception("Could not provision an isolated database for new business")
            raise HTTPException(503, "Could not provision an isolated database; workspace creation was stopped.") from exc
        business.local_database_name = local_database_name
        db.add(DatabaseRegistry(
            database_name=local_database_name,
            database_type="local",
            business_type=business_type,
            business_id=business.id,
            status="active",
        ))
    owner = User(email=owner_email, full_name=body.owner_name.strip(), password_hash=hash_password(body.owner_password), role="business_owner", business_id=business.id)
    db.add(owner)
    if verification:
        verification.consumed_at = _utcnow()
    db.add(Category(name="General", is_grocery=business_type == "grocery", business_id=business.id))
    db.add(Supplier(name="Default Supplier", email=owner_email, business_id=business.id))
    db.flush()
    audit(db, actor, "create", "business", business.id, {"name": business.name, "business_type": business.business_type, "master_database_name": business.master_database_name, "local_database_name": business.local_database_name, "owner_email": business.owner_email})
    db.commit()
    return {"id": business.id, "name": business.name, "business_type": business.business_type, "master_database_name": business.master_database_name, "local_database_name": business.local_database_name, "owner_email": business.owner_email, "is_active": business.is_active, "created_at": business.created_at, "accounts": 1, "products": 0, "sales": 0}


@api.post("/admin/businesses/owner-email-code", tags=["administrator"])
@limiter.limit("5/minute")
def send_owner_email_code(request: Request, body: OwnerEmailCodeRequest, db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    settings = get_settings()
    is_prod = is_production_env(settings)
    smtp_configured = bool(settings.smtp_host and settings.smtp_username and settings.smtp_password and settings.smtp_from_email)
    if not smtp_configured and (is_prod or settings.environment.strip().lower() != "development"):
        raise HTTPException(503, "Email verification service is not configured")

    email = str(body.email).strip().lower()
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = _utcnow()
    db.query(OwnerEmailVerification).filter(
        func.lower(OwnerEmailVerification.email) == email,
        OwnerEmailVerification.consumed_at.is_(None),
    ).update({OwnerEmailVerification.consumed_at: now}, synchronize_session=False)
    db.add(OwnerEmailVerification(email=email, code_hash=owner_code_hash(code), expires_at=now + timedelta(minutes=10)))
    db.flush()

    if smtp_configured:
        message = EmailMessage()
        message["Subject"] = "Verify your email for Stockwise AI"
        message["From"] = settings.smtp_from_email
        message["To"] = email
        message.set_content(f"Your verification code is {code}. It expires in 10 minutes.")
        try:
            smtp_type = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
            with smtp_type(settings.smtp_host, settings.smtp_port, timeout=15) as server:
                if not settings.smtp_use_ssl:
                    server.starttls()
                server.login(settings.smtp_username, settings.smtp_password)
                server.send_message(message)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("Failed to send owner verification email to %s", email)
            raise HTTPException(503, "Verification email could not be sent right now. Please try again later.") from exc
        return {
            "ok": True,
            "expires_in_seconds": 600,
            "email_sent": True,
            "smtp_configured": True,
            "message": "Verification code sent to email.",
        }

    # Development only when SMTP is not configured
    db.commit()
    return {
        "ok": True,
        "expires_in_seconds": 600,
        "email_sent": False,
        "smtp_configured": False,
        "dev_code": code,
        "message": "Development mode: SMTP is not configured; use the returned dev_code to verify.",
    }


@api.post("/admin/businesses/verify-owner-email", tags=["administrator"])
@limiter.limit("10/minute")
def verify_owner_email_code(request: Request, body: OwnerEmailCodeVerify, db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    email = str(body.email).strip().lower()
    code = str(body.code).strip()
    expected_hash = owner_code_hash(code)
    now = _utcnow()
    candidates = db.query(OwnerEmailVerification).filter(
        func.lower(OwnerEmailVerification.email) == email,
        OwnerEmailVerification.verified_at.is_(None),
        OwnerEmailVerification.consumed_at.is_(None),
        OwnerEmailVerification.expires_at > now,
    ).order_by(OwnerEmailVerification.id.desc()).with_for_update().all()
    verification = next((row for row in candidates if hmac.compare_digest(row.code_hash, expected_hash)), None)
    if not verification:
        raise HTTPException(400, "That verification code is invalid or expired")
    verification.verified_at = now
    db.commit()
    return {"ok": True}


@api.post("/admin/seed", tags=["administrator"])
@limiter.limit("2/minute")
def admin_seed_data(request: Request, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    """Seed full test data (workspace, products, suppliers, 1-year sales history, forecasts)."""
    if is_production_env(get_settings()):
        raise HTTPException(404, "Not found")
    from ..seed import seed_demo_data
    result = seed_demo_data(db)
    audit(db, actor, "seed_test_data", "system", 0, result)
    db.commit()
    return result


@api.put("/admin/businesses/{business_id}", tags=["administrator"])
def update_business_status(business_id: str, body: BusinessStatusUpdate, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    parsed_business_id = _parse_id(db, business_id, "business_id")
    business = db.get(Business, parsed_business_id)
    if not business:
        raise HTTPException(404, "Business not found")
    business.is_active = body.is_active
    if body.business_type:
        business.business_type = body.business_type
        from ..database_manager import master_database_name_for
        business.master_database_name = master_database_name_for(body.business_type)
    audit(db, actor, "business_status", "business", business.id, {"is_active": body.is_active, "business_type": business.business_type, "master_database_name": business.master_database_name})
    db.commit()
    return {"id": business.id, "name": business.name, "business_type": business.business_type, "master_database_name": business.master_database_name, "local_database_name": business.local_database_name, "owner_email": business.owner_email, "is_active": business.is_active}


@api.get("/admin/notifications", tags=["administrator"])
def admin_notifications(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    alerts = []
    cutoff = business_today() + timedelta(days=7)
    businesses = db.query(Business).order_by(Business.name).all()
    low_stock_counts = dict(
        db.query(Product.business_id, func.count(Product.id))
        .filter(Product.status == "active", *_low_stock_filters())
        .group_by(Product.business_id)
        .all()
    )
    expiring_counts = dict(
        db.query(Product.business_id, func.count(Product.id))
        .filter(Product.expiry_date.is_not(None), Product.expiry_date <= cutoff)
        .group_by(Product.business_id)
        .all()
    )
    open_order_counts = dict(
        db.query(PurchaseOrder.business_id, func.count(PurchaseOrder.id))
        .filter(PurchaseOrder.status.in_(["draft", "approved", "ordered"]))
        .group_by(PurchaseOrder.business_id)
        .all()
    )
    for business in businesses:
        low_stock = int(low_stock_counts.get(business.id, 0) or 0)
        expiring = int(expiring_counts.get(business.id, 0) or 0)
        open_orders = int(open_order_counts.get(business.id, 0) or 0)
        if not business.is_active:
            alerts.append({"id": f"business-{business.id}", "severity": "critical", "business_id": business.id, "business_name": business.name, "kind": "Workspace disabled", "count": 1})
        if low_stock:
            alerts.append({"id": f"stock-{business.id}", "severity": "warning", "business_id": business.id, "business_name": business.name, "kind": "Low-stock products", "count": low_stock})
        if expiring:
            alerts.append({"id": f"expiry-{business.id}", "severity": "warning", "business_id": business.id, "business_name": business.name, "kind": "Products expiring within 7 days", "count": expiring})
        if open_orders:
            alerts.append({"id": f"orders-{business.id}", "severity": "info", "business_id": business.id, "business_name": business.name, "kind": "Open purchase orders", "count": open_orders})
    return alerts


@api.get("/admin/accounts", tags=["administrator"])
def admin_accounts(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    def grouped_counts(column):
        return dict(db.query(column, func.count()).group_by(column).all())
    audit_counts = grouped_counts(AuditLog.user_id)
    movement_counts = grouped_counts(InventoryTransaction.user_id)
    conversation_counts = grouped_counts(ChatbotConversation.user_id)
    order_counts = grouped_counts(PurchaseOrder.created_by)
    users = db.query(User).options(joinedload(User.business)).order_by(User.created_at.desc()).all()
    return [{
        "id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role,
        "business_id": user.business_id, "business_name": user.business_name,
        "is_active": user.is_active, "created_at": user.created_at,
        "audit_events": audit_counts.get(user.id, 0),
        "inventory_movements": movement_counts.get(user.id, 0),
        "chat_conversations": conversation_counts.get(user.id, 0),
        "purchase_orders": order_counts.get(user.id, 0),
    } for user in users]


@api.delete("/admin/accounts/{user_id}", tags=["administrator"])
def delete_admin_account(user_id: Any, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    """Permanently remove an account and its personal authentication/assistant data."""
    parsed_user_id = _parse_id(db, user_id, "user_id")
    target = db.query(User).filter(User.id == parsed_user_id).with_for_update().first()
    if not target:
        raise HTTPException(404, "Account not found")
    if target.id == actor.id:
        raise HTTPException(400, "You cannot delete your own administrator account")
    if target.role == "admin" and target.is_active:
        active_admins = db.query(User).filter(User.role == "admin", User.is_active.is_(True)).count()
        if active_admins <= 1:
            raise HTTPException(409, "The last active administrator cannot be deleted")

    from sqlalchemy import Integer, bindparam, inspect as sa_inspect
    from ..database_manager import get_local_session, is_single_database_mode

    # Local operational records are shared workspace history. Detach the account
    # identity from those records while retaining products, orders, receipts, and audit history.
    local_sessions: list[Session] = []
    local_names = {name for (name,) in db.query(Business.local_database_name).filter(Business.local_database_name.is_not(None)).all() if name}
    if (is_single_database_mode() or engine.url.database in {"postgres", "inventory_system", "admin_db"}) and local_names:
        local_names = {engine.url.database}
    elif engine.dialect.name == "postgresql" and local_names:
        local_names = {
            name for name in local_names
            if db.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}).first()
        }
    local_refs = {
        "audit_logs": ("user_id",),
        "purchase_orders": ("created_by",),
        "receipt_imports": ("uploaded_by", "confirmed_by"),
        "receipt_import_items": ("edited_by",),
    }

    email_fold = target.email.casefold()
    name_fold = target.full_name.casefold()

    def anonymize(value):
        if isinstance(value, dict):
            return {key: anonymize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [anonymize(item) for item in value]
        if isinstance(value, str) and value.casefold() in {email_fold, name_fold}:
            return "[deleted account]"
        return value

    email_like = f"%{_escape_like(target.email)}%"
    name_like = f"%{_escape_like(target.full_name)}%"

    try:
        for database_name in sorted(local_names):
            # Cleanup must not run tenant schema migrations as a side effect.
            local_db = get_local_session(database_name, ensure_schema=False)
            local_db.info["super_admin"] = True
            local_db.info["auth_email"] = actor.email
            local_sessions.append(local_db)
            inspector = sa_inspect(local_db.get_bind())
            local_dialect = local_db.get_bind().dialect.name
            for table_name, candidates in local_refs.items():
                if not inspector.has_table(table_name):
                    continue
                columns = {column["name"]: column for column in inspector.get_columns(table_name)}
                if table_name == "audit_logs" and "metadata" in columns:
                    meta_filter = (
                        'CAST("metadata" AS TEXT) ILIKE :email_like ESCAPE \'\\\' OR CAST("metadata" AS TEXT) ILIKE :name_like ESCAPE \'\\\''
                        if local_dialect == "postgresql"
                        else 'LOWER(CAST("metadata" AS TEXT)) LIKE LOWER(:email_like) ESCAPE \'\\\' OR LOWER(CAST("metadata" AS TEXT)) LIKE LOWER(:name_like) ESCAPE \'\\\''
                    )
                    last_log_id = None
                    while True:
                        params_logs: dict[str, Any] = {"email_like": email_like, "name_like": name_like}
                        id_clause = ""
                        if last_log_id is not None:
                            id_clause = " AND id > :last_log_id"
                            params_logs["last_log_id"] = last_log_id
                        matching_logs = local_db.execute(
                            text(f'SELECT id, "metadata" FROM audit_logs WHERE ({meta_filter}){id_clause} ORDER BY id LIMIT 200'),
                            params_logs,
                        ).all()
                        if not matching_logs:
                            break
                        last_log_id = matching_logs[-1][0]
                        for log_id, details in matching_logs:
                            cleaned = anonymize(details)
                            if cleaned != details:
                                statement = text('UPDATE audit_logs SET "metadata" = :details WHERE id = :log_id')
                                statement = statement.bindparams(bindparam("details", type_=columns["metadata"]["type"]))
                                local_db.execute(statement, {"details": cleaned, "log_id": log_id})
                        if len(matching_logs) < 200:
                            break
                for column_name in candidates:
                    column = columns.get(column_name)
                    if not column or not column.get("nullable", True):
                        continue
                    if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", table_name) or not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", column_name):
                        continue
                    col_type = column["type"]
                    col_type_str = str(col_type).lower()
                    if isinstance(col_type, Integer):
                        if not str(target.id).isdigit():
                            continue
                        predicate = f'"{column_name}" = :user_id'
                        params = {"user_id": int(target.id)}
                    elif "uuid" in col_type_str:
                        try:
                            uuid_text = str(uuid.UUID(str(target.id)))
                        except ValueError:
                            continue
                        predicate = f'"{column_name}" = :user_id_text'
                        params = {"user_id_text": uuid_text}
                    else:
                        predicate = f'"{column_name}" IN (:user_id_text, :email)'
                        params = {"user_id_text": str(target.id), "email": target.email}
                    # security_scan: dynamic table/column identifiers passed strict regex checks above.
                    local_db.execute(text(f'UPDATE "{table_name}" SET "{column_name}" = NULL WHERE {predicate}'), params)

        conversation_ids = [row[0] for row in db.query(ChatbotConversation.id).filter(ChatbotConversation.user_id == target.id).all()]
        if conversation_ids:
            db.query(ChatbotMessage).filter(ChatbotMessage.conversation_id.in_(conversation_ids)).delete(synchronize_session=False)
            db.query(ChatbotConversation).filter(ChatbotConversation.id.in_(conversation_ids)).delete(synchronize_session=False)
        db.query(AuthSession).filter(AuthSession.user_id == target.id).delete(synchronize_session=False)
        db.query(UserPermission).filter(UserPermission.user_id == target.id).delete(synchronize_session=False)
        db.query(UserPermission).filter(UserPermission.granted_by == target.id).update({UserPermission.granted_by: None}, synchronize_session=False)
        db.query(AuditLog).filter(AuditLog.user_id == target.id).update({AuditLog.user_id: None}, synchronize_session=False)
        db.query(InventoryTransaction).filter(InventoryTransaction.user_id == target.id).update({InventoryTransaction.user_id: None}, synchronize_session=False)
        db.query(PurchaseOrder).filter(PurchaseOrder.created_by == target.id).update({PurchaseOrder.created_by: None}, synchronize_session=False)

        # Anonymize only matching audit_logs rows in keyset-paginated batches.
        last_event_id = None
        while True:
            event_query = db.query(AuditLog).filter(
                or_(
                    cast(AuditLog.payload, String).ilike(email_like, escape="\\"),
                    cast(AuditLog.payload, String).ilike(name_like, escape="\\"),
                )
            )
            if last_event_id is not None:
                event_query = event_query.filter(AuditLog.id > last_event_id)
            matching_events = event_query.order_by(AuditLog.id).limit(200).all()
            if not matching_events:
                break
            last_event_id = matching_events[-1].id
            for event in matching_events:
                if event.payload:
                    cleaned = anonymize(event.payload)
                    if cleaned != event.payload:
                        event.payload = cleaned
            if len(matching_events) < 200:
                break

        owned_businesses = db.query(Business).filter(func.lower(Business.owner_email) == target.email.lower()).all()
        for business in owned_businesses:
            business.owner_email = f"deleted-owner-{business.id}@deleted.invalid"

        audit(db, actor, "delete", "user", target.id, {"deleted_user_id": target.id})
        db.delete(target)
        for local_db in local_sessions:
            local_db.commit()
        db.commit()
    except HTTPException:
        db.rollback()
        for local_db in local_sessions:
            local_db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        for local_db in local_sessions:
            local_db.rollback()
        logger.exception("Could not safely remove account %s", parsed_user_id)
        raise HTTPException(503, "Could not safely remove this account from all registered databases") from exc
    finally:
        for local_db in local_sessions:
            local_db.close()
    return {"ok": True, "deleted_user_id": parsed_user_id}


@api.delete("/admin/businesses/{business_id}", status_code=200, tags=["administrator"])
def delete_admin_business(business_id: str, db: Session = Depends(get_db), actor: User = Depends(require_roles("admin"))):
    parsed_business_id = _parse_id(db, business_id, "business_id")
    business = db.query(Business).filter(Business.id == parsed_business_id).with_for_update().first()
    if not business:
        raise HTTPException(404, "Business not found")
    users = db.query(User).filter(User.business_id == parsed_business_id).all()
    user_ids = [user.id for user in users]
    local_database_name = business.local_database_name
    try:
        cleanup_tables = [table for table in Base.metadata.sorted_tables if table.name not in {"businesses", "users"}]
        primary_keys = {
            table: next(iter(table.primary_key.columns))
            for table in cleanup_tables
            if len(table.primary_key.columns) == 1
        }
        scoped_ids = {table: set() for table in primary_keys}
        for table in cleanup_tables:
            if table in scoped_ids and "business_id" in table.c:
                scoped_ids[table].update(db.execute(
                    select(primary_keys[table]).where(table.c.business_id == parsed_business_id)
                ).scalars())

        changed = True
        while changed:
            changed = False
            for table in cleanup_tables:
                primary_key = primary_keys.get(table)
                if primary_key is None:
                    continue
                for foreign_key in table.foreign_keys:
                    parent_ids = scoped_ids.get(foreign_key.column.table)
                    if not parent_ids:
                        continue
                    child_ids = set(db.execute(
                        select(primary_key).where(foreign_key.parent.in_(parent_ids))
                    ).scalars())
                    if not child_ids.issubset(scoped_ids[table]):
                        scoped_ids[table].update(child_ids)
                        changed = True

        for table in reversed(cleanup_tables):
            if scoped_ids.get(table):
                db.execute(table.delete().where(primary_keys[table].in_(scoped_ids[table])))
        if user_ids:
            db.query(AuthSession).filter(AuthSession.user_id.in_(user_ids)).delete(synchronize_session=False)
            db.query(UserPermission).filter(UserPermission.user_id.in_(user_ids)).delete(synchronize_session=False)
            db.query(UserPermission).filter(UserPermission.granted_by.in_(user_ids)).update({UserPermission.granted_by: None}, synchronize_session=False)
            db.query(ChatbotConversation).filter(ChatbotConversation.user_id.in_(user_ids)).delete(synchronize_session=False)
            db.query(AuditLog).filter(AuditLog.user_id.in_(user_ids)).update({AuditLog.user_id: None}, synchronize_session=False)
            db.query(InventoryTransaction).filter(InventoryTransaction.user_id.in_(user_ids)).update({InventoryTransaction.user_id: None}, synchronize_session=False)
            db.query(PurchaseOrder).filter(PurchaseOrder.created_by.in_(user_ids)).update({PurchaseOrder.created_by: None}, synchronize_session=False)
            db.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
        audit(db, actor, "delete", "business", business.id, {"name": business.name, "business_type": business.business_type})
        db.delete(business)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Could not safely remove business workspace %s", parsed_business_id)
        raise HTTPException(503, "Could not safely remove this business and its associated records") from exc

    # Drop the physical tenant database only AFTER the metadata deletion commits.
    from urllib.parse import urlparse
    from ..database_manager import is_single_database_mode
    if (
        not is_single_database_mode()
        and local_database_name
        and re.fullmatch(r"local_business_[a-f0-9-]+", local_database_name)
        and urlparse(engine.url.render_as_string(hide_password=True)).path.lstrip("/") not in {"postgres", "inventory_system", "admin_db"}
    ):
        from ..database_manager import get_engine_for_db
        try:
            tenant_engine = get_engine_for_db(local_database_name, ensure_schema=False)
            tenant_engine.dispose()
            postgres_engine = get_engine_for_db("postgres")
            with postgres_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                # security_scan: local_database_name is constrained by fullmatch to local_business_[a-f0-9-]+ above.
                connection.execute(text(f'DROP DATABASE IF EXISTS "{local_database_name}" WITH (FORCE)'))
        except Exception as drop_err:
            logger.warning("Could not drop physical database %s after commit: %s", local_database_name, drop_err)
    return {"ok": True, "deleted_business_id": parsed_business_id}


@api.get("/admin/activity", tags=["administrator"])
def admin_activity(limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    rows = db.query(AuditLog, User.full_name, User.email).outerjoin(User, AuditLog.user_id == User.id).order_by(AuditLog.created_at.desc()).limit(limit).all()
    return [{
        "id": event.id, "actor": full_name or "System", "actor_email": email or "",
        "action": event.action, "entity": event.entity, "entity_id": event.entity_id,
        "details": event.payload or {}, "created_at": event.created_at,
    } for event, full_name, email in rows]


@api.get("/categories", tags=["catalog"])
def list_categories(db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    return [{"id": c.id, "name": c.name, "is_grocery": c.is_grocery, "default_weight_unit": c.default_weight_unit,
             "default_weight_g": c.default_weight_g, "weight_increment_g": c.weight_increment_g,
             "minimum_weight_g": c.minimum_weight_g, "maximum_weight_g": c.maximum_weight_g}
            for c in db.query(Category).order_by(Category.name)]


@api.post("/categories", status_code=201, tags=["catalog"])
def create_category(body: CategoryInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    if db.query(Category).filter(func.lower(Category.name) == body.name.lower()).first():
        raise HTTPException(409, "Category already exists")
    category = Category(**body.model_dump())
    db.add(category)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Category already exists") from exc
    audit(db, user, "create", "category", category.id)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Category already exists") from exc
    return {"id": category.id, "name": category.name, **body.model_dump()}


@api.put("/categories/{category_id}", tags=["catalog"])
def update_category(category_id: int, body: CategoryInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    category = db.get(Category, category_id)
    if not category:
        raise HTTPException(404, "Category not found")
    duplicate = db.query(Category).filter(func.lower(Category.name) == body.name.lower(), Category.id != category_id).first()
    if duplicate:
        raise HTTPException(409, "Category already exists")
    for field, value in body.model_dump().items():
        setattr(category, field, value)
    audit(db, user, "update", "category", category.id)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Category already exists") from exc
    return {"id": category.id, **body.model_dump()}


@api.get("/suppliers", tags=["suppliers"])
def list_suppliers(db: Session = Depends(get_db), _: User = Depends(require_permission("suppliers.view"))):
    suppliers = db.query(Supplier).order_by(Supplier.name).all()
    product_counts = dict(
        db.query(Product.supplier_id, func.count(Product.id))
        .group_by(Product.supplier_id)
        .all()
    )
    return [
        {
            "id": s.id,
            "name": s.name,
            "email": s.email,
            "phone": s.phone,
            "gstin": s.gstin,
            "lead_time_days": s.lead_time_days,
            "minimum_order_quantity": s.minimum_order_quantity,
            "reliability_score": s.reliability_score,
            "product_count": int(product_counts.get(s.id, 0) or 0),
        }
        for s in suppliers
    ]


@api.post("/suppliers", status_code=201, tags=["suppliers"])
def create_supplier(body: SupplierInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    dup_query = db.query(Supplier.id).filter(func.lower(Supplier.name) == body.name.strip().lower())
    if user.business_id is not None:
        dup_query = dup_query.filter(Supplier.business_id == user.business_id)
    if dup_query.first():
        raise HTTPException(409, "A supplier with this name already exists.")
    values = body.model_dump()
    if user.business_id is not None:
        values["business_id"] = user.business_id
    supplier = Supplier(**values)
    db.add(supplier)
    try:
        db.flush()
        audit(db, user, "create", "supplier", supplier.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A supplier with this name already exists.") from exc
    return {"id": supplier.id, **body.model_dump()}


@api.put("/suppliers/{supplier_id}", tags=["suppliers"])
def update_supplier(supplier_id: str, body: SupplierInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    parsed_supplier_id = _parse_id(db, supplier_id, "supplier_id")
    supplier = db.get(Supplier, parsed_supplier_id)
    if not supplier: raise HTTPException(404, "Supplier not found")
    dup_query = db.query(Supplier.id).filter(
        func.lower(Supplier.name) == body.name.strip().lower(),
        Supplier.id != supplier.id,
    )
    if user.business_id is not None:
        dup_query = dup_query.filter(Supplier.business_id == user.business_id)
    if dup_query.first():
        raise HTTPException(409, "A supplier with this name already exists.")
    for field, value in body.model_dump().items(): setattr(supplier, field, value)
    audit(db, user, "update", "supplier", supplier.id)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A supplier with this name already exists.") from exc
    return {"id": supplier.id, **body.model_dump()}


@api.get("/products", tags=["products"])
def list_products(q: str | None = None, category_id: int | None = None, low_stock: bool = False, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    query = db.query(Product).options(joinedload(Product.category), joinedload(Product.supplier))
    if q:
        pattern = f"%{_escape_like(q.strip())}%"
        query = query.filter(or_(Product.name.ilike(pattern, escape="\\"), Product.sku.ilike(pattern, escape="\\")))
    if category_id: query = query.filter(Product.category_id == category_id)
    if low_stock: query = query.filter(*_low_stock_filters())
    total = query.count(); rows = query.order_by(Product.name).offset((page-1)*page_size).limit(page_size).all()
    return {"items": [product_data(p) for p in rows], "total": total, "page": page, "page_size": page_size}


def _next_product_sku(db: Session, business_id: Any) -> str:
    last_serial = db.query(func.max(cast(func.substr(Product.sku, 5), Numeric(50, 0)))).filter(
        Product.business_id == business_id, Product.sku.regexp_match(r"(?i)^SKU-[0-9]+$"),
    ).scalar()
    return f"SKU-{int(last_serial or 0) + 1:04d}"


@api.post("/products", status_code=201, tags=["products"])
def create_product(body: ProductInput, db: Session = Depends(get_db), user: User = Depends(require_permission("inventory.create"))):
    supplier_id = _parse_id(db, body.supplier_id, "supplier_id")
    category = db.get(Category, body.category_id)
    if not category or not db.get(Supplier, supplier_id): raise HTTPException(422, "Category or supplier does not exist")
    validate_product_weight(body, category)
    business_id = user.business_id
    if business_id is not None:
        db.query(Business).filter(Business.id == business_id).with_for_update().first()
    sku = _next_product_sku(db, business_id)
    values = body.model_dump(exclude={"sku"})
    values["supplier_id"] = supplier_id
    for optional_field in ("barcode", "mrp", "brand", "gst_percentage"):
        if optional_field not in body.model_fields_set:
            values.pop(optional_field, None)
    item = Product(**{**values, "sku": sku}); db.add(item); db.flush()
    if item.current_stock:
        record_inventory_movement(db, item, transaction_type="opening_balance", user=user,
                                  quantity_before=0, quantity_after=item.current_stock,
                                  source="product_create", note="Opening stock on product creation")
    if item.weight_stock_g:
        record_inventory_movement(db, item, transaction_type="opening_balance", user=user,
                                  weight_before_g=0, weight_after_g=item.weight_stock_g,
                                  source="product_create", note="Opening weight stock on product creation")
    audit(db, user, "create", "product", item.id); db.commit(); db.refresh(item); return product_data(item)


@api.get("/products/{product_id}", tags=["products"])
def get_product(product_id: int, db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    product = db.get(Product, product_id)
    if not product: raise HTTPException(404, "Product not found")
    payload = product_data(product)
    payload["batches"] = [{"id": b.id, "lot_number": b.lot_number, "quantity": b.quantity, "received_date": b.received_date, "expiry_date": b.expiry_date} for b in product.batches]
    return payload


@api.put("/products/{product_id}", tags=["products"])
def update_product(product_id: int, body: ProductInput, db: Session = Depends(get_db), user: User = Depends(require_permission("inventory.update"))):
    product = db.query(Product).filter(Product.id == product_id).with_for_update().first()
    if not product: raise HTTPException(404, "Product not found")
    category = db.get(Category, body.category_id)
    if not category: raise HTTPException(422, "Category does not exist")
    supplier_id = _parse_id(db, body.supplier_id, "supplier_id")
    if not db.get(Supplier, supplier_id):
        raise HTTPException(404, "Supplier not found in your business")
    validate_product_weight(body, category)
    old_stock = product.current_stock
    old_weight_stock = product.weight_stock_g
    values = body.model_dump(exclude={"sku"})
    values["supplier_id"] = supplier_id
    if "target_service_level" not in body.model_fields_set:
        values.pop("target_service_level", None)
    if "purchase_price" not in body.model_fields_set:
        values.pop("purchase_price", None)
    for optional_field in ("barcode", "mrp", "brand", "gst_percentage"):
        if optional_field not in body.model_fields_set:
            values.pop(optional_field, None)
    for field, value in values.items(): setattr(product, field, value)
    if old_stock != product.current_stock:
        record_inventory_movement(db, product, transaction_type="adjustment", user=user,
                                  quantity_before=old_stock, quantity_after=product.current_stock,
                                  source="product_update", note="Stock changed while updating product")
    if old_weight_stock != product.weight_stock_g:
        record_inventory_movement(db, product, transaction_type="adjustment", user=user,
                                  weight_before_g=old_weight_stock or 0, weight_after_g=product.weight_stock_g or 0,
                                  source="product_update", note="Weight stock changed while updating product")
    audit(db, user, "update", "product", product.id); db.commit(); db.refresh(product); return product_data(product)


@api.delete("/products/{product_id}", status_code=204, tags=["products"])
def archive_product(product_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    product = db.get(Product, product_id)
    if not product: raise HTTPException(404, "Product not found")
    product.status = "archived"; audit(db, user, "archive", "product", product.id); db.commit()


@api.post("/inventory/{product_id}/adjust", tags=["inventory"])
def adjust_stock(product_id: int, body: StockAdjustment, db: Session = Depends(get_db), user: User = Depends(require_permission("inventory.update"))):
    product = db.query(Product).filter(Product.id == product_id).with_for_update().first()
    if not product: raise HTTPException(404, "Product not found")
    if product.current_stock + body.quantity_delta < 0: raise HTTPException(422, "Adjustment would produce negative stock")
    stock_before = product.current_stock
    product.current_stock += body.quantity_delta
    tx = record_inventory_movement(db, product, transaction_type=body.transaction_type, user=user,
                                   quantity_before=stock_before, quantity_after=product.current_stock,
                                   source="manual_adjustment", note=body.note)
    audit(db, user, "stock_adjustment", "product", product.id, {"delta": body.quantity_delta, "type": body.transaction_type}); db.commit()
    return {"product_id": product_id, "current_stock": product.current_stock, "transaction_id": tx.id}


@api.post("/inventory/{product_id}/weight-adjust", tags=["inventory"])
def adjust_weight_stock(product_id: int, body: WeightStockAdjustment, db: Session = Depends(get_db), user: User = Depends(require_permission("inventory.update"))):
    product = db.query(Product).filter(Product.id == product_id).with_for_update().first()
    if not product: raise HTTPException(404, "Product not found")
    if not product.category or not product.category.is_grocery or not product.is_weight_based:
        raise HTTPException(422, "Weight stock adjustments are only available for weight-based grocery products")
    weight_before = product.weight_stock_g or 0
    new_balance = weight_before + body.weight_delta_g
    if new_balance < 0: raise HTTPException(422, "Adjustment would produce negative weight stock")
    product.weight_stock_g = new_balance
    tx = record_inventory_movement(db, product, transaction_type=body.transaction_type, user=user,
                                   weight_before_g=weight_before, weight_after_g=new_balance,
                                   source="manual_adjustment", note=body.note)
    audit(db, user, "weight_stock_adjustment", "product", product.id,
                      {"weight_delta_g": body.weight_delta_g, "type": body.transaction_type}); db.commit()
    return {"product_id": product_id, "weight_stock_g": product.weight_stock_g, "transaction_id": tx.id}


@api.get("/inventory/transactions", tags=["inventory"])
def list_transactions(product_id: int | None = None, limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    query = db.query(InventoryTransaction)
    if product_id: query = query.filter_by(product_id=product_id)
    return [{"id": t.id, "product_id": t.product_id, "quantity_delta": t.quantity_delta,
             "stock_before": t.stock_before, "stock_after": t.stock_after,
             "weight_delta_g": t.weight_delta_g, "weight_before_g": t.weight_before_g,
             "weight_after_g": t.weight_after_g, "transaction_type": t.transaction_type,
             "source": t.source, "reference_id": t.reference_id,
             "note": t.note, "created_at": t.created_at}
            for t in query.order_by(InventoryTransaction.created_at.desc(), InventoryTransaction.id.desc()).limit(limit)]


@api.post("/inventory/batches", status_code=201, tags=["inventory"])
def receive_batches(body: BulkBatchInput | BatchInput, db: Session = Depends(get_db), user: User = Depends(require_permission("inventory.create"))):
    items = body.batches if isinstance(body, BulkBatchInput) else [body]
    results = []
    for b in items:
        if b.expiry_date and b.received_date and b.expiry_date < b.received_date:
            raise HTTPException(422, f"Expiry date cannot be earlier than received date for lot {b.lot_number}")
        product = db.query(Product).filter(Product.id == b.product_id).with_for_update().first()
        if not product:
            raise HTTPException(404, f"Product {b.product_id} not found")
        if product.is_weight_based:
            raise HTTPException(422, f"Unit batches cannot be received for weight-based product {product.name}")
        batch = InventoryBatch(
            product_id=product.id,
            lot_number=b.lot_number,
            quantity=b.quantity,
            received_date=b.received_date,
            expiry_date=b.expiry_date
        )
        db.add(batch)
        stock_before = product.current_stock
        product.current_stock += b.quantity
        if b.expiry_date and (not product.expiry_date or b.expiry_date < product.expiry_date):
            product.expiry_date = b.expiry_date
        db.flush()
        record_inventory_movement(db, product, transaction_type="receipt", user=user,
                                  quantity_before=stock_before, quantity_after=product.current_stock,
                                  source="batch_receipt", reference_id=batch.id,
                                  note=f"Batch receipt lot {b.lot_number}")
        audit(db, user, "batch_received", "product", product.id, {"lot": b.lot_number, "quantity": b.quantity, "batch_id": batch.id})
        results.append({
            "id": batch.id,
            "product_id": product.id,
            "product_name": product.name,
            "lot_number": batch.lot_number,
            "quantity": batch.quantity,
            "received_date": batch.received_date,
            "expiry_date": batch.expiry_date,
            "current_stock": product.current_stock
        })
    db.commit()
    return results if isinstance(body, BulkBatchInput) else results[0]


@api.get("/inventory/batches", tags=["inventory"])
def list_batches(product_id: int | None = None, limit: int = Query(500, ge=1, le=2000), db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    query = db.query(InventoryBatch).options(joinedload(InventoryBatch.product))
    if product_id:
        query = query.filter_by(product_id=product_id)
    batches = query.order_by(InventoryBatch.expiry_date.asc().nullslast()).limit(limit).all()
    today = business_today()
    return [{
        "id": b.id,
        "product_id": b.product_id,
        "product_name": b.product.name if b.product else "Unknown",
        "lot_number": b.lot_number,
        "quantity": b.quantity,
        "received_date": b.received_date,
        "expiry_date": b.expiry_date,
        "days_remaining": (b.expiry_date - today).days if b.expiry_date else None,
        "status": "expired" if (b.expiry_date and b.expiry_date < today) else ("expiring" if (b.expiry_date and (b.expiry_date - today).days <= 7) else "good")
    } for b in batches]


@api.get("/checkout/products", tags=["checkout"])
def checkout_products(q: str = Query(default="", max_length=120), db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    query = db.query(Product).options(joinedload(Product.category)).filter(Product.status == "active")
    term = q.strip()
    if term:
        pattern = f"%{_escape_like(term)}%"
        query = query.filter(or_(Product.name.ilike(pattern, escape="\\"), Product.sku.ilike(pattern, escape="\\")))
    products = query.order_by(Product.name).limit(20).all()
    return [{"id": p.id, "name": p.name, "sku": p.sku, "price": float(p.price), "stock": p.current_stock,
             "expiry_date": p.expiry_date, "batch_number": None, "category_is_grocery": bool(p.category and p.category.is_grocery),
             "is_weight_based": bool(p.category and p.category.is_grocery and p.is_weight_based),
             "weight_unit": p.weight_unit or (p.category.default_weight_unit if p.category else "kg"),
             "default_weight_g": p.default_weight_g or (p.category.default_weight_g if p.category else 1000),
             "weight_increment_g": p.weight_increment_g or (p.category.weight_increment_g if p.category else 500),
             "minimum_weight_g": p.minimum_weight_g or (p.category.minimum_weight_g if p.category else 100),
             "maximum_weight_g": p.maximum_weight_g or (p.category.maximum_weight_g if p.category else 100000),
             "weight_stock_g": p.weight_stock_g} for p in products]


@api.get("/checkout/customer-history", tags=["checkout"])
def checkout_customer_history(phone: str = Query(min_length=5, max_length=40), db: Session = Depends(get_db), _: User = Depends(require_permission("sales.view"))):
    normalized = re.sub(r"\D", "", phone)
    if len(normalized) < 5:
        raise HTTPException(422, "Enter a valid customer phone number")
    if db.get_bind().dialect.name == "postgresql":
        transactions = (
            db.query(CheckoutTransaction)
            .options(joinedload(CheckoutTransaction.items))
            .filter(func.regexp_replace(CheckoutTransaction.customer_phone, r"\D", "", "g") == normalized)
            .order_by(CheckoutTransaction.created_at.desc())
            .limit(10)
            .all()
        )
    else:
        candidates = (
            db.query(CheckoutTransaction)
            .options(joinedload(CheckoutTransaction.items))
            .filter(CheckoutTransaction.customer_phone.is_not(None))
            .order_by(CheckoutTransaction.created_at.desc())
            .all()
        )
        transactions = [
            tx for tx in candidates
            if re.sub(r"\D", "", tx.customer_phone or "") == normalized
        ][:10]
    return [{"invoice_id": transaction.invoice_id, "customer_name": transaction.customer_name,
             "created_at": transaction.created_at, "total": float(transaction.total),
             "items": [{"name": item.product_name, "quantity": item.quantity, "total": float(item.line_total)} for item in transaction.items]} for transaction in transactions]


def checkout_data(transaction: CheckoutTransaction) -> dict:
    return {"invoice_id": transaction.invoice_id,
            "customer": {"name": transaction.customer_name, "phone": transaction.customer_phone, "customer_id": transaction.customer_id,
                         "prescribed_by": transaction.customer_prescribed_by, "address": transaction.customer_address},
            "business": {"name": transaction.business.name if transaction.business else "Stockwise AI",
                         "address": transaction.business.address if transaction.business else None,
                         "phone": transaction.business.phone if transaction.business else None,
                         "email": None},
            "items": [{"product_id": i.product_id, "name": i.product_name, "sku": i.product_sku, "quantity": i.quantity,
                       "unit_price": float(i.unit_price), "total": float(i.line_total), "selected_weight_g": i.selected_weight_g,
                       "weight_unit": i.weight_unit} for i in transaction.items],
            "subtotal": float(transaction.subtotal), "discount": float(transaction.discount), "tax": float(transaction.tax),
            "total": float(transaction.total), "payment_method": transaction.payment_method,
            "payment_status": transaction.payment_status, "created_at": transaction.created_at}


@api.post("/checkout/sales", status_code=201, tags=["checkout"])
def complete_checkout(body: CheckoutInput, db: Session = Depends(get_db), user: User = Depends(require_permission("sales.create"))):
    quantities: dict[int, int] = {}
    selected_weights: dict[int, int] = {}
    for item in body.items:
        quantities[item.product_id] = quantities.get(item.product_id, 0) + item.quantity
        if item.selected_weight_g is not None:
            if item.quantity != 1:
                raise HTTPException(422, "Weighted cart lines use a single line quantity; set the selected weight instead")
            selected_weights[item.product_id] = selected_weights.get(item.product_id, 0) + item.selected_weight_g
    try:
        products: dict[int, Product] = {}
        for product_id in sorted(quantities):
            product = db.get(Product, product_id)
            if not product or product.status != "active":
                raise HTTPException(422, f"Product {product_id} is unavailable")
            weighted = bool(product.category and product.category.is_grocery and product.is_weight_based)
            if weighted:
                if product_id not in selected_weights:
                    raise HTTPException(422, f"Select a weight for {product.name}")
                weight_g = selected_weights[product_id]
                minimum = product.minimum_weight_g or product.category.minimum_weight_g
                maximum = product.maximum_weight_g or product.category.maximum_weight_g
                if weight_g < minimum:
                    raise HTTPException(422, f"{product.name} must be sold in at least {minimum} g")
                if weight_g > maximum:
                    raise HTTPException(422, f"{product.name} exceeds the maximum sale weight of {maximum} g")
                if product.weight_stock_g is None or product.weight_stock_g < weight_g:
                    available_g = product.weight_stock_g or 0
                    raise HTTPException(422, f"Insufficient weight stock for {product.name}. Available: {available_g} g; requested: {weight_g} g")
            else:
                if product_id in selected_weights:
                    raise HTTPException(422, "Weight selection is allowed only for configured grocery products")
                if product.current_stock <= 0:
                    raise HTTPException(422, f"{product.name} is out of stock")
                if quantities[product_id] > product.current_stock:
                    raise HTTPException(422, f"Insufficient stock for {product.name}. Available: {product.current_stock}; requested: {quantities[product_id]}")
            if product.expiry_date and product.expiry_date < business_today():
                raise HTTPException(422, f"{product.name} is expired and cannot be sold")
            products[product_id] = product

        # Preserve per-line pricing (and enforce owner-only price override on every line).
        resolved_lines: list[dict[str, Any]] = []
        for item in body.items:
            product = products[item.product_id]
            weighted = item.product_id in selected_weights
            if weighted and item.selected_weight_g is None:
                raise HTTPException(422, f"Select a weight for {product.name}")
            if item.unit_price is not None and user.role not in {"admin", "business_owner"}:
                raise HTTPException(403, "Only a business owner can edit selling prices")
            price = Decimal(str(item.unit_price if item.unit_price is not None else product.price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if weighted:
                raw = price * Decimal(item.selected_weight_g) / Decimal(1000)
            else:
                raw = price * item.quantity
            line_total = raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            resolved_lines.append({
                "product": product,
                "product_id": item.product_id,
                "quantity": 1 if weighted else item.quantity,
                "selected_weight_g": item.selected_weight_g if weighted else None,
                "weight_unit": (item.weight_unit or "kg") if weighted else None,
                "unit_price": price,
                "line_total": line_total,
                "weighted": weighted,
            })

        subtotal_decimal = sum((line["line_total"] for line in resolved_lines), Decimal("0.00"))
        discount_decimal = Decimal(str(body.discount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        tax_decimal = Decimal(str(body.tax)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if discount_decimal > subtotal_decimal:
            raise HTTPException(422, "Discount cannot exceed the subtotal")
        total_decimal = subtotal_decimal - discount_decimal + tax_decimal
        if total_decimal < Decimal("0.00"):
            raise HTTPException(422, "Total cannot be negative")
        total = float(total_decimal)
        if body.payment_method == "cash":
            if body.amount_received is None:
                raise HTTPException(422, "Cash received must cover the total")
            received_decimal = Decimal(str(body.amount_received)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if received_decimal < total_decimal:
                raise HTTPException(422, "Cash received must cover the total")

        stock_snapshots: dict[int, tuple[int, int]] = {}
        weight_snapshots: dict[int, tuple[int, int]] = {}
        for product_id, quantity in sorted(quantities.items()):
            weighted = product_id in selected_weights
            if weighted:
                weight_g = selected_weights[product_id]
                new_weight = db.execute(update(Product).where(Product.id == product_id, Product.weight_stock_g >= weight_g,
                                  Product.status == "active", Product.category_id.in_(db.query(Category.id).filter(Category.is_grocery.is_(True))), Product.is_weight_based.is_(True),
                                  or_(Product.expiry_date.is_(None), Product.expiry_date >= business_today()))
                                  .values(weight_stock_g=Product.weight_stock_g - weight_g)
                                  .returning(Product.weight_stock_g).execution_options(synchronize_session=False)).scalar_one_or_none()
                if new_weight is not None:
                    weight_snapshots[product_id] = (int(new_weight) + weight_g, int(new_weight))
            else:
                new_stock = db.execute(update(Product).where(Product.id == product_id, Product.current_stock >= quantity,
                                  Product.status == "active", or_(Product.expiry_date.is_(None), Product.expiry_date >= business_today()))
                                  .values(current_stock=Product.current_stock - quantity)
                                  .returning(Product.current_stock).execution_options(synchronize_session=False)).scalar_one_or_none()
                if new_stock is not None:
                    stock_snapshots[product_id] = (int(new_stock) + quantity, int(new_stock))
            if product_id not in (weight_snapshots if weighted else stock_snapshots):
                raise HTTPException(409, f"Stock changed while completing checkout for {products[product_id].name}. Refresh and try again.")

        transaction = CheckoutTransaction(invoice_id=f"PENDING-{uuid.uuid4().hex}", customer_name=body.customer_name.strip() or "Walk-in Customer",
                    customer_phone=body.customer_phone, customer_id=body.customer_id, subtotal=float(subtotal_decimal),
                    customer_prescribed_by=body.customer_prescribed_by, customer_address=body.customer_address,
                    discount=float(discount_decimal), tax=float(tax_decimal), total=total, payment_method=body.payment_method, payment_status="PAID")
        db.add(transaction)
        db.flush()
        transaction.invoice_id = f"INV-{_utcnow():%Y%m%d}-{transaction.id:03d}"
        discount_ratio_dec = (discount_decimal / subtotal_decimal) if subtotal_decimal else Decimal("0")
        discount_ratio = float(discount_ratio_dec)

        for line in resolved_lines:
            product = line["product"]
            line_total_dec: Decimal = line["line_total"]
            discounted_rev = (line_total_dec * (Decimal("1") - discount_ratio_dec)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            db.add(CheckoutItem(
                transaction_id=transaction.id,
                product_id=line["product_id"],
                product_name=product.name,
                product_sku=product.sku,
                quantity=line["quantity"],
                unit_price=float(line["unit_price"]),
                line_total=float(line_total_dec),
                selected_weight_g=line["selected_weight_g"],
                weight_unit=line["weight_unit"],
            ))
            db.add(Sale(
                date=business_today(),
                product_id=line["product_id"],
                quantity_sold=line["quantity"],
                unit_price=float(line["unit_price"]),
                discount=discount_ratio,
                revenue=float(discounted_rev),
                channel="store",
                location="Main Store",
                data_source="checkout",
            ))

        for product_id in sorted(quantities):
            product = products[product_id]
            weighted = product_id in selected_weights
            movement_args = (
                {"weight_before_g": weight_snapshots[product_id][0], "weight_after_g": weight_snapshots[product_id][1]}
                if weighted else
                {"quantity_before": stock_snapshots[product_id][0], "quantity_after": stock_snapshots[product_id][1]}
            )
            record_inventory_movement(
                db, product, transaction_type="sale", user=user, source="checkout",
                reference_id=transaction.invoice_id,
                note=(f"Invoice {transaction.invoice_id} · {selected_weights[product_id]} g" if weighted else f"Invoice {transaction.invoice_id}"),
                **movement_args,
            )
        audit(db, user, "create", "checkout", transaction.invoice_id, {"total": total, "items": len(resolved_lines)})
        db.commit()
        db.refresh(transaction)
        return checkout_data(transaction)
    except Exception:
        db.rollback()
        raise


@api.get("/checkout/invoices/{invoice_id}", tags=["checkout"])
def get_checkout_invoice(invoice_id: str, db: Session = Depends(get_db), _: User = Depends(require_permission("sales.view"))):
    transaction = db.query(CheckoutTransaction).filter_by(invoice_id=invoice_id).first()
    if not transaction:
        raise HTTPException(404, "Invoice not found")
    return checkout_data(transaction)


@api.get("/sales", tags=["sales"])
def list_sales(product_id: int | None = None, start: date | None = None, end: date | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), db: Session = Depends(get_db), _: User = Depends(require_permission("sales.view"))):
    query = db.query(Sale)
    if product_id: query = query.filter_by(product_id=product_id)
    if start: query = query.filter(Sale.date >= start)
    if end: query = query.filter(Sale.date <= end)
    total = query.count(); rows = query.order_by(Sale.date.desc(), Sale.id.desc()).offset((page-1)*page_size).limit(page_size).all()
    return {"items": [sale_data(s) for s in rows], "total": total, "page": page, "page_size": page_size}


@api.get("/sales/daily", tags=["sales"])
def daily_sales(start: date | None = None, end: date | None = None, product_id: int | None = None,
                page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500),
                db: Session = Depends(get_db), _: User = Depends(require_permission("sales.view"))):
    """Aggregate transaction rows at business, date, SKU, and location grain."""
    if start and end and start > end:
        raise HTTPException(422, "Start date must be on or before end date")
    quantity = func.sum(Sale.quantity_sold)
    grouped = db.query(
        Sale.date.label("date"), Sale.business_id.label("business_id"), Sale.product_id.label("product_id"),
        Product.sku.label("sku"), Product.name.label("product_name"), Category.name.label("category"),
        Sale.location.label("store_id"), Business.business_type.label("business_type"), Sale.data_source.label("data_source"),
        quantity.label("quantity_sold"),
        (func.sum(Sale.unit_price * Sale.quantity_sold) / func.nullif(quantity, 0)).label("selling_price"),
        (func.sum(Sale.discount * Sale.quantity_sold) / func.nullif(quantity, 0)).label("discount"),
        func.sum(Sale.revenue).label("revenue"),
        func.max(case((Sale.promotion.is_(True), 1), else_=0)).label("promotion_flag"),
        Product.lead_time_days.label("supplier_lead_time"),
    ).join(Product, Sale.product_id == Product.id).join(Category, Product.category_id == Category.id).outerjoin(
        Business, Sale.business_id == Business.id
    )
    if product_id is not None:
        grouped = grouped.filter(Sale.product_id == product_id)
    if start:
        grouped = grouped.filter(Sale.date >= start)
    if end:
        grouped = grouped.filter(Sale.date <= end)
    grouped = grouped.group_by(
        Sale.date, Sale.business_id, Sale.product_id, Product.sku, Product.name, Category.name,
        Sale.location, Business.business_type, Sale.data_source, Product.lead_time_days,
    )
    total = grouped.count()
    rows = grouped.order_by(Sale.date, Product.sku, Sale.location).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "items": [{
            "date": row.date, "business_id": row.business_id, "store_id": row.store_id,
            "data_source": row.data_source,
            "sku": row.sku, "product_id": row.product_id, "product_name": row.product_name,
            "category": row.category, "quantity_sold": int(row.quantity_sold or 0),
            "selling_price": float(row.selling_price or 0), "purchase_price": None,
            "discount": float(row.discount or 0), "revenue": float(row.revenue or 0),
            "available_stock": None, "stockout_flag": None,
            "supplier_lead_time": row.supplier_lead_time,
            "promotion_flag": bool(row.promotion_flag), "business_type": row.business_type,
            "historical_stock_metadata_available": False,
        } for row in rows],
        "total": total, "page": page, "page_size": page_size,
        "grain": ["business_id", "date", "product_id", "store_id", "data_source"],
    }


@api.get("/sales/data-quality", tags=["sales"])
def sales_data_quality(db: Session = Depends(get_db), _: User = Depends(require_permission("sales.view"))):
    """Report sales validity and daily-panel coverage for the active business."""
    sales_summary = db.query(
        func.count(Sale.id).label("rows"), func.min(Sale.date).label("first_sale_day"),
        func.max(Sale.date).label("last_sale_day"), func.count(func.distinct(Sale.product_id)).label("skus"),
        func.sum(case((Sale.quantity_sold <= 0, 1), else_=0)).label("nonpositive_quantity_rows"),
        func.sum(case(((Sale.unit_price < 0) | (Sale.revenue < 0), 1), else_=0)).label("negative_money_rows"),
        func.sum(case((Sale.business_id.is_(None), 1), else_=0)).label("missing_business_rows"),
    ).one()
    source_counts = db.query(Sale.data_source, func.count(Sale.id)).group_by(Sale.data_source).order_by(Sale.data_source).all()
    product_summary = db.query(
        func.count(Product.id).label("rows"),
        func.sum(case((func.trim(Product.sku) == "", 1), else_=0)).label("blank_sku_rows"),
        func.sum(case((Product.current_stock < 0, 1), else_=0)).label("negative_stock_rows"),
    ).one()
    coverage_rows = db.query(
        Sale.product_id, Product.sku, func.min(Sale.date), func.max(Sale.date),
        func.count(func.distinct(Sale.date)),
    ).join(Product, Sale.product_id == Product.id).group_by(Sale.product_id, Product.sku).all()
    coverage = []
    for product_id, sku, first_day, last_day, observed_days in coverage_rows:
        span = (last_day - first_day).days + 1
        coverage.append({
            "product_id": product_id, "sku": sku, "first_sale_day": first_day, "last_sale_day": last_day,
            "observed_days": observed_days, "unobserved_calendar_days": max(0, span - observed_days),
        })
    movement_rows = db.query(func.count(InventoryTransaction.id)).scalar() or 0
    movement_snapshots_missing = db.query(func.count(InventoryTransaction.id)).filter(
        InventoryTransaction.stock_before.is_(None), InventoryTransaction.weight_before_g.is_(None),
    ).scalar() or 0
    return {
        "sales": {
            "rows": int(sales_summary.rows or 0), "skus": int(sales_summary.skus or 0),
            "first_sale_day": sales_summary.first_sale_day, "last_sale_day": sales_summary.last_sale_day,
            "nonpositive_quantity_rows": int(sales_summary.nonpositive_quantity_rows or 0),
            "negative_money_rows": int(sales_summary.negative_money_rows or 0),
            "missing_business_rows": int(sales_summary.missing_business_rows or 0),
            "rows_by_source": {source: int(count) for source, count in source_counts},
        },
        "products": {
            "rows": int(product_summary.rows or 0),
            "blank_sku_rows": int(product_summary.blank_sku_rows or 0),
            "negative_stock_rows": int(product_summary.negative_stock_rows or 0),
        },
        "sku_calendar_coverage": coverage,
        "inventory_movements": {
            "rows": int(movement_rows), "rows_without_balance_snapshots": int(movement_snapshots_missing),
        },
        "limitations": [
            "A missing sales date may mean zero demand, closure, or stockout; the source does not identify which.",
            "Historical available stock, stockout status, and purchase cost are not recorded on sales rows.",
            "Pre-migration stock movements retain their delta but cannot be backfilled with trustworthy balances.",
        ],
    }


@api.post("/sales", status_code=201, tags=["sales"])
def create_sale(body: SaleInput, db: Session = Depends(get_db), user: User = Depends(require_permission("sales.create"))):
    product = db.query(Product).filter(Product.id == body.product_id).with_for_update().first()
    if not product: raise HTTPException(422, "Product does not exist")
    if product.current_stock < body.quantity_sold: raise HTTPException(422, "Insufficient stock")
    stock_before = product.current_stock
    product.current_stock -= body.quantity_sold
    revenue = (Decimal(body.quantity_sold) * Decimal(str(body.unit_price)) *
               (Decimal(1) - Decimal(str(body.discount)))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sale = Sale(**body.model_dump(), revenue=revenue)
    db.add(sale); db.flush()
    record_inventory_movement(db, product, transaction_type="sale", user=user,
                              quantity_before=stock_before, quantity_after=product.current_stock,
                              source="manual_sale", reference_id=sale.id,
                              note=f"Sale {body.date}")
    audit(db, user, "create", "sale", sale.id)
    db.commit(); db.refresh(sale); return sale_data(sale)


@api.get("/sales/export", tags=["sales"])
def export_sales(db: Session = Depends(get_db), _: User = Depends(require_permission("sales.view"))):
    fieldnames = ["date", "product_id", "quantity_sold", "unit_price", "discount", "promotion", "holiday", "channel", "location", "revenue", "data_source"]

    def iter_csv():
        buffer = StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        for sale in db.query(Sale).order_by(Sale.date).yield_per(500):
            row = {
                k: _csv_safe(v.isoformat() if hasattr(v, "isoformat") else v)
                for k, v in sale_data(sale).items()
                if k != "id"
            }
            writer.writerow(row)
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)

    return StreamingResponse(iter_csv(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=sales.csv"})


@api.post("/sales/import", tags=["sales"])
async def import_sales(file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(require_permission("sales.create"))):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(422, "Upload a CSV file")
    raw = await file.read(MAX_SALES_IMPORT_BYTES + 1)
    if len(raw) > MAX_SALES_IMPORT_BYTES:
        raise HTTPException(413, f"CSV file exceeds maximum allowed size of {MAX_SALES_IMPORT_BYTES // (1024 * 1024)} MB")
    return await run_in_threadpool(_import_sales_rows, raw, db, user)


def _import_sales_rows(raw: bytes, db: Session, user: User):
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "CSV file must be valid UTF-8 text") from exc

    reader = csv.DictReader(decoded.splitlines())
    rows = []
    product_ids = set()
    for line, row in enumerate(reader, start=2):
        if line - 1 > MAX_SALES_IMPORT_ROWS:
            raise HTTPException(422, f"CSV exceeds maximum allowed row count ({MAX_SALES_IMPORT_ROWS})")
        rows.append((line, row))
        try:
            product_id = int(row["product_id"])
            if product_id > 0:
                product_ids.add(product_id)
        except (KeyError, ValueError, TypeError):
            pass  # Report invalid IDs with the other row errors below.
    products = {}
    ids = list(product_ids)
    for offset in range(0, len(ids), 500):
        for product in db.query(Product).filter(Product.id.in_(ids[offset:offset + 500])).all():
            products[str(product.id)] = product
    pending = []
    errors = []
    error_count = 0
    for line, row in rows:
        if line - 1 > MAX_SALES_IMPORT_ROWS:
            raise HTTPException(422, f"CSV exceeds maximum allowed row count ({MAX_SALES_IMPORT_ROWS})")
        try:
            product_id = int(row["product_id"])
            product = products.get(str(product_id))
            quantity = int(row["quantity_sold"])
            if not product:
                raise ValueError("Unknown product_id")
            unit_price = Decimal(str(row["unit_price"]))
            discount = Decimal(str(row.get("discount") or 0))
            if quantity <= 0 or not unit_price.is_finite() or unit_price < 0 or not discount.is_finite() or not 0 <= discount <= 1:
                raise ValueError("Quantity must be positive, price non-negative, and discount between 0 and 1")
            sale = Sale(
                business_id=product.business_id,
                date=date.fromisoformat(row["date"]),
                product_id=product.id,
                quantity_sold=quantity,
                unit_price=unit_price,
                discount=float(discount),
                promotion=parse_csv_flag(row.get("promotion")),
                holiday=parse_csv_flag(row.get("holiday")),
                channel=row.get("channel", "store"),
                location=row.get("location", "Main Store"),
                revenue=(quantity * unit_price * (1 - discount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                data_source="csv_import",
            )
            pending.append(sale)
        except (KeyError, ValueError, TypeError, ArithmeticError, HTTPException) as exc:
            error_count += 1
            if len(errors) < 100:
                errors.append({"line": line, "error": str(exc.detail if isinstance(exc, HTTPException) else exc)})
    if error_count:
        return {"inserted": 0, "total_errors": error_count, "errors": errors}
    db.add_all(pending)
    inserted = len(pending)
    audit(db, user, "import", "sales", "csv", {"inserted": inserted, "errors": 0})
    db.commit()
    return {"inserted": inserted, "total_errors": 0, "errors": []}


@api.get("/forecasts/{product_id}/series", tags=["forecasts"])
def forecast_series(product_id: int, history_days: int = Query(30, ge=7, le=365), db: Session = Depends(get_db), _: User = Depends(require_permission("ai.forecast"))):
    product = db.get(Product, product_id)
    if not product: raise HTTPException(404, "Product not found")
    start = business_today() - timedelta(days=history_days)
    actual = db.query(Sale.date, func.sum(Sale.quantity_sold)).filter(Sale.product_id == product_id, Sale.date >= start).group_by(Sale.date).order_by(Sale.date).all()
    forecast = db.query(Forecast).filter(Forecast.product_id == product_id, Forecast.forecast_date > business_today()).order_by(Forecast.forecast_date).all()
    return {"product": product.name, "actual": [{"date": d, "quantity": q} for d, q in actual], "forecast": [{"date": f.forecast_date, "quantity": f.predicted_quantity} for f in forecast]}


@api.post("/insights/refresh", tags=["insights"])
def refresh_insights(db: Session = Depends(get_db), _: User = Depends(require_roles("admin", "business_owner"))):
    refresh_operational_insights(db); return {"status": "refreshed", "as_of": _utcnow()}


@api.get("/dashboard", tags=["analytics"])
def dashboard(start: date | None = None, end: date | None = None, category_id: int | None = None, db: Session = Depends(get_db), _: User = Depends(require_permission("reports.view"))):
    end = end or business_today(); start = start or (end - timedelta(days=30))
    if start > end:
        raise HTTPException(400, "Start date must be on or before end date")
    product_query = db.query(Product).filter(Product.status == "active")
    if category_id is not None:
        product_query = product_query.filter(Product.category_id == category_id)
    product_ids = product_query.with_entities(Product.id).subquery()
    scope = select(product_ids.c.id)
    today = business_today()
    total_products, low_stock, expiring, inventory_value = product_query.with_entities(
        func.count(Product.id),
        func.coalesce(func.sum(case((_low_stock_filters()[0] & _low_stock_filters()[1] & _low_stock_filters()[2], 1), else_=0)), 0),
        func.coalesce(func.sum(case((Product.expiry_date <= today + timedelta(days=7), 1), else_=0)), 0),
        func.coalesce(func.sum(Product.current_stock * Product.price), 0),
    ).one()
    sales_query = db.query(Sale).filter(Sale.date >= start, Sale.date <= end, Sale.product_id.in_(scope))
    revenue = float(sales_query.with_entities(func.coalesce(func.sum(Sale.revenue), 0)).scalar() or 0)
    forecast_totals = db.query(
        Forecast.product_id, func.sum(Forecast.predicted_quantity)
    ).filter(
        Forecast.product_id.in_(scope),
        Forecast.forecast_date > today, Forecast.forecast_date <= today + timedelta(days=7),
    ).group_by(Forecast.product_id).subquery()
    recent_sales = db.query(
        Sale.product_id, func.sum(Sale.quantity_sold)
    ).filter(
        Sale.product_id.in_(scope),
        Sale.date >= today - timedelta(days=28), Sale.date <= today,
    ).group_by(Sale.product_id).subquery()
    expected = ceil(float(db.query(func.coalesce(func.sum(
        func.coalesce(forecast_totals.c[1], recent_sales.c[1] / 4.0, 0)
    ), 0)).select_from(Product)
      .outerjoin(forecast_totals, forecast_totals.c.product_id == Product.id)
      .outerjoin(recent_sales, recent_sales.c.product_id == Product.id)
      .filter(Product.id.in_(scope)).scalar() or 0))
    waste_value = db.query(func.coalesce(func.sum(WastePrediction.estimated_value), 0)).filter(
        WastePrediction.calculated_for == today, WastePrediction.product_id.in_(scope)
    ).scalar()
    reorders = db.query(ReorderRecommendation).filter(
        ReorderRecommendation.status == "draft", ReorderRecommendation.product_id.in_(scope)
    ).count()
    trend = sales_query.with_entities(
        Sale.date, func.sum(Sale.revenue), func.sum(Sale.quantity_sold)
    ).group_by(Sale.date).order_by(Sale.date).all()
    by_category = db.query(Category.name, func.sum(Sale.revenue)).join(
        Product, Product.category_id == Category.id
    ).join(Sale, Sale.product_id == Product.id).filter(
        Sale.date >= start, Sale.date <= end, Product.id.in_(scope)
    ).group_by(Category.name).all()
    return {
        "last_updated": _utcnow(),
        "range": {"start": start, "end": end},
        "kpis": {
            "total_products": int(total_products),
            "low_stock_products": int(low_stock),
            "expiring_soon_products": int(expiring),
            "predicted_waste_value": round(float(waste_value or 0), 2),
            "expected_demand": expected,
            "recommended_orders": reorders,
            "revenue": round(revenue, 2),
            "inventory_value": round(float(inventory_value or 0), 2),
        },
        "sales_trend": [{"date": d, "revenue": float(r), "units": int(u)} for d, r, u in trend],
        "category_sales": [{"name": n, "value": float(v)} for n, v in by_category],
    }


@api.get("/analytics/suppliers", tags=["analytics"])
def supplier_analytics(db: Session = Depends(get_db), _: User = Depends(require_permission("reports.view"))):
    suppliers = db.query(Supplier).order_by(Supplier.name).all()
    product_counts = dict(
        db.query(Product.supplier_id, func.count(Product.id))
        .group_by(Product.supplier_id)
        .all()
    )
    open_order_counts = dict(
        db.query(PurchaseOrder.supplier_id, func.count(PurchaseOrder.id))
        .filter(PurchaseOrder.status.in_(["draft", "approved", "ordered"]))
        .group_by(PurchaseOrder.supplier_id)
        .all()
    )
    return [
        {
            "supplier": s.name,
            "lead_time_days": s.lead_time_days,
            "reliability_score": s.reliability_score,
            "products": int(product_counts.get(s.id, 0) or 0),
            "open_orders": int(open_order_counts.get(s.id, 0) or 0),
        }
        for s in suppliers
    ]


@api.get("/forecasts/engine-status", tags=["forecasts"])
def forecast_engine_status(_: User = Depends(require_permission("ai.forecast"))):
    return get_forecast_engine_status()


@api.get("/forecasts", tags=["forecasts"])
def list_forecasts(
    horizon_days: int = Query(default=14, ge=1, le=60),
    product_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("ai.forecast"))
):
    today = business_today()
    end_date = today + timedelta(days=horizon_days)
    query = (
        db.query(Forecast, Product)
        .join(Product, Product.id == Forecast.product_id)
        .filter(Forecast.forecast_date > today, Forecast.forecast_date <= end_date)
    )
    if product_id:
        query = query.filter(Forecast.product_id == product_id)

    horizon_pairs = query.filter(Forecast.horizon_days == horizon_days).order_by(Forecast.forecast_date.asc()).limit(2000).all()
    pairs = horizon_pairs if horizon_pairs else query.order_by(Forecast.forecast_date.asc()).limit(2000).all()

    if (not pairs or (product_id and len(pairs) < horizon_days)) and product_id:
        p_obj = db.get(Product, product_id)
        if p_obj:
            generated_rows = forecast_product(db, p_obj, horizon_days, persist=False)
            pairs = [(f, p_obj) for f in generated_rows]

    return [
        {
            "id": f.id,
            "product_id": f.product_id,
            "product_name": p.name if p else f"Product #{f.product_id}",
            "sku": p.sku if p else "—",
            "current_stock": int(p.current_stock or 0) if p else 0,
            "reorder_point": int(p.reorder_point or 0) if p else 0,
            "unit": (p.unit or "unit") if p else "unit",
            "forecast_date": f.forecast_date.isoformat() if f.forecast_date else None,
            "predicted_quantity": float(f.predicted_quantity),
            "horizon_days": f.horizon_days,
            "model_name": f.model_name,
            "model_version": f.model_version,
            "created_at": f.created_at.isoformat() if f.created_at else None,
        }
        for f, p in pairs
    ]


@api.post("/forecasts/generate", tags=["forecasts"])
@limiter.limit("10/minute")
def generate_forecasts(
    request: Request,
    body: ForecastRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("ai.forecast")),
):
    horizon = body.horizon_days or 14
    if body.product_id is not None:
        product = db.get(Product, body.product_id)
        if not product:
            raise HTTPException(404, "Product not found")
        products = [product]
    else:
        products = db.query(Product).filter(Product.status == "active").all()

    generated = []
    for p in products:
        generated.extend(forecast_product(db, p, horizon_days=horizon, persist=True, commit=False))

    models = sorted({row.model_name for row in generated})
    total_generated = len(generated)
    audit(
        db,
        user,
        "generate_forecasts",
        "forecasts",
        "batch",
        {"horizon_days": horizon, "products_count": len(products), "records_generated": total_generated},
    )
    db.commit()
    return {
        "generated": total_generated,
        "forecasts_generated": total_generated,
        "horizon_days": horizon,
        "models": models,
    }


@api.get("/waste", tags=["waste"])
def list_waste(risk: str | None = None, db: Session = Depends(get_db), _: User = Depends(require_permission("ai.waste_analysis"))):
    query = db.query(WastePrediction).filter(WastePrediction.calculated_for == business_today())
    if risk:
        query = query.filter(WastePrediction.risk_level == risk.upper())
    rows = query.order_by(WastePrediction.estimated_value.desc()).all()
    product_ids = {w.product_id for w in rows}
    products = {p.id: p for p in db.query(Product).filter(Product.id.in_(product_ids)).all()} if product_ids else {}
    return [
        {
            "id": w.id,
            "product_id": w.product_id,
            "product_name": products[w.product_id].name if w.product_id in products else f"Product #{w.product_id}",
            "risk_level": w.risk_level,
            "units_at_risk": w.units_at_risk,
            "estimated_value": float(w.estimated_value),
            "recommendation": w.recommendation,
        }
        for w in rows
    ]


@api.get("/expiry", tags=["expiry"])
def list_expiry(days: int = Query(7, ge=0, le=365), db: Session = Depends(get_db), _: User = Depends(require_permission("inventory.view"))):
    cutoff = business_today() + timedelta(days=days)
    rows = db.query(Product).filter(Product.expiry_date.is_not(None), Product.expiry_date <= cutoff).order_by(Product.expiry_date).all()
    return [{"product_id": p.id, "product_name": p.name, "expiry_date": p.expiry_date, "days_remaining": (p.expiry_date-business_today()).days, "status": "expired" if p.expiry_date < business_today() else "expiring", "current_stock": p.current_stock} for p in rows]


@api.get("/reorders", tags=["reorders"])
def list_reorders(status_filter: str = "draft", db: Session = Depends(get_db), _: User = Depends(require_permission("reorder.view"))):
    normalized_status = status_filter.strip().lower()
    if normalized_status not in VALID_REORDER_STATUSES:
        raise HTTPException(422, f"Invalid status filter. Allowed values: {', '.join(sorted(VALID_REORDER_STATUSES))}")
    rows = db.query(ReorderRecommendation).filter_by(status=normalized_status).order_by(ReorderRecommendation.created_at.desc()).all()
    product_ids = {r.product_id for r in rows}
    products = {p.id: p for p in db.query(Product).filter(Product.id.in_(product_ids)).all()} if product_ids else {}
    result = []
    for r in rows:
        product = products.get(r.product_id)
        result.append({
            "id": r.id,
            "product_id": r.product_id,
            "product_name": product.name if product else f"Product #{r.product_id}",
            "current_stock": product.current_stock if product else 0,
            "reorder_point": product.reorder_point if product else 0,
            "safety_stock": product.safety_stock if product else 0,
            "lead_time_days": product.lead_time_days if product else 0,
            "forecast_demand": r.forecast_demand,
            "recommended_quantity": r.recommended_quantity,
            "explanation": r.explanation,
            "status": r.status,
        })
    return result


@api.post("/reorders/{recommendation_id}/action", tags=["reorders"])
def act_reorder(recommendation_id: int, body: ReorderAction, db: Session = Depends(get_db), user: User = Depends(require_permission("reorder.update"))):
    row = db.get(ReorderRecommendation, recommendation_id)
    if not row: raise HTTPException(404, "Recommendation not found")
    if row.status != "draft": raise HTTPException(409, "Only draft recommendations can be actioned")
    row.status = body.status; audit(db, user, body.status, "reorder_recommendation", row.id); db.commit(); return {"id": row.id, "status": row.status}


@api.post("/what-if", tags=["analytics"])
def what_if(body: WhatIfRequest, db: Session = Depends(get_db), _: User = Depends(require_permission("ai.business_insights"))):
    product = db.get(Product, body.product_id)
    if not product: raise HTTPException(404, "Product not found")
    lead_time = max(1, body.lead_time_days if body.lead_time_days is not None else product.lead_time_days)
    shelf = max(0, (product.expiry_date - business_today()).days) if product.expiry_date else 365
    shelf_span = min(30, shelf)
    if _forecast_sum_readonly is _default_forecast_sum_readonly:
        max_horizon = max(lead_time, shelf_span)
        forecast_rows = forecast_product(db, product, max_horizon, persist=False)
        daily_preds = [float(row.predicted_quantity) for row in forecast_rows]
        normal_demand = int(ceil(sum(daily_preds[:lead_time])))
        shelf_base = int(ceil(sum(daily_preds[:shelf_span]))) if shelf_span > 0 else 0
    else:
        normal_demand = _forecast_sum_readonly(db, product, lead_time)
        shelf_base = normal_demand if shelf_span == lead_time else (_forecast_sum_readonly(db, product, shelf_span) if shelf_span > 0 else 0)
    demand_multiplier = (1 + body.demand_change_pct / 100) * (1.15 if body.promotion else 1)
    demand = round(normal_demand * demand_multiplier)
    current_stock_val = float(product.current_stock or 0)
    order = max(0, demand + (product.safety_stock or 0) - current_stock_val)
    shelf_demand = round(shelf_base * demand_multiplier)
    waste_units = max(0.0, current_stock_val - shelf_demand)
    return {
        "product": product.name,
        "scenario": body.model_dump(),
        "promotion_applied": body.promotion,
        "forecast_demand_during_lead_time": demand,
        "stockout_risk": "HIGH" if current_stock_val < demand else "LOW",
        "waste_risk": "HIGH" if current_stock_val and waste_units / current_stock_val > .5 else ("MEDIUM" if waste_units else "LOW"),
        "recommended_order": int(order),
        "projected_price": round(float(product.price or 0) * (1 + body.price_change_pct / 100), 2),
    }


@api.get("/purchase-orders", tags=["purchase orders"])
def list_pos(db: Session = Depends(get_db), _: User = Depends(require_permission("orders.view"))):
    rows = db.query(PurchaseOrder).options(joinedload(PurchaseOrder.supplier), joinedload(PurchaseOrder.items)).order_by(PurchaseOrder.created_at.desc()).all()
    product_ids = {item.product_id for po in rows for item in po.items}
    products = {p.id: p for p in db.query(Product).filter(Product.id.in_(product_ids)).all()} if product_ids else {}
    return [
        {
            "id": po.id,
            "po_number": f"PO-{str(po.id)[:8].upper()}",
            "supplier_id": po.supplier_id,
            "supplier_name": po.supplier.name if po.supplier else "Unknown Supplier",
            "status": po.status,
            "total_amount": float(sum((Decimal(str(i.unit_price or 0)) * int(i.quantity or 0)) for i in po.items)),
            "expected_delivery": po.expected_delivery,
            "created_at": po.created_at,
            "items": [
                {
                    "id": i.id,
                    "product_id": i.product_id,
                    "product_name": products[i.product_id].name if i.product_id in products else f"Product #{i.product_id}",
                    "quantity": i.quantity,
                    "received_quantity": i.received_quantity or 0,
                    "unit_price": float(i.unit_price),
                }
                for i in po.items
            ],
        }
        for po in rows
    ]


@api.post("/purchase-orders", status_code=201, tags=["purchase orders"])
def create_po(body: PurchaseOrderInput, db: Session = Depends(get_db), user: User = Depends(require_permission("orders.create"))):
    supplier_id = _parse_id(db, body.supplier_id, "supplier_id")
    supplier = db.get(Supplier, supplier_id)
    if not supplier: raise HTTPException(422, "Supplier does not exist")
    po = PurchaseOrder(supplier_id=supplier.id, expected_delivery=body.expected_delivery or business_today()+timedelta(days=supplier.lead_time_days), created_by=user.id)
    db.add(po); db.flush()
    for item in body.items:
        product = db.get(Product, item.product_id)
        if not product or product.supplier_id != supplier.id: raise HTTPException(422, "Every item must belong to the selected supplier")
        db.add(PurchaseOrderItem(purchase_order_id=po.id, **item.model_dump()))
    audit(db, user, "create", "purchase_order", po.id); db.commit(); return {"id": po.id, "status": po.status}


@api.post("/purchase-orders/from-reorders", status_code=201, tags=["purchase orders"])
def convert_reorders_to_pos(body: ConvertReordersInput, db: Session = Depends(get_db), user: User = Depends(require_permission("orders.create"))):
    recommendations = (
        db.query(ReorderRecommendation)
        .filter(
            ReorderRecommendation.id.in_(body.recommendation_ids),
            ReorderRecommendation.status == "draft",
        )
        .with_for_update()
        .all()
    )
    if not recommendations:
        raise HTTPException(404, "No draft recommendations found")

    product_ids = {r.product_id for r in recommendations}
    products = {p.id: p for p in db.query(Product).filter(Product.id.in_(product_ids)).all()} if product_ids else {}
    by_supplier: dict[Any, list[tuple[ReorderRecommendation, Product]]] = {}
    for r in recommendations:
        product = products.get(r.product_id)
        if not product or not product.supplier_id:
            continue
        by_supplier.setdefault(product.supplier_id, []).append((r, product))

    if not by_supplier:
        raise HTTPException(422, "None of the selected draft recommendations are linked to a valid supplier")

    suppliers = {s.id: s for s in db.query(Supplier).filter(Supplier.id.in_(by_supplier.keys())).all()}
    missing_suppliers = [str(sid) for sid in by_supplier if sid not in suppliers]
    if missing_suppliers:
        raise HTTPException(422, "One or more selected recommendations reference a missing supplier")

    created_pos = []
    for supplier_id, rec_pairs in by_supplier.items():
        supplier = suppliers[supplier_id]
        delivery = business_today() + timedelta(days=supplier.lead_time_days)
        po = PurchaseOrder(supplier_id=supplier_id, expected_delivery=delivery, created_by=user.id, status="draft")
        db.add(po)
        db.flush()

        for r, product in rec_pairs:
            qty = max(1, r.recommended_quantity)
            unit_cost = float(product.purchase_price if product.purchase_price is not None else product.price)
            db.add(PurchaseOrderItem(purchase_order_id=po.id, product_id=product.id, quantity=qty, unit_price=unit_cost))
            r.status = "approved"

        audit(db, user, "convert_from_reorder", "purchase_order", po.id, {"items_count": len(rec_pairs)})
        created_pos.append(po.id)

    db.commit()
    return {"created_pos": created_pos, "message": f"Successfully created {len(created_pos)} purchase order(s)"}


@api.post("/purchase-orders/{po_id}/receive", tags=["purchase orders"])
def receive_po(po_id: str, body: POReceiveInput, db: Session = Depends(get_db), user: User = Depends(require_permission("orders.update"))):
    parsed_po_id = _parse_id(db, po_id, "po_id")
    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == parsed_po_id).with_for_update().first()
    if not po:
        raise HTTPException(404, "Purchase order not found")
    if po.status == "received":
        raise HTTPException(400, "Purchase order is already received")
    if po.status not in {"ordered", "partially_received"}:
        raise HTTPException(409, "Only an ordered or partially received purchase order can be received")
    if user.role not in {"admin", "business_owner"}:
        raise HTTPException(403, "Business owner approval required to receive a purchase order")

    submitted_lines = body.items
    lines = {line.item_id: line for line in submitted_lines}
    if len(lines) != len(submitted_lines):
        raise HTTPException(422, "A purchase order item can appear only once per receipt")
    if set(lines) - {item.id for item in po.items}:
        raise HTTPException(422, "A receipt line does not belong to this purchase order")
    received_items = []
    for item in po.items:
        line = lines.get(item.id)
        if not line:
            continue
        remaining = item.quantity - (item.received_quantity or 0)
        if line.received_quantity > remaining:
            raise HTTPException(422, f"Receipt for item {item.id} exceeds remaining quantity {remaining}")
        product = db.query(Product).filter(Product.id == item.product_id).with_for_update().first()
        if product:
            lot = line.lot_number
            stock_before = product.current_stock
            product.current_stock += line.received_quantity
            batch = InventoryBatch(product_id=product.id, lot_number=lot, quantity=line.received_quantity, received_date=business_today(), expiry_date=line.expiry_date)
            db.add(batch)
            db.flush()
            if line.expiry_date and (not product.expiry_date or line.expiry_date < product.expiry_date):
                product.expiry_date = line.expiry_date
            item.received_quantity = (item.received_quantity or 0) + line.received_quantity
            basket_query = db.query(ReorderBasketItem).filter(
                ReorderBasketItem.product_id == item.product_id,
                ReorderBasketItem.status == "ordered",
            )
            if po.business_id is not None:
                basket_query = basket_query.filter(ReorderBasketItem.business_id == po.business_id)
            remaining_to_sync = int(line.received_quantity)
            for basket_row in basket_query.order_by(ReorderBasketItem.created_at.asc()).with_for_update().all():
                if remaining_to_sync <= 0:
                    break
                selected_qty = int(basket_row.selected_quantity or 0)
                current_recv = int(basket_row.received_quantity or 0)
                gap = max(selected_qty - current_recv, 0)
                if gap <= 0:
                    basket_row.status = "received"
                    continue
                applied = min(remaining_to_sync, gap)
                basket_row.received_quantity = current_recv + applied
                basket_row.status = "received" if basket_row.received_quantity >= selected_qty else "partially_received"
                remaining_to_sync -= applied
            record_inventory_movement(db, product, transaction_type="receipt", user=user,
                                      quantity_before=stock_before, quantity_after=product.current_stock,
                                      source="purchase_order", reference_id=f"{po.id}:{item.id}:{batch.id}",
                                      note=f"PO #{po.id} receipt")
            received_items.append({"item_id": item.id, "product_id": product.id, "product_name": product.name, "quantity": line.received_quantity, "received_total": item.received_quantity, "lot_number": lot, "expiry_date": line.expiry_date})
    po.status = "received" if all((item.received_quantity or 0) >= item.quantity for item in po.items) else "partially_received"
    audit(db, user, "received", "purchase_order", po.id, {"items": len(received_items), "status": po.status})
    db.commit()
    return {"id": po.id, "status": po.status, "items_received": received_items}


@api.post("/purchase-orders/{po_id}/status", tags=["purchase orders"])
def update_po_status(po_id: str, body: StatusUpdate, db: Session = Depends(get_db), user: User = Depends(require_permission("orders.update"))):
    parsed_po_id = _parse_id(db, po_id, "po_id")
    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == parsed_po_id).with_for_update().first()
    if not po:
        raise HTTPException(404, "Purchase order not found")
    if body.status in {"approved", "ordered"} and user.role not in {"admin", "business_owner"}:
        raise HTTPException(403, "Business owner approval required")
    if body.status == po.status:
        return {"id": po.id, "status": po.status}
    allowed_next = PO_STATUS_TRANSITIONS.get(po.status, set())
    if body.status not in allowed_next:
        raise HTTPException(409, f"Cannot transition purchase order from '{po.status}' to '{body.status}'")
    po.status = body.status
    audit(db, user, "status_change", "purchase_order", po.id, {"status": body.status})
    db.commit()
    return {"id": po.id, "status": po.status}


@api.get("/knowledge", tags=["knowledge"])
def list_knowledge(db: Session = Depends(get_db), _: User = Depends(require_permission("ai.rag"))):
    return [{"id": d.id, "title": d.title, "body": d.body, "created_at": d.created_at} for d in db.query(KnowledgeDocument).order_by(KnowledgeDocument.title)]


@api.post("/knowledge", status_code=201, tags=["knowledge"])
def create_knowledge(payload: KnowledgeInput, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    title = payload.title.strip()
    body = payload.body
    document = KnowledgeDocument(title=title, body=body); db.add(document); db.flush()
    chunks = []
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", body) if part.strip()]
    current = ""
    for paragraph in paragraphs:
        while len(paragraph) > 1200:
            if current:
                chunks.append(current); current = ""
            chunks.append(paragraph[:1200])
            paragraph = paragraph[1100:]
        if current and len(current) + len(paragraph) + 2 > 1200:
            chunks.append(current); current = ""
        current = f"{current}\n\n{paragraph}".strip()
    if current:
        chunks.append(current)
    for index, content in enumerate(chunks, start=1):
        db.add(KnowledgeChunk(document_id=document.id, content=content, metadata_json={"section": title, "chunk": index}))
    audit(db, user, "create", "knowledge_document", document.id); db.commit(); return {"id": document.id, "title": document.title, "chunks_created": len(chunks)}


@api.get("/models/runs", tags=["model evaluation"])
def model_runs(db: Session = Depends(get_db), _: User = Depends(require_permission("ai.forecast"))):
    return [{"id": r.id, "model_name": r.model_name, "version": r.version, "train_start": r.train_start, "train_end": r.train_end, "mae": r.mae, "rmse": r.rmse, "mape": r.mape, "r2": r.r2, "horizon_days": r.horizon_days, "trained_at": r.created_at} for r in db.query(ModelRun).order_by(ModelRun.created_at.desc())]


@api.get("/models/monitoring", tags=["model evaluation"])
def forecast_monitoring(
    days: int = Query(30, ge=7, le=90),
    min_samples: int = Query(20, ge=1, le=1000),
    max_wape_pct: float = Query(80.0, ge=0, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("ai.forecast")),
):
    """Compare completed forecasts with realized sales for the active tenant."""
    return summarize_forecast_accuracy(db, days, min_samples, max_wape_pct)


@api.post("/models/train", tags=["model evaluation"])
def trigger_model_training(db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "business_owner"))):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    train_script = root / "ml" / "train_forecasts.py"
    if not train_script.is_file():
        raise HTTPException(503, "Offline model training script is not available in this backend image.")
    spec = importlib.util.spec_from_file_location("train_forecasts", str(train_script))
    if not spec or not spec.loader:
        raise HTTPException(500, "Could not load ML training module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    settings = get_settings()
    business_id = user.business_id
    if business_id is None:
        business_row = db.query(Product.business_id).filter(Product.sku.like("SKU-%")).first()
        business_id = business_row[0] if business_row else None
    if business_id is None:
        raise HTTPException(422, "No imported supermarket sales dataset is available for training")
    results = module.train(settings.database_url, business_id=business_id, sku_prefix="SKU-")
    audit(db, user, "train_models", "model_runs", "batch", {"models_count": len(results)})
    db.commit()
    return {"message": "Models trained and evaluated successfully", "results": results}


@api.get("/system/info", tags=["system"])
def system_info(_: User = Depends(require_roles("admin", "business_owner"))):
    settings = get_settings()
    model_license_notice = None
    restricted_qwen = settings.chatbot_model_local_only and settings.chatbot_model_id == "Qwen/Qwen2.5-3B-Instruct"
    production = is_production_env(settings)
    license_blocked = restricted_qwen and production and not settings.qwen_commercial_license_confirmed
    if restricted_qwen and settings.qwen_commercial_license_confirmed:
        model_license_notice = "Operator license confirmation is enabled; maintain a valid commercial license for this checkpoint."
    elif restricted_qwen:
        model_license_notice = "Qwen Research License: non-commercial use only; obtain a separate license before commercial use."
    local_model_ready = False
    if settings.chatbot_model_local_only:
        from pathlib import Path
        project_cache = Path(__file__).resolve().parents[3] / ".hf_cache"
        hf_home = Path(os.environ.get("HF_HOME", str(project_cache)))
        model_id_cache = hf_home / "hub" / f"models--{settings.chatbot_model_id.replace('/', '--')}" / "snapshots"
        try:
            local_model_ready = any(
                all((snapshot / shard).is_file() and (snapshot / shard).stat().st_size > 0 for shard in ("model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"))
                for snapshot in model_id_cache.iterdir()
            )
        except OSError:
            local_model_ready = False
    return {
        "app_name": settings.app_name,
        "environment": settings.environment,
        "database_engine": "SQLite" if "sqlite" in settings.database_url else "PostgreSQL",
        "llm_configured": bool((settings.chatbot_model_local_only and local_model_ready and not license_blocked) or (not settings.chatbot_model_local_only and settings.llm_api_key and settings.llm_model)),
        "llm_model": settings.chatbot_model_id if settings.chatbot_model_local_only else settings.llm_model,
        "llm_base_url": "Local model cache" if settings.chatbot_model_local_only else settings.llm_base_url,
        "llm_model_license_notice": model_license_notice,
        "rate_limiting": "Per-endpoint limits via SlowAPI (e.g., login 15/min, chat 20/min, forecasts 10/min, seed 2/min)",
        "auth_security": "PyJWT RBAC with direct bcrypt password hashing",
        "forecast_engine_status": get_forecast_engine_status(),
        "is_production": production,
        "version": "2.0.0"
    }


def _prepare_chat_turn(db: Session, body: ChatRequest, user: User) -> tuple[Any, Any]:
    if user.business_id is not None:
        active_business_id = user.business_id
    elif user.role == "admin" and body.business_id is not None:
        parsed_bid = _parse_id(db, body.business_id, "business_id")
        target_business = db.get(Business, parsed_bid)
        if not target_business or not target_business.is_active:
            raise HTTPException(404, "Selected business workspace not found or inactive.")
        active_business_id = target_business.id
        # Scope subsequent ORM and RLS queries strictly to the selected tenant.
        db.info.pop("super_admin", None)
        db.info["business_id"] = active_business_id
    else:
        raise HTTPException(400, "An explicit business workspace is required to use the assistant.")

    if body.conversation_id is not None:
        conversation = db.get(ChatbotConversation, body.conversation_id)
        if not conversation:
            raise HTTPException(404, "Conversation not found in the selected business workspace.")
        if conversation.user_id != user.id:
            raise HTTPException(403, "Conversation belongs to another user")
        if str(conversation.business_id) != str(active_business_id):
            raise HTTPException(404, "Conversation not found in the selected business workspace.")
    else:
        conversation = ChatbotConversation(business_id=active_business_id, user_id=user.id, title=body.message[:80])
        db.add(conversation)
        db.flush()
    return active_business_id, conversation.id


def _persist_chat_turn(
    db: Session,
    active_business_id: Any,
    conversation_id: Any,
    message: str,
    intent: str,
    response: str,
    citations: list[dict],
) -> None:
    citation_refs = [{"title": c["title"], "section": c["section"]} for c in citations]
    db.add(ChatbotMessage(business_id=active_business_id, conversation_id=conversation_id, role="user", content=message, intent=intent))
    db.add(ChatbotMessage(business_id=active_business_id, conversation_id=conversation_id, role="assistant", content=response, intent=intent, citations=citation_refs))
    db.commit()


@api.post("/chat", tags=["chatbot"])
@limiter.limit("20/minute")
async def chat(request: Request, body: ChatRequest, db: Session = Depends(get_db), user: User = Depends(require_permission("ai.chat"))):
    active_business_id, conversation_id = await run_in_threadpool(_prepare_chat_turn, db, body, user)
    response, intent, tool_data, citations = await chatbot_answer(db, body.message)
    await run_in_threadpool(_persist_chat_turn, db, active_business_id, conversation_id, body.message, intent, response, citations)
    return {"conversation_id": conversation_id, "intent": intent, "response": response, "tool_data": tool_data, "citations": [{"title": c["title"], "section": c["section"]} for c in citations]}


@api.get("/chat/conversations", tags=["chatbot"])
def conversations(db: Session = Depends(get_db), user: User = Depends(require_permission("ai.chat"))):
    return [{"id": c.id, "title": c.title, "created_at": c.created_at} for c in db.query(ChatbotConversation).filter_by(user_id=user.id).order_by(ChatbotConversation.updated_at.desc())]


@api.get("/chat/conversations/{conversation_id}", tags=["chatbot"])
def conversation_messages(conversation_id: int, db: Session = Depends(get_db), user: User = Depends(require_permission("ai.chat"))):
    conversation = db.get(ChatbotConversation, conversation_id)
    if not conversation: raise HTTPException(404, "Conversation not found")
    if conversation.user_id != user.id: raise HTTPException(403, "Conversation belongs to another user")
    return [{"id": m.id, "role": m.role, "content": m.content, "intent": m.intent, "citations": m.citations, "created_at": m.created_at} for m in db.query(ChatbotMessage).filter_by(conversation_id=conversation_id).order_by(ChatbotMessage.created_at)]
