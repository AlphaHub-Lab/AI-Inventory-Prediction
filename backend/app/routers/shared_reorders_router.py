"""Thin HTTP adapter for shared-schema reorder workflows, scoped to the authenticated business."""
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..db import get_db
from ..dependencies import require_permission
from ..models import User
from ..rate_limit import limiter
from ..services.receipt_service import read_upload_limited, validate_receipt_file
from ..services.reorder_service import (
    ORDER_PERMISSION_CREATE,
    REORDER_PERMISSION_CREATE,
    REORDER_PERMISSION_UPDATE,
    REORDER_PERMISSION_VIEW,
    add_shared_basket_item,
    build_shared_history,
    build_shared_overview,
    confirm_shared_wholesaler_upload,
    create_po_from_shared_basket,
    delete_shared_basket_item,
    export_shared_reorder_csv,
    process_shared_wholesaler_upload,
    receive_shared_stock,
    reorder_from_previous_purchase as create_previous_purchase_po,
    search_shared_catalog,
    set_tenant_context,
    sync_shared_reorder_basket,
    update_shared_basket_item,
)

router = APIRouter(prefix="/api/reorders", tags=["Reorder List"])


class BasketInput(BaseModel):
    product_id: int | None = None
    product_name: str | None = Field(None, min_length=2, max_length=180)
    product_unit: str | None = "unit"
    product_category: str | None = None
    product_size: str | None = None
    product_color: str | None = None
    product_style: str | None = None
    supplier_name: str | None = None
    supplier_id: str | None = None
    purchase_price: float | None = Field(0, ge=0)
    selling_price: float | None = Field(default=None, gt=0)
    suggested_quantity: float = Field(10, gt=0)
    selected_quantity: float = Field(10, gt=0)
    source: str = "manual"
    reason: str = "Manual replenishment"
    notes: str | None = None
    mode: str = "prompt"


class BasketUpdate(BaseModel):
    selected_quantity: int | None = Field(default=None, gt=0)
    supplier_id: str | None = None
    status: str | None = None
    reason: str | None = None
    notes: str | None = None


class ReceiveLine(BaseModel):
    reorder_id: int | None = None
    product_id: int
    received_quantity: float = Field(gt=0)
    batch_number: str | None = None
    serial_number: str | None = None
    expiry_date: date | None = None
    purchase_price: float | None = Field(0, ge=0)
    barcode: str | None = None
    size: str | None = None
    color: str | None = None
    note: str | None = None


class ReceivePayload(BaseModel):
    items: list[ReceiveLine] = Field(min_length=1)
    general_note: str | None = None


class CreateOrderPayload(BaseModel):
    supplier_id: str
    reorder_item_ids: list[int] = Field(min_length=1)
    expected_delivery: date | None = None


class WholesalerConfirm(BaseModel):
    import_id: int | None = None
    supplier_name: str = Field(min_length=2, max_length=150)
    invoice_number: str = Field(min_length=1, max_length=100)
    invoice_date: date | None = None
    file_hash: str | None = Field(default=None, min_length=32, max_length=64)
    items: list[dict[str, Any]] = Field(min_length=1)


@router.get("/overview")
def overview(
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    return build_shared_overview(db, user)


@router.get("/catalog-search")
def catalog_search(
    q: str = Query("", min_length=1, max_length=120),
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    return search_shared_catalog(db, q=q)


@router.post("/auto-populate")
@limiter.limit("10/minute")
def auto_populate(
    request: Request,
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    db: Session = Depends(get_db),
):
    business_id = set_tenant_context(db, user)
    return sync_shared_reorder_basket(db, user, business_id)


@router.post("/item")
@limiter.limit("30/minute")
def add_item(
    request: Request,
    body: BasketInput,
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    db: Session = Depends(get_db),
):
    business_id = set_tenant_context(db, user)
    return add_shared_basket_item(db, business_id=business_id, payload=body.model_dump())


@router.put("/item/{reorder_id}")
def update_item(
    reorder_id: int,
    body: BasketUpdate,
    user: User = Depends(require_permission(REORDER_PERMISSION_UPDATE)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    return update_shared_basket_item(db, reorder_id=reorder_id, payload=body.model_dump())


@router.delete("/item/{reorder_id}")
def delete_item(
    reorder_id: int,
    user: User = Depends(require_permission(REORDER_PERMISSION_UPDATE)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    return delete_shared_basket_item(db, reorder_id=reorder_id)


@router.post("/receive")
@limiter.limit("20/minute")
def receive_stock(
    request: Request,
    body: ReceivePayload,
    user: User = Depends(require_permission(REORDER_PERMISSION_UPDATE)),
    db: Session = Depends(get_db),
):
    business_id = set_tenant_context(db, user)
    return receive_shared_stock(
        db,
        business_id=business_id,
        user_id=user.id,
        items=[line.model_dump() for line in body.items],
        general_note=body.general_note,
    )


@router.post("/create-po")
def create_purchase_order(
    body: CreateOrderPayload,
    user: User = Depends(require_permission(ORDER_PERMISSION_CREATE)),
    db: Session = Depends(get_db),
):
    business_id = set_tenant_context(db, user)
    return create_po_from_shared_basket(
        db,
        business_id=business_id,
        user_id=user.id,
        supplier_id=body.supplier_id,
        reorder_item_ids=body.reorder_item_ids,
        expected_delivery=body.expected_delivery,
    )


@router.post("/reorder-previous/{purchase_id}")
@limiter.limit("15/minute")
def reorder_from_previous_purchase(
    request: Request,
    purchase_id: int,
    user: User = Depends(require_permission(ORDER_PERMISSION_CREATE)),
    db: Session = Depends(get_db),
):
    """Create a draft purchase order from a previous supplier purchase record."""
    business_id = set_tenant_context(db, user)
    return create_previous_purchase_po(
        db,
        business_id=business_id,
        user_id=user.id,
        purchase_id=purchase_id,
    )


@router.get("/export-csv")
def export_csv(
    ids: str | None = None,
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    csv_text, filename = export_shared_reorder_csv(db, user=user, ids=ids)
    return StreamingResponse(
        iter([csv_text.encode("utf-8")]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.get("/history")
def history(
    q: str | None = None,
    status: str | None = None,
    include_reorders: bool = True,
    include_receipts: bool = True,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    return build_shared_history(db, q=q, status=status, limit=limit, offset=offset,
                                include_reorders=include_reorders, include_receipts=include_receipts)


@router.post("/upload-wholesaler")
@limiter.limit("10/minute")
async def upload_wholesaler(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    raw = await read_upload_limited(file)
    ext = validate_receipt_file(file, raw)
    return await run_in_threadpool(
        process_shared_wholesaler_upload, db,
        user=user,
        filename=file.filename or "delivery",
        ext=ext,
        raw=raw,
    )


@router.post("/confirm-wholesaler")
@limiter.limit("10/minute")
def confirm_wholesaler(
    request: Request,
    body: WholesalerConfirm,
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    db: Session = Depends(get_db),
):
    set_tenant_context(db, user)
    return confirm_shared_wholesaler_upload(db, user=user, payload=body.model_dump())
