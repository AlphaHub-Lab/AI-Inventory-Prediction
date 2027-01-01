"""
Receipt & Invoice AI Processing Endpoints
Restricted operational exception: Available to Administrator, Business Owner,
and Associate (only when receipt permissions are explicitly granted).
"""

import logging
import threading
from typing import List, Optional
import weakref
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, joinedload, selectinload
from starlette.concurrency import run_in_threadpool

from ..database_manager import get_master_session
from ..db import get_db
from ..dependencies import require_permission, require_receipt_ai
from ..models import AuditLog, Purchase, ReceiptImport, ReceiptImportItem, Supplier, User
from ..rate_limit import limiter
from ..services.receipt_service import (
    compute_file_hash,
    extract_text_from_image,
    extract_text_from_pdf_with_ocr,
    parse_receipt_text_or_vision,
    read_upload_limited,
    validate_receipt_file
)
from ..services.shared_receipts import (
    confirm_shared_receipt,
    match_shared_products,
    save_shared_receipt,
    serialize_receipt,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/receipts", tags=["Receipt AI"])

_SCHEMA_CHECK_LOCK = threading.Lock()
_VERIFIED_ENGINES: "weakref.WeakSet[object]" = weakref.WeakSet()
_VERIFIED_ENGINE_IDS: set[int] = set()


def _open_master_db_safe(business_type: str) -> Session | None:
    try:
        return get_master_session(business_type)
    except Exception as exc:
        logger.warning("Master catalog DB unavailable for business_type=%s (%s); continuing with local catalog only.", business_type, type(exc).__name__)
        return None


def _set_receipt_tenant(db: Session, user: User) -> None:
    if user.role == "admin" or user.business_id is None:
        raise HTTPException(403, "Select an active business workspace before using receipts.")
    db.info["business_id"] = user.business_id
    engine = db.get_bind()
    with _SCHEMA_CHECK_LOCK:
        try:
            already_verified = engine in _VERIFIED_ENGINES
        except TypeError:
            already_verified = id(engine) in _VERIFIED_ENGINE_IDS
    if already_verified:
        return
    inspector = inspect(engine)
    required_tables = {
        "tenant_receipt_imports", "tenant_receipt_import_items",
        "supplier_purchases", "supplier_purchase_items",
    }
    required_product_columns = {"purchase_price", "mrp", "gst_percentage", "barcode"}
    if not required_tables.issubset(set(inspector.get_table_names())) or not required_product_columns.issubset(
        {column["name"] for column in inspector.get_columns("products")}
    ):
        raise HTTPException(503, "Shared receipt storage is not migrated yet. Apply Alembic migration 0002_align_live_parity.")
    with _SCHEMA_CHECK_LOCK:
        try:
            _VERIFIED_ENGINES.add(engine)
        except TypeError:
            _VERIFIED_ENGINE_IDS.add(id(engine))


class ReceiptItemUpdate(BaseModel):
    id: Optional[int] = None
    raw_product_name: str = Field(min_length=2, max_length=255)
    matched_product_id: Optional[int] = None
    master_product_id: Optional[str] = None
    quantity: float = Field(gt=0)
    unit: str = "unit"
    barcode: Optional[str] = None
    serial_number: Optional[str] = None
    purchase_price: float = Field(gt=0)
    selling_price: Optional[float] = Field(default=None, gt=0)
    mrp: Optional[float] = Field(default=None, ge=0)
    gst_percentage: Optional[float] = Field(default=None, ge=0, le=100)
    batch_number: Optional[str] = None
    expiry_date: Optional[str] = None
    confidence_score: Optional[float] = 0.0
    confidence_level: Optional[str] = "UNKNOWN"
    review_status: str = "verified"


class ReceiptConfirmPayload(BaseModel):
    supplier_name: str = Field(min_length=2, max_length=150)
    supplier_gstin: Optional[str] = None
    invoice_number: str = Field(min_length=1, max_length=100)
    invoice_date: str = Field(min_length=10, max_length=10)
    payment_status: str = Field(default="PAID", pattern="^(PAID|PENDING)$")
    items: List[ReceiptItemUpdate]


@router.post("/upload", status_code=201)
@limiter.limit("10/minute")
async def upload_and_process_receipt(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db),
):
    """
    Upload an image, PDF, CSV, Excel, or text invoice.
    Validates file, extracts image text locally with Tesseract, PDF text, or structured data,
    matches products against the current business catalog,
    and stages the receipt in review_required status for human verification.
    """
    await run_in_threadpool(_set_receipt_tenant, shared_db, user)
    file_bytes = await read_upload_limited(file)
    return await run_in_threadpool(_process_receipt_upload, file, file_bytes, user, shared_db)


def _process_receipt_upload(file: UploadFile, file_bytes: bytes, user: User, shared_db: Session):
    ext = validate_receipt_file(file, file_bytes)

    # Extract text locally for image uploads; no hosted OCR service is called.
    raw_text = ""
    if ext in {".jpg", ".jpeg", ".png", ".webp"}:
        raw_text = extract_text_from_image(file_bytes)
    elif ext == ".pdf":
        raw_text = extract_text_from_pdf_with_ocr(file_bytes)
        if not raw_text.strip():
            raise HTTPException(422, "No readable text was found in this PDF. Check scan quality or enter receipt details manually.")

    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    parsed_data = parse_receipt_text_or_vision(raw_text, file.filename or "receipt", business_type, file_bytes=file_bytes)
    parsed_data["file_hash"] = compute_file_hash(file_bytes)

    matched_items = match_shared_products(
        parsed_data["items"],
        shared_db,
        master_db_factory=lambda: _open_master_db_safe(business_type),
    )

    # Save to shared tenant tables in review_required state
    import_id = save_shared_receipt(
        db=shared_db,
        filename=file.filename or "uploaded_receipt",
        uploaded_by=user.email,
        parsed=parsed_data,
        items=matched_items,
    )

    return {
        "import_id": import_id,
        "file_name": file.filename,
        "processing_status": "review_required",
        "duplicate_warning": bool(parsed_data.get("duplicate_warning")),
        "supplier": {
            "name": parsed_data.get("supplier_name"),
            "gstin": parsed_data.get("supplier_gstin"),
        },
        "invoice": {
            "number": parsed_data.get("invoice_number"),
            "date": parsed_data.get("invoice_date"),
        },
        "totals": {
            "subtotal": parsed_data.get("subtotal"),
            "gst_amount": parsed_data.get("gst_amount"),
            "grand_total": parsed_data.get("grand_total"),
        },
        "items": matched_items,
        "extraction_warning": "No line items were extracted. Add the verified invoice items manually before confirming." if not matched_items else None,
        "message": "Receipt processed successfully. Please review and verify items before confirmation."
    }


@router.get("")
def list_receipt_imports(
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db)
):
    """List all receipt imports with statuses and totals for the current business."""
    _set_receipt_tenant(shared_db, user)
    receipts = shared_db.scalars(select(ReceiptImport).order_by(ReceiptImport.created_at.desc()).limit(50)).all()
    supplier_ids = {row.supplier_id for row in receipts if row.supplier_id is not None}
    gstin_map: dict[str, str | None] = {}
    if supplier_ids:
        supplier_rows = shared_db.execute(select(Supplier.id, Supplier.gstin).where(Supplier.id.in_(supplier_ids))).all()
        gstin_map = {str(sid): gstin for sid, gstin in supplier_rows}
    invoice_numbers = {row.invoice_number for row in receipts if row.invoice_number}
    purchase_map: dict[tuple[str, str], Purchase] = {}
    if supplier_ids and invoice_numbers:
        purchases = shared_db.scalars(
            select(Purchase).where(
                Purchase.supplier_id.in_(supplier_ids),
                Purchase.invoice_number.in_(invoice_numbers),
            )
        ).all()
        purchase_map = {(str(p.supplier_id), p.invoice_number): p for p in purchases}
    receipt_ids = [row.id for row in receipts]
    summary_map: dict[int, dict[str, object]] = {
        rid: {"item_count": 0, "earliest_expiry": None, "batch_summary": None}
        for rid in receipt_ids
    }
    if receipt_ids:
        item_rows = shared_db.execute(
            select(
                ReceiptImportItem.receipt_import_id,
                ReceiptImportItem.expiry_date,
                ReceiptImportItem.batch_number,
            ).where(ReceiptImportItem.receipt_import_id.in_(receipt_ids))
        ).all()
        grouped_expiries: dict[int, list] = {}
        grouped_batches: dict[int, set[str]] = {}
        for rid, expiry_date, batch_number in item_rows:
            summary_map[rid]["item_count"] = int(summary_map[rid]["item_count"]) + 1
            if expiry_date is not None:
                grouped_expiries.setdefault(rid, []).append(expiry_date)
            if batch_number and batch_number.strip():
                grouped_batches.setdefault(rid, set()).add(batch_number.strip())
        for rid, expiries in grouped_expiries.items():
            summary_map[rid]["earliest_expiry"] = min(expiries).isoformat()
        for rid, batch_set in grouped_batches.items():
            batches = sorted(batch_set)
            if len(batches) > 3:
                summary_map[rid]["batch_summary"] = f"{', '.join(batches[:3])} (+{len(batches) - 3} more)"
            else:
                summary_map[rid]["batch_summary"] = ", ".join(batches)
    return [
        {
            key: value
            for key, value in serialize_receipt(
                row,
                supplier_gstin=gstin_map.get(str(row.supplier_id)) if row.supplier_id is not None else None,
                include_items=False,
                purchase=(
                    purchase_map.get((str(row.supplier_id), row.invoice_number))
                    if row.supplier_id is not None and row.invoice_number
                    else None
                ),
                item_summary=summary_map.get(row.id),
            ).items()
            if key != "items"
        }
        for row in receipts
    ]


@router.get("/{import_id}")
def get_receipt_import_detail(
    import_id: int,
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db)
):
    """Retrieve detailed receipt extraction with line items and confidence scores for human verification."""
    _set_receipt_tenant(shared_db, user)
    receipt = shared_db.scalar(
        select(ReceiptImport)
        .options(selectinload(ReceiptImport.items).joinedload(ReceiptImportItem.matched_product))
        .where(ReceiptImport.id == import_id)
    )
    if not receipt:
        raise HTTPException(404, "Receipt import not found")
    supplier_gstin = (
        shared_db.scalar(select(Supplier.gstin).where(Supplier.id == receipt.supplier_id).limit(1))
        if receipt.supplier_id is not None
        else None
    )
    purchase = (
        shared_db.scalar(
            select(Purchase)
            .where(
                Purchase.supplier_id == receipt.supplier_id,
                Purchase.invoice_number == receipt.invoice_number,
            )
            .limit(1)
        )
        if receipt.supplier_id is not None and receipt.invoice_number
        else None
    )
    return serialize_receipt(receipt, supplier_gstin=supplier_gstin, purchase=purchase)


@router.post("/{import_id}/mark-paid")
@limiter.limit("20/minute")
def mark_receipt_paid(
    request: Request,
    import_id: int,
    user: User = Depends(require_permission("receipt.import")),
    shared_db: Session = Depends(get_db),
):
    """Mark an imported receipt's linked supplier purchase as PAID."""
    _set_receipt_tenant(shared_db, user)
    receipt = shared_db.scalar(
        select(ReceiptImport)
        .options(selectinload(ReceiptImport.items).joinedload(ReceiptImportItem.matched_product))
        .where(ReceiptImport.id == import_id)
    )
    if not receipt:
        raise HTTPException(404, "Receipt import not found")
    if receipt.processing_status != "imported" or receipt.supplier_id is None or not receipt.invoice_number:
        raise HTTPException(409, "Receipt must be imported before marking payment as paid.")
    purchase = shared_db.scalar(
        select(Purchase)
        .where(
            Purchase.supplier_id == receipt.supplier_id,
            Purchase.invoice_number == receipt.invoice_number,
        )
        .with_for_update()
        .limit(1)
    )
    if not purchase:
        raise HTTPException(409, "No linked purchase record found for this receipt.")
    if purchase.payment_status != "PAID":
        purchase.payment_status = "PAID"
        shared_db.add(AuditLog(
            business_id=user.business_id,
            user_id=user.id,
            action="RECEIPT_PAYMENT_CONFIRMED",
            entity="receipt_imports",
            entity_id=str(import_id),
            payload={
                "purchase_id": purchase.id,
                "invoice_number": receipt.invoice_number,
                "payment_status": "PAID",
            },
        ))
        shared_db.commit()
    supplier_gstin = shared_db.scalar(select(Supplier.gstin).where(Supplier.id == receipt.supplier_id).limit(1))
    return serialize_receipt(receipt, supplier_gstin=supplier_gstin, purchase=purchase)


@router.post("/{import_id}/confirm")
@limiter.limit("10/minute")
def confirm_and_import(
    request: Request,
    import_id: int,
    payload: ReceiptConfirmPayload,
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db),
):
    """
    Human verification confirmation step!
    Executes atomic database transaction:
    - Creates or updates supplier
    - Creates or updates local inventory products
    - Creates batches
    - Records inventory transactions
    - Creates purchase record & purchase items
    - Updates receipt status to 'imported'
    - Writes audit log
    Rolls back cleanly on any failure.
    """
    _set_receipt_tenant(shared_db, user)
    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    needs_master = any(not item.matched_product_id and item.master_product_id for item in payload.items)
    master_db = _open_master_db_safe(business_type) if needs_master else None
    try:
        result = confirm_shared_receipt(
            db=shared_db,
            import_id=import_id,
            user_email=user.email,
            payload=payload.model_dump(),
            master_db=master_db,
            actor_user_id=user.id,
        )
    finally:
        if master_db is not None:
            master_db.close()
    return result
