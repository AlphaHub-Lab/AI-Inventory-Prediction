from collections.abc import Callable
from typing import Generator, Optional
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from .database_manager import get_admin_session, get_local_session, get_master_session, is_single_database_mode
from .db import (
    apply_user_context_to_session,
    extract_request_token,
    resolve_authenticated_user,
)
from .models import User, UserPermission

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)
_CATALOG_SCHEMA_VERIFIED_ENGINES: set[int] = set()


def get_admin_db(request: Request) -> Generator[Session, None, None]:
    """Yield a session connected to the primary/governance database.

    In shared-database mode this reuses the request's primary session created
    by ``get_db`` (or creates one that ``get_db`` can reuse) so each request
    checks out at most one pool connection.
    """
    if is_single_database_mode():
        existing = getattr(request.state, "_primary_db", None)
        if existing is not None:
            yield existing
            return
        db = get_admin_session()
        request.state._primary_db = db
        try:
            yield db
        finally:
            if getattr(request.state, "_primary_db", None) is db:
                request.state._primary_db = None
            db.close()
        return

    db = get_admin_session()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    admin_db: Session = Depends(get_admin_db)
) -> User:
    """
    Authenticate user via Authorization header Bearer token OR secure session cookie.
    Validates active session via a single joined User/Business/AuthSession query
    and reuses per-request auth state cached by ``get_db`` when the token matches.
    Attaches business context (business_id, business_type, local_database_name, master_database_name).
    """
    auth_token = extract_request_token(request, token)
    if not auth_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in."
        )

    cached_user = getattr(request.state, "_cached_auth_user", None)
    cached_token = getattr(request.state, "_cached_auth_token", None)
    if cached_user is not None and cached_token == auth_token:
        apply_user_context_to_session(admin_db, cached_user)
        return cached_user

    user, error_code = resolve_authenticated_user(admin_db, auth_token, request)
    if error_code == "invalid_token":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token."
        )
    if error_code == "inactive_business":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your business workspace is inactive or missing."
        )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has expired or been revoked."
        )
    return user


def require_roles(*roles: str) -> Callable:
    """Enforce allowed roles (Administrator, Business Owner, Associate)."""
    def check(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles and user.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied for role '{user.role}'."
            )
        return user
    return check


def require_permission(permission: str) -> Callable:
    """
    Allow administrators and owners; associates need an explicit grant.
    Associates are strictly forbidden from general AI permissions (ai.*).
    """
    def check(user: User = Depends(get_current_user), admin_db: Session = Depends(get_admin_db)) -> User:
        # Strictly block associates from all general AI endpoints
        if permission.startswith("ai.") and user.role == "associate":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="General AI capabilities are restricted to Administrators and Business Owners."
            )

        if user.role in {"admin", "business_owner"}:
            return user

        granted = admin_db.query(UserPermission.id).filter(
            UserPermission.user_id == user.id,
            UserPermission.permission == permission,
        ).first()
        if not granted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation '{permission}' is not permitted for your associate account."
            )
        return user
    return check


def require_general_ai(user: User = Depends(get_current_user)) -> User:
    """
    Strictly forbids Associates from accessing general AI capabilities:
    ai.chat, ai.forecast, ai.inventory_prediction, ai.waste_analysis, ai.business_insights, ai.recommendations, ai.rag.
    Only Administrators and Business Owners are allowed.
    """
    if user.role == "associate":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="General AI capabilities (forecasting, chatbot, waste analysis) are restricted to Administrators and Business Owners."
        )
    return user


def require_receipt_ai(
    user: User = Depends(get_current_user),
    admin_db: Session = Depends(get_admin_db)
) -> User:
    """
    Allows Administrator and Business Owner.
    Allows Associate ONLY IF they have at least one receipt permission granted.
    """
    if user.role in {"admin", "business_owner"}:
        return user

    receipt_perms = ["receipt.scan", "receipt.extract", "receipt.review", "receipt.import"]
    granted = admin_db.query(UserPermission.id).filter(
        UserPermission.user_id == user.id,
        UserPermission.permission.in_(receipt_perms)
    ).first()
    if not granted:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Receipt AI operations are not granted to your account. Contact your Business Owner."
        )
    return user


def get_local_db(
    user: User = Depends(get_current_user),
) -> Generator[Session, None, None]:
    """
    Yields a connection pool session to the business's dedicated operational database.
    Business isolation is strictly enforced: frontend cannot supply arbitrary database or business_id.
    """
    if is_single_database_mode():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local operational data requires a dedicated database for this business.",
        )
    if user.role == "admin":
        # In dedicated topology, admin defaults to the first provisioned business DB.
        dbname = "local_business_1"
    else:
        dbname = getattr(user, "local_database_name_val", None) or f"local_business_{user.business_id}"

    db = get_local_session(dbname)
    try:
        if user.role == "admin":
            db.info["super_admin"] = True
        elif user.business_id is not None:
            db.info["business_id"] = user.business_id
        yield db
    finally:
        db.close()


def get_catalog_business_db(
    user: User = Depends(get_current_user),
) -> Generator[Session, None, None]:
    """Yield a business session for catalog operations that support both topologies."""
    if user.role == "admin" or user.business_id is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Catalog operations require a business workspace.")
    if is_single_database_mode():
        from .db import SessionLocal
        db = SessionLocal()
    else:
        dbname = getattr(user, "local_database_name_val", None) or f"local_business_{user.business_id}"
        db = get_local_session(dbname)
    try:
        if is_single_database_mode():
            bind = db.get_bind()
            engine_key = id(bind)
            if engine_key not in _CATALOG_SCHEMA_VERIFIED_ENGINES:
                required_columns = {
                    "brand", "subcategory", "description", "purchase_price",
                    "mrp", "gst_percentage", "barcode", "master_product_id",
                }
                product_columns = {column["name"] for column in inspect(bind).get_columns("products")}
                if not required_columns.issubset(product_columns):
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Shared catalog storage is not migrated yet. Apply Alembic migration 0002_align_live_parity.",
                    )
                _CATALOG_SCHEMA_VERIFIED_ENGINES.add(engine_key)
            db.info["business_id"] = user.business_id
            db.info["auth_email"] = user.email
        else:
            db.info["business_id"] = user.business_id
        yield db
    finally:
        db.close()


def get_master_db(
    user: User = Depends(get_current_user),
) -> Generator[Session, None, None]:
    """
    Yields a connection pool session to the business's corresponding master database.
    """
    if user.role == "admin":
        b_type = "medical"
    else:
        b_type = getattr(user, "business_type_val", "grocery")

    db = get_master_session(b_type)
    try:
        if user.role == "admin":
            db.info["super_admin"] = True
        elif user.business_id is not None:
            db.info["business_id"] = user.business_id
        yield db
    finally:
        db.close()
