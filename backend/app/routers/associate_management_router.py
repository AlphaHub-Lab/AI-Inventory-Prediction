"""
Associate & Permission Management Router for Business Owners
Allows:
- Listing Associates under the current Business Owner
- Creating Associate accounts
- Assigning granular permissions (inventory.*, sales.*, orders.*, reorder.*, receipt.*)
- Strictly prohibiting granting general AI permissions to associates
- Enabling/disabling associate accounts
"""

import uuid
from typing import Any, List
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..dependencies import get_admin_db, require_roles
from ..models import AuditLog, User, UserPermission
from ..security import hash_password
from ..rate_limit import limiter

router = APIRouter(prefix="/api/business/associates", tags=["Associate Management"])

# Permissible operations that an owner can assign to an associate
ALLOWED_ASSOCIATE_PERMISSIONS = {
    "inventory.view", "inventory.create", "inventory.update",
    "sales.view", "sales.create",
    "orders.view", "orders.create",
    "customers.view", "suppliers.view",
    "reports.view",
    "reorder.view", "reorder.create", "reorder.update",
    "receipt.scan", "receipt.extract", "receipt.review", "receipt.import"
}

# Forbidden for associates per prompt rules
DISALLOWED_ASSOCIATE_PERMISSIONS = {
    "ai.chat", "ai.forecast", "ai.inventory_prediction",
    "ai.waste_analysis", "ai.business_insights",
    "ai.recommendations", "ai.rag"
}


def _parse_user_id(db: Session, value: Any) -> Any:
    raw = str(value).strip()
    if not raw:
        raise HTTPException(400, "Invalid associate identifier.")
    if db.get_bind().dialect.name == "postgresql":
        try:
            return str(uuid.UUID(raw))
        except ValueError:
            raise HTTPException(400, "Invalid associate identifier format.")
    return raw


def _validate_associate_permissions(permissions: List[str]) -> List[str]:
    blocked = sorted({p for p in permissions if p in DISALLOWED_ASSOCIATE_PERMISSIONS})
    if blocked:
        raise HTTPException(
            403,
            f"Associates cannot be granted general AI permissions: {', '.join(blocked)}. Only receipt AI permissions can be assigned."
        )
    unknown = sorted(set(permissions) - ALLOWED_ASSOCIATE_PERMISSIONS)
    if unknown:
        raise HTTPException(
            422,
            f"Unknown or unsupported associate permissions: {', '.join(unknown)}."
        )
    return sorted(set(permissions))


class AssociateCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    permissions: List[str] = Field(default_factory=list, max_length=40)


class AssociatePermissionsUpdate(BaseModel):
    permissions: List[str] = Field(max_length=40)


class AssociateStatusUpdate(BaseModel):
    is_active: bool


@router.get("")
def list_business_associates(
    user: User = Depends(require_roles("business_owner", "admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """List all associates in the owner's business with their explicit permissions."""
    b_id = user.business_id
    if user.role == "admin" and not b_id:
        associates = admin_db.query(User).filter_by(role="associate").order_by(User.full_name).all()
    else:
        associates = admin_db.query(User).filter_by(business_id=b_id, role="associate").order_by(User.full_name).all()

    assoc_ids = [assoc.id for assoc in associates]
    perms_map: dict[Any, list[str]] = {}
    if assoc_ids:
        rows = (
            admin_db.query(UserPermission)
            .filter(UserPermission.user_id.in_(assoc_ids))
            .order_by(UserPermission.permission)
            .all()
        )
        for p in rows:
            perms_map.setdefault(p.user_id, []).append(p.permission)

    return [
        {
            "id": assoc.id,
            "full_name": assoc.full_name,
            "email": assoc.email,
            "is_active": assoc.is_active,
            "role": assoc.role,
            "business_id": assoc.business_id,
            "created_at": assoc.created_at.isoformat() if assoc.created_at else None,
            "permissions": perms_map.get(assoc.id, []),
        }
        for assoc in associates
    ]


@router.post("", status_code=201)
@limiter.limit("10/minute")
def create_associate(
    request: Request,
    body: AssociateCreate,
    user: User = Depends(require_roles("business_owner", "admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """
    Create an Associate account under the owner's business and grant initial permissions.
    Associates must NEVER receive general AI permissions.
    """
    email = str(body.email).strip().lower()
    if admin_db.query(User).filter(func.lower(User.email) == email).first():
        raise HTTPException(409, "An account with this email address already exists.")

    b_id = user.business_id
    if not b_id and user.role != "admin":
        raise HTTPException(400, "Business owner account has no associated workspace.")

    requested_perms = _validate_associate_permissions(body.permissions)

    assoc = User(
        email=email,
        full_name=body.full_name.strip(),
        password_hash=hash_password(body.password),
        role="associate",
        business_id=b_id,
        is_active=True
    )
    admin_db.add(assoc)
    try:
        admin_db.flush()
    except IntegrityError as exc:
        admin_db.rollback()
        raise HTTPException(409, "An account with this email address already exists.") from exc

    for p in requested_perms:
        admin_db.add(UserPermission(
            user_id=assoc.id,
            permission=p,
            granted_by=user.id
        ))

    admin_db.add(AuditLog(
        business_id=assoc.business_id,
        user_id=user.id,
        action="associate_created",
        entity="user",
        entity_id=str(assoc.id),
        payload={"email": assoc.email, "permissions": requested_perms},
    ))
    admin_db.commit()

    return {
        "message": f"Associate account '{assoc.full_name}' created successfully.",
        "id": assoc.id,
        "email": assoc.email,
        "permissions": requested_perms
    }


@router.put("/{associate_id}/permissions")
def update_associate_permissions(
    associate_id: Any,
    body: AssociatePermissionsUpdate,
    user: User = Depends(require_roles("business_owner", "admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """Update granular permissions for an associate."""
    parsed_id = _parse_user_id(admin_db, associate_id)
    assoc = admin_db.get(User, parsed_id)
    if not assoc or assoc.role != "associate":
        raise HTTPException(404, "Associate user not found.")

    if user.role != "admin" and assoc.business_id != user.business_id:
        raise HTTPException(403, "Cannot manage associates from another business.")

    requested_perms = _validate_associate_permissions(body.permissions)

    admin_db.query(UserPermission).filter_by(user_id=assoc.id).delete(synchronize_session=False)
    for p in requested_perms:
        admin_db.add(UserPermission(
            user_id=assoc.id,
            permission=p,
            granted_by=user.id
        ))

    admin_db.add(AuditLog(
        business_id=assoc.business_id,
        user_id=user.id,
        action="permissions_update",
        entity="user",
        entity_id=str(assoc.id),
        payload={"permissions": requested_perms},
    ))
    admin_db.commit()

    return {
        "message": "Permissions updated successfully.",
        "associate_id": assoc.id,
        "permissions": requested_perms
    }


@router.put("/{associate_id}/status")
def toggle_associate_status(
    associate_id: Any,
    body: AssociateStatusUpdate,
    user: User = Depends(require_roles("business_owner", "admin")),
    admin_db: Session = Depends(get_admin_db)
):
    """Enable or disable an associate account."""
    parsed_id = _parse_user_id(admin_db, associate_id)
    assoc = admin_db.get(User, parsed_id)
    if not assoc or assoc.role != "associate":
        raise HTTPException(404, "Associate user not found.")

    if user.role != "admin" and assoc.business_id != user.business_id:
        raise HTTPException(403, "Cannot modify associates of another business.")

    assoc.is_active = body.is_active
    admin_db.add(AuditLog(
        business_id=assoc.business_id,
        user_id=user.id,
        action="associate_status_change",
        entity="user",
        entity_id=str(assoc.id),
        payload={"is_active": body.is_active},
    ))
    admin_db.commit()

    return {"message": f"Associate account {'enabled' if body.is_active else 'disabled'} successfully."}
