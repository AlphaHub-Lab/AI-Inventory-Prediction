"""
Administrator Multi-Tenant Management Router
Handles:
- Business provisioning in shared or dedicated PostgreSQL topology
- Master catalog inspection across all 5 business types (medical, grocery, restaurant, stationery, dairy)
- Database registry monitoring
- Central audit logs
"""

from concurrent.futures import Future, wait
from datetime import datetime, timezone
import hashlib
import hmac
import logging
import queue
import threading
import time
from typing import Any, Callable, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import database_manager
from ..config import get_settings, is_production_env
from ..database_manager import get_master_session, is_single_database_mode, master_database_name_for, provision_new_business_database
from ..dependencies import get_admin_db, require_roles
from ..models import AuditLog, Business, Category, DatabaseRegistry, OwnerEmailVerification, Supplier, User
from ..security import hash_password
from ..rate_limit import limiter

logger = logging.getLogger(__name__)
_CATALOG_SUMMARY_CACHE = {"timestamp": 0.0, "data": []}
_CATALOG_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SECONDS = 60.0
_MASTER_BREAKER_TTL_SECONDS = 120.0
_MASTER_BREAKER_LOCK = threading.Lock()
_MASTER_BREAKER_FAILURES: dict[str, float] = {}


class _DaemonExecutor:
    """Bounded shared executor backed by daemon threads so stuck DB probes cannot block shutdown."""

    def __init__(self, max_workers: int = 5, thread_name_prefix: str = "master-catalog") -> None:
        self._queue: queue.Queue[tuple[Future[Any], Callable[..., Any], tuple[Any, ...], dict[str, Any]]] = queue.Queue()
        self._threads = [
            threading.Thread(
                target=self._worker,
                name=f"{thread_name_prefix}-{idx + 1}",
                daemon=True,
            )
            for idx in range(max_workers)
        ]
        for thread in self._threads:
            thread.start()

    def _worker(self) -> None:
        while True:
            future, fn, args, kwargs = self._queue.get()
            try:
                if not future.set_running_or_notify_cancel():
                    continue
                result = fn(*args, **kwargs)
            except BaseException as exc:
                future.set_exception(exc)
            else:
                future.set_result(result)
            finally:
                self._queue.task_done()

    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future[Any]:
        future: Future[Any] = Future()
        self._queue.put((future, fn, args, kwargs))
        return future


_CATALOG_EXECUTOR = _DaemonExecutor(max_workers=5, thread_name_prefix="master-catalog")


def _master_db_unavailable(db_name: str) -> bool:
    helper = getattr(database_manager, "is_master_db_unavailable", None)
    if callable(helper):
        return bool(helper(db_name))
    with _MASTER_BREAKER_LOCK:
        failed_at = _MASTER_BREAKER_FAILURES.get(db_name)
        if failed_at is None:
            return False
        if (time.monotonic() - failed_at) >= _MASTER_BREAKER_TTL_SECONDS:
            _MASTER_BREAKER_FAILURES.pop(db_name, None)
            return False
        return True


def _record_master_db_failure(db_name: str) -> None:
    helper = getattr(database_manager, "record_master_db_failure", None)
    if callable(helper):
        helper(db_name)
        return
    with _MASTER_BREAKER_LOCK:
        _MASTER_BREAKER_FAILURES[db_name] = time.monotonic()


def _clear_master_db_failure(db_name: str) -> None:
    helper = getattr(database_manager, "clear_master_db_failure", None)
    if callable(helper):
        helper(db_name)
        return
    with _MASTER_BREAKER_LOCK:
        _MASTER_BREAKER_FAILURES.pop(db_name, None)

router = APIRouter(prefix="/api/admin-system", tags=["System Administrator"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _owner_code_hash(code: str, secret_key: str) -> str:
    return hmac.new(secret_key.encode("utf-8"), code.encode("utf-8"), hashlib.sha256).hexdigest()


class BusinessCreateExtended(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    business_type: str = Field(pattern="^(medical|grocery|restaurant|food|stationery|dairy|clothing|others)$")
    owner_name: str = Field(min_length=2, max_length=120)
    owner_email: EmailStr
    owner_personal_email: Optional[EmailStr] = None
    email_verification_code: Optional[str] = Field(default=None, min_length=6, max_length=6)
    owner_password: str = Field(min_length=12, max_length=128)
    address: Optional[str] = Field(default=None, max_length=500)
    phone: Optional[str] = Field(default=None, max_length=40)

    @field_validator("owner_password")
    @classmethod
    def owner_password_needs_variety(cls, value: str) -> str:
        if (
            not any(char.islower() for char in value)
            or not any(char.isupper() for char in value)
            or not any(char.isdigit() for char in value)
        ):
            raise ValueError("Password must include lowercase, uppercase, and numeric characters")
        return value


@router.post("/businesses", status_code=201)
@limiter.limit("5/minute")
def create_business_workspace(
    request: Request,
    body: BusinessCreateExtended,
    user: User = Depends(require_roles("admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """
    Administrator creates a new business.
    Shared mode creates tenant-keyed workspace records without requiring CREATE DATABASE.
    Dedicated mode provisions a physical per-business operational database.
    """
    owner_email = str(body.owner_email).strip().lower()
    if admin_db.query(User).filter(func.lower(User.email) == owner_email).first():
        raise HTTPException(409, "An account with this owner email already exists.")
    if admin_db.query(Business).filter(func.lower(Business.owner_email) == owner_email).first():
        raise HTTPException(409, "A business with this owner email already exists.")

    settings = get_settings()
    is_prod = is_production_env(settings)
    smtp_configured = bool(
        settings.smtp_host and settings.smtp_username and settings.smtp_password and settings.smtp_from_email
    )
    personal_email = str(body.owner_personal_email).strip().lower() if body.owner_personal_email else None
    verification = None
    if body.email_verification_code and personal_email:
        expected_hash = _owner_code_hash(body.email_verification_code.strip(), settings.secret_key)
        candidates = admin_db.query(OwnerEmailVerification).filter(
            func.lower(OwnerEmailVerification.email) == personal_email,
            OwnerEmailVerification.verified_at.is_not(None),
            OwnerEmailVerification.consumed_at.is_(None),
            OwnerEmailVerification.expires_at > _utcnow(),
        ).order_by(OwnerEmailVerification.id.desc()).with_for_update().all()
        verification = next(
            (row for row in candidates if hmac.compare_digest(row.code_hash, expected_hash)),
            None,
        )
    if (is_prod or smtp_configured) and not verification:
        raise HTTPException(400, "Verify the owner's personal email before creating the business.")

    b_type = body.business_type.lower().strip()
    master_db_name = master_database_name_for(b_type)

    # 1. Insert the workspace in the application database.
    business = Business(
        name=body.name.strip(),
        owner_email=owner_email,
        owner_personal_email=personal_email,
        phone=body.phone.strip() if body.phone else None,
        address=body.address.strip() if body.address else None,
        business_type=b_type,
        master_database_name=master_db_name,
        is_active=True
    )
    admin_db.add(business)
    try:
        admin_db.flush()
    except IntegrityError as exc:
        admin_db.rollback()
        raise HTTPException(409, "A business with this owner email already exists.") from exc

    local_db_name = None
    if not is_single_database_mode():
        local_db_name = f"local_business_{business.id}"
        business.local_database_name = local_db_name
        try:
            provision_new_business_database(
                business_id=business.id,
                business_type=b_type,
                business_name=business.name,
                owner_email=business.owner_email
            )
        except Exception as e:
            admin_db.rollback()
            logger.exception("Failed to provision isolated local database '%s'", local_db_name)
            raise HTTPException(503, f"Failed to provision isolated local database '{local_db_name}'. Check database topology and CREATE DATABASE privileges.") from e

    # 3. Create Business Owner account
    owner = User(
        email=owner_email,
        full_name=body.owner_name.strip(),
        password_hash=hash_password(body.owner_password),
        role="business_owner",
        business_id=business.id,
        is_active=True
    )
    admin_db.add(owner)
    if verification:
        verification.consumed_at = _utcnow()
    admin_db.add(Category(name="General", is_grocery=b_type == "grocery", business_id=business.id))
    admin_db.add(Supplier(name="Default Supplier", email=owner_email, business_id=business.id))

    # 4. Register a physical database only when using dedicated topology.
    if local_db_name:
        admin_db.add(DatabaseRegistry(
            database_name=local_db_name,
            database_type="local",
            business_type=b_type,
            business_id=business.id,
            status="active"
        ))

    # 5. Record central audit log
    admin_db.add(AuditLog(
        user_id=user.id,
        action="BUSINESS_CREATED",
        entity="business",
        entity_id=str(business.id),
        payload={
            "name": business.name,
            "business_type": b_type,
            "master_database": master_db_name,
            "local_database": local_db_name,
            "owner": owner_email
        }
    ))

    try:
        admin_db.commit()
    except IntegrityError as exc:
        admin_db.rollback()
        raise HTTPException(409, "An account or business with this owner email already exists.") from exc

    return {
        "message": f"Business '{business.name}' created in the shared application database." if is_single_database_mode() else f"Business '{business.name}' created with physical database '{local_db_name}'.",
        "id": business.id,
        "name": business.name,
        "business_type": business.business_type,
        "master_database_name": business.master_database_name,
        "local_database_name": business.local_database_name,
        "owner_email": business.owner_email,
        "is_active": business.is_active,
        "created_at": business.created_at.isoformat() if business.created_at else None
    }


@router.get("/database-registry")
def get_database_registry(
    user: User = Depends(require_roles("admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """View all registered databases across the multi-tenant PostgreSQL cluster."""
    rows = admin_db.query(DatabaseRegistry).order_by(DatabaseRegistry.id.asc()).all()

    return [{
        "id": r.id,
        "database_name": r.database_name,
        "database_type": r.database_type,
        "business_type": r.business_type,
        "business_id": r.business_id,
        "status": r.status,
        "created_at": r.created_at.isoformat() if r.created_at else None
    } for r in rows]


def _inspect_single_catalog(c: str) -> dict:
    db_name = f"master_{c}"
    if _master_db_unavailable(db_name):
        return {
            "business_type": c,
            "database_name": db_name,
            "status": "error",
            "error": "Catalog inspection temporarily unavailable",
        }
    m_session = None
    try:
        m_session = get_master_session(c)
        rows = m_session.execute(text("""
            SELECT
                (SELECT COUNT(*) FROM catalog.products) AS prod_count,
                (SELECT COUNT(*) FROM catalog.suppliers) AS sup_count,
                p.id,
                p.sku,
                p.product_name,
                p.category
            FROM (SELECT 1) AS _dummy
            LEFT JOIN (
                SELECT id, sku, product_name, category
                FROM catalog.products
                LIMIT 5
            ) AS p ON 1 = 1
        """)).fetchall()
        prod_count = rows[0][0] if rows else 0
        sup_count = rows[0][1] if rows else 0
        samples = [
            {"id": str(r[2]), "sku": r[3], "name": r[4], "category": r[5]}
            for r in rows
            if r[2] is not None
        ]
        _clear_master_db_failure(db_name)
        return {
            "business_type": c,
            "database_name": db_name,
            "status": "online",
            "product_count": prod_count,
            "supplier_count": sup_count,
            "sample_products": samples,
        }
    except Exception:
        _record_master_db_failure(db_name)
        logger.warning("Master catalog inspection failed for %s", db_name, exc_info=True)
        return {
            "business_type": c,
            "database_name": db_name,
            "status": "error",
            "error": "Catalog inspection unavailable"
        }
    finally:
        if m_session:
            try:
                m_session.close()
            except Exception:
                pass


@router.get("/master-catalogs-summary")
@limiter.limit("30/minute")
def get_master_catalogs_summary(
    request: Request,
    user: User = Depends(require_roles("admin"))
):
    """Inspect product catalog sizes and status across all 5 master databases concurrently with caching."""
    now = time.time()
    with _CATALOG_CACHE_LOCK:
        if _CATALOG_SUMMARY_CACHE["data"] and (now - _CATALOG_SUMMARY_CACHE["timestamp"]) < _CACHE_TTL_SECONDS:
            return _CATALOG_SUMMARY_CACHE["data"]

    catalogs = ["medical", "grocery", "restaurant", "stationery", "dairy"]
    results = {}
    future_to_cat: dict[Future[dict], str] = {}

    for c in catalogs:
        db_name = f"master_{c}"
        if _master_db_unavailable(db_name):
            results[c] = {
                "business_type": c,
                "database_name": db_name,
                "status": "error",
                "error": "Catalog inspection temporarily unavailable",
            }
            continue
        future_to_cat[_CATALOG_EXECUTOR.submit(_inspect_single_catalog, c)] = c

    if future_to_cat:
        done, not_done = wait(future_to_cat.keys(), timeout=8.0)
        for future in done:
            cat = future_to_cat[future]
            try:
                results[cat] = future.result()
            except Exception:
                _record_master_db_failure(f"master_{cat}")
                logger.warning("Master catalog worker failed for %s", cat, exc_info=True)
                results[cat] = {
                    "business_type": cat,
                    "database_name": f"master_{cat}",
                    "status": "error",
                    "error": "Catalog inspection unavailable"
                }
        for future in not_done:
            cat = future_to_cat[future]
            future.cancel()
            _record_master_db_failure(f"master_{cat}")
            results[cat] = {
                "business_type": cat,
                "database_name": f"master_{cat}",
                "status": "error",
                "error": "Catalog inspection timed out"
            }

    ordered_summary = [results[c] for c in catalogs if c in results]
    if ordered_summary and all(item.get("status") == "online" for item in ordered_summary):
        with _CATALOG_CACHE_LOCK:
            _CATALOG_SUMMARY_CACHE["timestamp"] = time.time()
            _CATALOG_SUMMARY_CACHE["data"] = ordered_summary
    return ordered_summary


@router.get("/audit-logs")
def get_system_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(require_roles("admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """View central audit logs across all businesses."""
    logs = admin_db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).all()
    return [{
        "id": l.id,
        "user_id": l.user_id,
        "action": l.action,
        "entity": l.entity,
        "entity_id": l.entity_id,
        "payload": l.payload,
        "created_at": l.created_at.isoformat() if l.created_at else None,
        "business_id": l.business_id
    } for l in logs]
