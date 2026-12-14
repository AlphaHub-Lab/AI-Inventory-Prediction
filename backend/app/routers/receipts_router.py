"""
Receipt & Invoice AI Processing Endpoints
Restricted operational exception: Available to Administrator, Business Owner,
and Associate (only when receipt permissions are explicitly granted).
"""

from typing import List, Optional
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..dependencies import get_current_user, get_master_db, require_receipt_ai
from ..models import ReceiptImport, User
from ..rate_limit import limiter
from ..services.receipt_service import (
    compute_file_hash,
    extract_text_from_image,
    extract_text_from_pdf_with_ocr,
    parse_receipt_text_or_vision,
    validate_receipt_file
)
from ..services.shared_receipts import (
    confirm_shared_receipt,
    match_shared_products,
    save_shared_receipt,
    serialize_receipt,
)

router = APIRouter(prefix="/api/receipts", tags=["Receipt AI"])


def _set_receipt_tenant(db: Session, user: User) -> None:
    if user.role == "admin" or user.business_id is None:
        raise HTTPException(403, "Select an active business workspace before using receipts.")
    db.info["business_id"] = user.business_id
    inspector = inspect(db.get_bind())
    required_tables = {
        "tenant_receipt_imports", "tenant_receipt_import_items",
        "supplier_purchases", "supplier_purchase_items",
    }
    required_product_columns = {"purchase_price", "mrp", "gst_percentage", "barcode"}
    if not required_tables.issubset(set(inspector.get_table_names())) or not required_product_columns.issubset(
        {column["name"] for column in inspector.get_columns("products")}
    ):
        raise HTTPException(503, "Shared receipt storage is not migrated yet. Apply Alembic migration 0013_shared_receipts_purchases.")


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
    items: List[ReceiptItemUpdate]


@router.post("/upload", status_code=201)
@limiter.limit("10/minute")
async def upload_and_process_receipt(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db),
    master_db: Session = Depends(get_master_db),
):
    """
    Upload an image, PDF, CSV, Excel, or text invoice.
    Validates file, extracts image text locally with Tesseract, PDF text, or structured data,
    matches products against the current business catalog,
    and stages the receipt in review_required status for human verification.
    """
    file_bytes = await file.read()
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

    _set_receipt_tenant(shared_db, user)
    # Tenant products are scoped in the shared session; master catalog is read-only.
    matched_items = match_shared_products(parsed_data["items"], shared_db, master_db)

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
    return [{key: value for key, value in serialize_receipt(row).items() if key != "items"} for row in receipts]


@router.get("/{import_id}")
def get_receipt_import_detail(
    import_id: int,
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db)
):
    """Retrieve detailed receipt extraction with line items and confidence scores for human verification."""
    _set_receipt_tenant(shared_db, user)
    receipt = shared_db.scalar(select(ReceiptImport).where(ReceiptImport.id == import_id))
    if not receipt:
        raise HTTPException(404, "Receipt import not found")
    return serialize_receipt(receipt)


@router.post("/{import_id}/confirm")
@limiter.limit("10/minute")
def confirm_and_import(
    request: Request,
    import_id: int,
    payload: ReceiptConfirmPayload,
    user: User = Depends(require_receipt_ai),
    shared_db: Session = Depends(get_db),
    master_db: Session = Depends(get_master_db),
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
    result = confirm_shared_receipt(
        db=shared_db,
        import_id=import_id,
        user_email=user.email,
        payload=payload.model_dump(),
        master_db=master_db,
    )
    return result
