"""
Dedicated Universal Reorder Management & Stock Ingestion Router
Supports:
- Universal multi-store adaptability (Grocery, Medical, Stationery, Food, Dairy, Clothing, Others)
- Expired & Expiring Soon stock detection with configurable warning periods (no expiry forced on clothing/stationery)
- Automatic replenishment detection (current_stock <= reorder_level)
- Strict deduplication: Low Stock + Expired merged into one multi-reason reorder row
- Variant-aware reorders for clothing and apparel (Size, Color, Style)
- Product-specific decimal and integer quantity controls (kg, g, L, ml, piece, pack, box, set, pair)
- Multi-format CSV export with BOM, escaped quotes/commas, string-preserved barcodes (leading zeros intact), and store-tailored columns
- Physical stock receiving into local inventory (single & bulk receiving, separate receive quantity, partial/full delivery tracking)
- Wholesaler delivery file ingestion (.csv, .xlsx, .xls, .json, .txt, .pdf, .png, .jpg)
- File hash deduplication (detects duplicate delivery uploads before stock update)
- Product matching hierarchy: 1. Barcode > 2. SKU > 3. Serial > 4. Variant > 5. Exact Name > 6. Fuzzy Match
- Ambiguous match review ('needs_review' with candidate matches) and unknown product handling ('not_found')
- Server-authoritative atomic database transactions with SELECT FOR UPDATE concurrency protection
- Full inventory transaction and stock receiving audit history
"""

import logging
import math
import re
import json
import uuid
from ..dates import business_today
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from ..dependencies import get_local_db, get_master_db, require_permission
from ..rate_limit import limiter
from ..models import User
from ..services.receipt_service import (
    check_duplicate_delivery,
    clean_str_code,
    compute_file_hash,
    extract_text_from_image,
    extract_text_from_pdf_with_ocr,
    match_items_with_catalogs,
    parse_receipt_text_or_vision,
    read_upload_limited,
    validate_receipt_file,
)
from ..services.reorder_service import (
    ACTIVE_REORDER_STATUSES,
    DEFAULT_PO_DELIVERY_DAYS,
    OPEN_BASKET_STATUSES,
    ORDER_PERMISSION_CREATE,
    PREVIOUS_PO_DELIVERY_DAYS,
    REORDER_PERMISSION_CREATE,
    REORDER_PERMISSION_UPDATE,
    REORDER_PERMISSION_VIEW,
    REORDER_STATUS_DRAFT,
    check_wholesaler_duplicate_guard,
    compute_receive_status,
    escape_like,
    format_reorder_csv_rows,
    group_items_by_supplier,
    merge_reorder_reason,
    normalize_wholesaler_upload_items,
    parse_positive_int_ids,
    summarize_wholesaler_items,
    validate_non_negative_finite,
    validate_positive_quantity,
    validate_reorder_status,
    validate_wholesaler_confirm_rows,
)
from ..services.store_config import get_store_capability

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/reorders", tags=["Reorder List"])


class ReorderItemInput(BaseModel):
    product_id: Optional[int] = None
    product_name: Optional[str] = Field(None, min_length=2, max_length=255)
    product_unit: Optional[str] = Field(None, min_length=1, max_length=50)
    product_category: Optional[str] = Field(None, max_length=150)
    product_size: Optional[str] = Field(None, max_length=50)
    product_color: Optional[str] = Field(None, max_length=50)
    product_style: Optional[str] = Field(None, max_length=100)
    supplier_name: Optional[str] = Field(None, max_length=255)
    purchase_price: Optional[float] = Field(None, ge=0)
    supplier_id: Optional[int] = None
    suggested_quantity: float = Field(default=10.0, gt=0)
    selected_quantity: float = Field(default=10.0, gt=0)
    source: str = "manual"
    reason: Optional[str] = "Manual addition"
    notes: Optional[str] = None
    mode: Optional[str] = "prompt"  # 'prompt' | 'increase' | 'replace'
    force_update: Optional[bool] = False


class ReorderItemUpdate(BaseModel):
    selected_quantity: Optional[float] = Field(None, gt=0)
    supplier_id: Optional[int] = None
    status: Optional[str] = None
    reason: Optional[str] = None
    notes: Optional[str] = None


class CreatePOFromReorderInput(BaseModel):
    supplier_id: int
    reorder_item_ids: List[int]
    expected_delivery: Optional[str] = None


class ReorderPreviousPurchaseInput(BaseModel):
    purchase_id: int
    adjust_quantities: Optional[Dict[int, float]] = None


class ReceiveItemInput(BaseModel):
    reorder_id: Optional[int] = None
    product_id: int
    received_quantity: float = Field(gt=0, default=1.0)
    batch_number: Optional[str] = None
    serial_number: Optional[str] = None
    expiry_date: Optional[str] = None
    purchase_price: Optional[float] = None
    mrp: Optional[float] = None
    barcode: Optional[str] = None
    size: Optional[str] = None
    color: Optional[str] = None
    note: Optional[str] = None


class ReceiveStockInput(BaseModel):
    items: List[ReceiveItemInput]
    general_note: Optional[str] = None


class WholesalerConfirmItem(BaseModel):
    id: Optional[int] = None
    product_id: Optional[int] = None
    matched_product_id: Optional[int] = None
    master_product_id: Optional[str] = None
    raw_product_name: Optional[str] = None
    product_name: str
    quantity: float = Field(gt=0, default=1.0)
    unit: Optional[str] = "unit"
    barcode: Optional[str] = None
    serial_number: Optional[str] = None
    batch_number: Optional[str] = None
    expiry_date: Optional[str] = None
    purchase_price: Optional[float] = 0.0
    selling_price: Optional[float] = None
    mrp: Optional[float] = None
    gst_percentage: Optional[float] = None
    size: Optional[str] = None
    color: Optional[str] = None
    style: Optional[str] = None
    variant_name: Optional[str] = None


class WholesalerConfirmRequest(BaseModel):
    import_id: Optional[int] = None
    supplier_name: Optional[str] = "Wholesaler"
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    file_hash: Optional[str] = None
    items: List[WholesalerConfirmItem]
    note: Optional[str] = None


def sync_reorder_stock(local_db: Session, business_type: str = "grocery") -> int:
    """
    Scans local business inventory according to store capability:
    1. Condition A: Low Stock (current stock is below 20% of reorder level)
    2. Condition B: Expired Stock (expiry_date <= CURRENT_DATE and quantity > 0)
    3. Condition C: Expiring Soon Stock (expiry_date <= CURRENT_DATE + warning_days)
       * Expiry checks only apply if store capability allows expiry (skipped for clothing/stationery).
    4. NO DUPLICATE REORDER ROWS:
       Merges Low Stock + Expired into a single consolidated reorder row with dual reasons.
    5. Preserves variant identity for clothing/apparel.
    """
    cap = get_store_capability(business_type)
    supports_expiry = cap["features"].get("expiry", False)
    warning_days = cap.get("expiry_warning_days", 7)

    expired_map: Dict[int, Dict[str, Any]] = {}
    expiring_soon_map: Dict[int, Dict[str, Any]] = {}

    if supports_expiry:
        # Fetch products with expired batches
        expired_rows = local_db.execute(text("""
            SELECT ib.product_id,
                   COALESCE(SUM(ib.quantity), 0) as expired_qty,
                   MIN(ib.expiry_date) as earliest_expiry
            FROM inventory_batches ib
            JOIN products p ON ib.product_id = p.id
            WHERE ib.expiry_date <= CURRENT_DATE AND ib.quantity > 0 AND p.status = 'active'
            GROUP BY ib.product_id
        """)).fetchall()
        expired_map = {r[0]: {"expired_qty": float(r[1]), "earliest_expiry": r[2]} for r in expired_rows}

        # Fetch products expiring soon within warning period
        if warning_days > 0:
            cutoff_date = business_today() + timedelta(days=warning_days)
            expiring_rows = local_db.execute(text("""
                SELECT ib.product_id,
                       COALESCE(SUM(ib.quantity), 0) as expiring_qty,
                       MIN(ib.expiry_date) as earliest_expiry
                FROM inventory_batches ib
                JOIN products p ON ib.product_id = p.id
                WHERE ib.expiry_date > CURRENT_DATE AND ib.expiry_date <= :cutoff
                  AND ib.quantity > 0 AND p.status = 'active'
                GROUP BY ib.product_id
            """), {"cutoff": cutoff_date}).fetchall()
            expiring_soon_map = {r[0]: {"expiring_qty": float(r[1]), "earliest_expiry": r[2]} for r in expiring_rows}

    # Fetch products with low stock
    low_rows = local_db.execute(text("""
        SELECT p.id, p.current_stock, p.reorder_level, p.supplier_id, p.purchase_price, p.unit, p.target_stock
        FROM products p
        WHERE p.reorder_level > 0 AND p.current_stock * 5 < p.reorder_level AND p.status = 'active'
    """)).fetchall()
    low_map = {
        r[0]: {
            "current_stock": float(r[1] or 0),
            "reorder_level": float(r[2] or 0),
            "supplier_id": r[3],
            "purchase_price": float(r[4] or 0),
            "unit": r[5] or "unit",
            "target_stock": float(r[6] or 0),
        } for r in low_rows
    }

    candidate_ids = set(expired_map.keys()) | set(expiring_soon_map.keys()) | set(low_map.keys())
    if not candidate_ids:
        return 0

    synced_count = 0
    for pid in candidate_ids:
        prod = local_db.execute(text("""
            SELECT id, current_stock, reorder_level, supplier_id, purchase_price, product_name, unit, target_stock, size, color
            FROM products WHERE id = :id
        """), {"id": pid}).fetchone()
        if not prod:
            continue

        cstock = float(prod[1] or 0)
        rlevel = float(prod[2] or 0)
        sup_id = prod[3]
        cost = float(prod[4] or 0)
        pname = prod[5]
        punit = prod[6] or "unit"
        ptarget = float(prod[7] or 0)
        psize = prod[8]
        pcolor = prod[9]

        # Get last purchase order history
        last_order = local_db.execute(text("""
            SELECT pi.quantity, pur.purchase_date
            FROM purchase_items pi
            JOIN purchases pur ON pi.purchase_id = pur.id
            WHERE pi.product_id = :id
            ORDER BY pur.purchase_date DESC LIMIT 1
        """), {"id": pid}).fetchone()
        last_qty = float(last_order[0]) if last_order else 20.0
        last_date = last_order[1] if last_order else None

        is_exp = pid in expired_map
        is_expiring = pid in expiring_soon_map
        is_low = pid in low_map

        # Calculate target or suggested quantity
        base_target = ptarget if ptarget > 0 else (rlevel * 2)

        # Merge conditions via canonical helper to avoid duplicate/divergent rows
        exp_info = expired_map.get(pid) or {}
        soon_info = expiring_soon_map.get(pid) or {}
        expired_qty = exp_info.get("expired_qty", 0)
        expiring_qty = soon_info.get("expiring_qty", 0)
        source, reason = merge_reorder_reason(
            is_low=is_low,
            is_expired=is_exp,
            is_expiring=is_expiring,
            current_stock=cstock,
            reorder_level=rlevel,
            unit=punit,
            expired_qty=expired_qty,
            expiring_qty=expiring_qty,
            earliest_expiry=exp_info.get("earliest_expiry"),
            low_source="low_stock",
        )
        if is_exp and is_low:
            suggested_qty = max((base_target - cstock) + expired_qty, last_qty)
        elif is_exp:
            suggested_qty = max(expired_qty, last_qty or 10.0)
        elif is_low and is_expiring:
            suggested_qty = max(base_target - cstock + expiring_qty, last_qty)
        elif is_expiring:
            suggested_qty = max(expiring_qty, last_qty or 10.0)
        else:
            suggested_qty = max(base_target - cstock, last_qty or 20.0)

        # Enforce valid quantity steps / decimal constraints
        if not cap["allow_decimal_quantity"]:
            suggested_qty = max(1.0, float(math.ceil(suggested_qty)))
        suggested_qty = float(
            validate_positive_quantity(
                suggested_qty,
                "Suggested quantity",
                require_whole=False,
                business_type=business_type,
            )
        )

        # Upsert into reorder_list without creating duplicate rows
        local_db.execute(text("""
            INSERT INTO reorder_list (
                product_id, supplier_id, current_stock, reorder_level, target_stock,
                suggested_quantity, selected_quantity, received_quantity, last_order_date,
                last_order_quantity, status, source, reason, created_at, updated_at
            ) VALUES (
                :pid, :sid, :cstock, :rlevel, :ptarget,
                :sug, :sel, 0, :ldate,
                :lqty, 'pending', :src, :reason, NOW(), NOW()
            )
            ON CONFLICT (product_id) DO UPDATE SET
                current_stock = EXCLUDED.current_stock,
                reorder_level = EXCLUDED.reorder_level,
                target_stock = EXCLUDED.target_stock,
                suggested_quantity = EXCLUDED.suggested_quantity,
                selected_quantity = CASE
                    WHEN reorder_list.status = 'received' THEN EXCLUDED.suggested_quantity
                    WHEN reorder_list.selected_quantity <= 0 THEN EXCLUDED.suggested_quantity
                    ELSE reorder_list.selected_quantity
                END,
                supplier_id = COALESCE(reorder_list.supplier_id, EXCLUDED.supplier_id),
                last_order_date = EXCLUDED.last_order_date,
                last_order_quantity = EXCLUDED.last_order_quantity,
                source = EXCLUDED.source,
                reason = EXCLUDED.reason,
                status = CASE WHEN reorder_list.status = 'received' THEN 'pending' ELSE reorder_list.status END,
                updated_at = NOW()
        """), {
            "pid": pid,
            "sid": sup_id,
            "cstock": cstock,
            "rlevel": rlevel,
            "ptarget": ptarget,
            "sug": suggested_qty,
            "sel": suggested_qty,
            "ldate": last_date,
            "lqty": last_qty,
            "src": source,
            "reason": reason
        })
        synced_count += 1

    local_db.commit()
    return synced_count


@router.post("/auto-populate")
@limiter.limit("10/minute")
def trigger_auto_populate(
    request: Request,
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    local_db: Session = Depends(get_local_db)
):
    """Explicitly triggers auto-sync for low stock, expired, and expiring soon products."""
    b_type = getattr(user, "business_type_val", "grocery") or "grocery"
    count = sync_reorder_stock(local_db, b_type)
    return {
        "message": f"Reorder list auto-synced successfully. {count} product(s) analyzed and updated.",
        "synced_count": count,
        "business_type": b_type
    }


@router.get("/catalog-search")
def search_local_catalog(
    q: str = Query("", min_length=1),
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    local_db: Session = Depends(get_local_db)
):
    """Search products in store catalog to add them manually to reorder list."""
    term = f"%{escape_like(q.strip())}%"
    rows = local_db.execute(text("""
        SELECT p.id, p.sku, p.barcode, p.product_name, p.category, p.current_stock,
               p.reorder_level, p.target_stock, p.purchase_price, p.supplier_id, s.name as supplier_name,
               p.unit, p.pack_size, p.size, p.color, p.style, p.variant_name
        FROM products p
        LEFT JOIN suppliers s ON p.supplier_id = s.id
        WHERE p.status = 'active'
          AND (p.product_name ILIKE :term ESCAPE '\\' OR p.sku ILIKE :term ESCAPE '\\' OR p.barcode ILIKE :term ESCAPE '\\'
               OR p.size ILIKE :term ESCAPE '\\' OR p.color ILIKE :term ESCAPE '\\' OR p.variant_name ILIKE :term ESCAPE '\\')
        ORDER BY p.product_name ASC
        LIMIT 30
    """), {"term": term}).fetchall()

    return [{
        "product_id": r[0],
        "sku": r[1],
        "barcode": r[2],
        "product_name": r[3],
        "category": r[4],
        "current_stock": float(r[5] or 0),
        "reorder_level": float(r[6] or 0),
        "target_stock": float(r[7] or 0),
        "purchase_price": float(r[8] or 0),
        "supplier_id": r[9],
        "supplier_name": r[10] or "Standard Supplier",
        "unit": r[11] or "unit",
        "pack_size": r[12],
        "size": r[13],
        "color": r[14],
        "style": r[15],
        "variant_name": r[16],
    } for r in rows]


@router.get("/overview")
def get_reorder_overview(
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    local_db: Session = Depends(get_local_db)
):
    """
    Returns comprehensive reorder overview adapted to the active store/business type:
    - store_capability: feature flags, units, quantity precision
    - summary: total reorders, low stock, expired, expiring soon, manual, partially received
    - low_stock
    - expired_stock
    - expiring_soon_stock
    - previously_ordered
    - frequently_ordered
    - recently_ordered
    - suggested_reorders
    - pending_reorders (with remaining quantities, batch/serial/variant fields)
    - completed_reorders
    - receiving_history
    """
    b_type = getattr(user, "business_type_val", "grocery") or "grocery"
    cap = get_store_capability(b_type)

    # 1. Low Stock Products (read-only, auto-sync is triggered via POST /auto-populate)
    low_stock_rows = local_db.execute(text("""
        SELECT p.id, p.sku, p.barcode, p.product_name, p.brand, p.category, p.current_stock,
               p.reorder_level, p.target_stock, p.purchase_price, p.selling_price, p.supplier_id,
               s.name as supplier_name, p.unit, p.pack_size, p.size, p.color, p.style, p.variant_name,
               (SELECT pi.quantity FROM purchase_items pi WHERE pi.product_id = p.id ORDER BY pi.id DESC LIMIT 1) as last_qty,
               (SELECT pur.purchase_date FROM purchases pur JOIN purchase_items pi ON pur.id = pi.purchase_id WHERE pi.product_id = p.id ORDER BY pur.id DESC LIMIT 1) as last_date
        FROM products p
        LEFT JOIN suppliers s ON p.supplier_id = s.id
        WHERE p.reorder_level > 0 AND p.current_stock * 5 < p.reorder_level AND p.status = 'active'
        ORDER BY (p.current_stock - p.reorder_level) ASC
        LIMIT 100
    """)).fetchall()

    low_stock = [{
        "product_id": r[0],
        "sku": r[1],
        "barcode": r[2],
        "product_name": r[3],
        "brand": r[4],
        "category": r[5],
        "current_stock": float(r[6] or 0),
        "reorder_level": float(r[7] or 0),
        "target_stock": float(r[8] or 0),
        "purchase_price": float(r[9] or 0),
        "selling_price": float(r[10] or 0),
        "supplier_id": r[11],
        "supplier_name": r[12] or "Default Supplier",
        "unit": r[13] or "unit",
        "pack_size": r[14],
        "size": r[15],
        "color": r[16],
        "style": r[17],
        "variant_name": r[18],
        "last_order_quantity": float(r[19]) if r[19] is not None else 20.0,
        "last_order_date": r[20].isoformat() if r[20] else None,
        "suggested_quantity": max(float(r[7] or 10) * 2 - float(r[6] or 0), float(r[19] or 20.0)),
    } for r in low_stock_rows]

    # 3. Expired Stock Products (only if store supports expiry)
    expired_stock = []
    expiring_soon_stock = []
    if cap["features"].get("expiry", False):
        expired_rows = local_db.execute(text("""
            SELECT p.id, p.sku, p.barcode, p.product_name, p.brand, p.category, p.current_stock,
                   p.reorder_level, p.purchase_price, p.selling_price, p.supplier_id,
                   s.name as supplier_name, p.unit, p.pack_size,
                   SUM(ib.quantity) as expired_quantity,
                   MIN(ib.expiry_date) as earliest_expiry,
                   MAX(ib.expiry_date) as latest_expiry,
                   COUNT(ib.id) as expired_batches_count,
                   (SELECT pi.quantity FROM purchase_items pi WHERE pi.product_id = p.id ORDER BY pi.id DESC LIMIT 1) as last_qty,
                   (SELECT pur.purchase_date FROM purchases pur JOIN purchase_items pi ON pur.id = pi.purchase_id WHERE pi.product_id = p.id ORDER BY pur.id DESC LIMIT 1) as last_date
            FROM products p
            JOIN inventory_batches ib ON p.id = ib.product_id
            LEFT JOIN suppliers s ON p.supplier_id = s.id
            WHERE ib.expiry_date <= CURRENT_DATE AND ib.quantity > 0 AND p.status = 'active'
            GROUP BY p.id, p.sku, p.barcode, p.product_name, p.brand, p.category, p.current_stock,
                     p.reorder_level, p.purchase_price, p.selling_price, p.supplier_id, s.name, p.unit, p.pack_size
            ORDER BY earliest_expiry ASC
            LIMIT 100
        """)).fetchall()

        expired_stock = [{
            "product_id": r[0],
            "sku": r[1],
            "barcode": r[2],
            "product_name": r[3],
            "brand": r[4],
            "category": r[5],
            "current_stock": float(r[6] or 0),
            "reorder_level": float(r[7] or 0),
            "purchase_price": float(r[8] or 0),
            "selling_price": float(r[9] or 0),
            "supplier_id": r[10],
            "supplier_name": r[11] or "Default Supplier",
            "unit": r[12] or "unit",
            "pack_size": r[13],
            "expired_quantity": float(r[14] or 0),
            "earliest_expiry": r[15].isoformat() if r[15] else None,
            "latest_expiry": r[16].isoformat() if r[16] else None,
            "expired_batches_count": r[17],
            "last_order_quantity": float(r[18]) if r[18] is not None else 20.0,
            "last_order_date": r[19].isoformat() if r[19] else None,
            "suggested_quantity": max(float(r[14] or 0), float(r[18] or 10.0)),
        } for r in expired_rows]

        # Expiring Soon
        warning_days = cap.get("expiry_warning_days", 7)
        if warning_days > 0:
            cutoff = business_today() + timedelta(days=warning_days)
            soon_rows = local_db.execute(text("""
                SELECT p.id, p.sku, p.barcode, p.product_name, p.brand, p.category, p.current_stock,
                       p.reorder_level, p.purchase_price, p.supplier_id, s.name as supplier_name,
                       p.unit, p.pack_size, SUM(ib.quantity) as expiring_qty, MIN(ib.expiry_date) as earliest_exp
                FROM products p
                JOIN inventory_batches ib ON p.id = ib.product_id
                LEFT JOIN suppliers s ON p.supplier_id = s.id
                WHERE ib.expiry_date > CURRENT_DATE AND ib.expiry_date <= :cutoff
                  AND ib.quantity > 0 AND p.status = 'active'
                GROUP BY p.id, p.sku, p.barcode, p.product_name, p.brand, p.category, p.current_stock,
                         p.reorder_level, p.purchase_price, p.supplier_id, s.name, p.unit, p.pack_size
                ORDER BY earliest_exp ASC
                LIMIT 100
            """), {"cutoff": cutoff}).fetchall()

            expiring_soon_stock = [{
                "product_id": r[0],
                "sku": r[1],
                "barcode": r[2],
                "product_name": r[3],
                "brand": r[4],
                "category": r[5],
                "current_stock": float(r[6] or 0),
                "reorder_level": float(r[7] or 0),
                "purchase_price": float(r[8] or 0),
                "supplier_id": r[9],
                "supplier_name": r[10] or "Default Supplier",
                "unit": r[11] or "unit",
                "pack_size": r[12],
                "expiring_quantity": float(r[13] or 0),
                "earliest_expiry": r[14].isoformat() if r[14] else None,
                "suggested_quantity": float(r[13] or 10.0),
            } for r in soon_rows]

    # 4. Previously Ordered Items
    prev_ordered_rows = local_db.execute(text("""
        SELECT p.id, p.sku, p.barcode, p.product_name, p.current_stock, p.reorder_level,
               s.id as supplier_id, s.name as supplier_name,
               pi.unit_price, pi.quantity as last_qty, pur.purchase_date as last_date,
               pur.id as purchase_id, p.unit, p.size, p.color
        FROM purchase_items pi
        JOIN purchases pur ON pi.purchase_id = pur.id
        JOIN products p ON pi.product_id = p.id
        LEFT JOIN suppliers s ON pur.supplier_id = s.id
        ORDER BY pur.purchase_date DESC, pi.id DESC
        LIMIT 50
    """)).fetchall()

    previously_ordered = [{
        "product_id": r[0],
        "sku": r[1],
        "barcode": r[2],
        "product_name": r[3],
        "current_stock": float(r[4] or 0),
        "reorder_level": float(r[5] or 0),
        "supplier_id": r[6],
        "supplier_name": r[7] or "Verified Supplier",
        "previous_price": float(r[8] or 0),
        "last_order_quantity": float(r[9] or 0),
        "last_order_date": r[10].isoformat() if r[10] else None,
        "purchase_id": r[11],
        "unit": r[12] or "unit",
        "size": r[13],
        "color": r[14],
        "suggested_quantity": float(r[9] or 10),
    } for r in prev_ordered_rows]

    # 5. Frequently Ordered Items
    freq_rows = local_db.execute(text("""
        SELECT p.id, p.sku, p.barcode, p.product_name, COUNT(pi.id) as order_count,
               AVG(pi.quantity) as avg_qty, p.current_stock, p.reorder_level,
               p.supplier_id, s.name as supplier_name, p.unit, p.size, p.color
        FROM purchase_items pi
        JOIN products p ON pi.product_id = p.id
        LEFT JOIN suppliers s ON p.supplier_id = s.id
        GROUP BY p.id, p.sku, p.barcode, p.product_name, p.current_stock, p.reorder_level, p.supplier_id, s.name, p.unit, p.size, p.color
        ORDER BY order_count DESC
        LIMIT 20
    """)).fetchall()

    frequently_ordered = [{
        "product_id": r[0],
        "sku": r[1],
        "barcode": r[2],
        "product_name": r[3],
        "order_count": r[4],
        "average_quantity": round(float(r[5] or 0), 1),
        "current_stock": float(r[6] or 0),
        "reorder_level": float(r[7] or 0),
        "supplier_id": r[8],
        "supplier_name": r[9] or "Preferred Vendor",
        "unit": r[10] or "unit",
        "size": r[11],
        "color": r[12],
        "suggested_quantity": round(float(r[5] or 20)),
    } for r in freq_rows]

    # 6. Recently Ordered Items (last 30 days)
    cutoff_date = business_today() - timedelta(days=30)
    rec_rows = local_db.execute(text("""
        SELECT DISTINCT ON (p.id) p.id, p.sku, p.barcode, p.product_name, pur.purchase_date,
               pi.quantity, pi.unit_price, s.name as supplier_name, pur.id as purchase_id, p.unit, p.size, p.color
        FROM purchases pur
        JOIN purchase_items pi ON pur.id = pi.purchase_id
        JOIN products p ON pi.product_id = p.id
        LEFT JOIN suppliers s ON pur.supplier_id = s.id
        WHERE pur.purchase_date >= :cutoff
        ORDER BY p.id, pur.purchase_date DESC
        LIMIT 25
    """), {"cutoff": cutoff_date}).fetchall()

    recently_ordered = [{
        "product_id": r[0],
        "sku": r[1],
        "barcode": r[2],
        "product_name": r[3],
        "order_date": r[4].isoformat() if r[4] else None,
        "quantity": float(r[5] or 0),
        "unit_price": float(r[6] or 0),
        "supplier_name": r[7] or "Vendor",
        "purchase_id": r[8],
        "unit": r[9] or "unit",
        "size": r[10],
        "color": r[11],
    } for r in rec_rows]

    # 7. Suggested Reorders
    suggested = []
    for item in low_stock:
        suggested.append({
            "product_id": item["product_id"],
            "product_name": item["product_name"],
            "barcode": item.get("barcode"),
            "sku": item.get("sku"),
            "size": item.get("size"),
            "color": item.get("color"),
            "unit": item.get("unit"),
            "current_stock": item["current_stock"],
            "reorder_level": item["reorder_level"],
            "last_ordered_quantity": item["last_order_quantity"],
            "last_order_date": item["last_order_date"],
            "supplier_id": item["supplier_id"],
            "supplier_name": item["supplier_name"],
            "suggested_quantity": item["suggested_quantity"],
            "reason": "Stock below reorder threshold",
        })

    # 8. Pending & Partially Received Items in Reorder List
    pending_rows = local_db.execute(text("""
        SELECT rl.id, rl.product_id, p.product_name, p.sku, p.barcode, p.category, p.brand,
               rl.supplier_id, s.name as supplier_name, rl.current_stock, rl.reorder_level, rl.target_stock,
               rl.suggested_quantity, rl.selected_quantity, COALESCE(rl.received_quantity, 0),
               rl.last_order_date, rl.last_order_quantity, rl.status, p.purchase_price,
               rl.source, rl.reason, rl.notes, p.unit, p.pack_size, p.size, p.color, p.style, p.variant_name
        FROM reorder_list rl
        JOIN products p ON rl.product_id = p.id
        LEFT JOIN suppliers s ON rl.supplier_id = s.id
        WHERE rl.status IN ('pending', 'partially_received', 'ordered')
        ORDER BY rl.created_at DESC
    """)).fetchall()

    pending_reorders = []
    partially_received_count = 0
    manual_reorders_count = 0

    for r in pending_rows:
        sel_qty = float(r[13] or 0)
        recv_qty = float(r[14] or 0)
        rem_qty = max(sel_qty - recv_qty, 0.0)
        cost_price = float(r[18] or 0)
        status_val = r[17] or "pending"
        source_val = r[19] or "low_stock"

        if status_val == "partially_received":
            partially_received_count += 1
        if source_val == "manual":
            manual_reorders_count += 1

        pending_reorders.append({
            "id": r[0],
            "product_id": r[1],
            "product_name": r[2],
            "sku": r[3],
            "barcode": r[4],
            "category": r[5],
            "brand": r[6],
            "supplier_id": r[7],
            "supplier_name": r[8] or "Vendor",
            "current_stock": float(r[9] or 0),
            "reorder_level": float(r[10] or 0),
            "target_stock": float(r[11] or 0),
            "suggested_quantity": float(r[12] or 0),
            "selected_quantity": sel_qty,
            "received_quantity": recv_qty,
            "remaining_quantity": rem_qty,
            "last_order_date": r[15].isoformat() if r[15] else None,
            "last_order_quantity": float(r[16] or 0),
            "status": status_val,
            "purchase_price": cost_price,
            "estimated_cost": round(cost_price * rem_qty, 2),
            "source": source_val,
            "reason": r[20] or "Replenishment required",
            "notes": r[21],
            "unit": r[22] or "unit",
            "pack_size": r[23],
            "size": r[24],
            "color": r[25],
            "style": r[26],
            "variant_name": r[27],
        })

    # 9. Completed Reorders
    po_rows = local_db.execute(text("""
        SELECT po.id, po.po_number, po.supplier_id, s.name as supplier_name,
               po.status, po.total_amount, po.created_at, po.expected_delivery,
               COUNT(poi.id) as item_count
        FROM purchase_orders po
        LEFT JOIN suppliers s ON po.supplier_id = s.id
        LEFT JOIN purchase_order_items poi ON po.id = poi.purchase_order_id
        GROUP BY po.id, po.po_number, po.supplier_id, s.name, po.status, po.total_amount, po.created_at, po.expected_delivery
        ORDER BY po.created_at DESC
        LIMIT 20
    """)).fetchall()

    completed_reorders = [{
        "id": r[0],
        "po_number": r[1],
        "supplier_id": r[2],
        "supplier_name": r[3] or "Supplier",
        "status": r[4],
        "total_amount": float(r[5] or 0),
        "created_at": r[6].isoformat() if r[6] else None,
        "expected_delivery": r[7].isoformat() if r[7] else None,
        "item_count": r[8],
    } for r in po_rows]

    # 10. Receiving History from inventory transactions
    recv_history_rows = local_db.execute(text("""
        SELECT it.id, it.product_id, p.product_name, p.sku, p.barcode,
               it.previous_stock, it.quantity, it.new_stock, p.unit,
               ib.lot_number, ib.serial_number, ib.expiry_date,
               it.performed_by, it.reference_id, it.note, it.timestamp
        FROM inventory_transactions it
        JOIN products p ON it.product_id = p.id
        LEFT JOIN inventory_batches ib ON it.batch_id = ib.id
        WHERE it.transaction_type IN ('REORDER_RECEIVED', 'Purchase')
        ORDER BY it.timestamp DESC
        LIMIT 40
    """)).fetchall()

    receiving_history = [{
        "id": r[0],
        "product_id": r[1],
        "product_name": r[2],
        "sku": r[3],
        "barcode": r[4],
        "previous_stock": float(r[5] or 0),
        "received_quantity": float(r[6] or 0),
        "new_stock": float(r[7] or 0),
        "unit": r[8] or "unit",
        "lot_number": r[9],
        "serial_number": r[10],
        "expiry_date": r[11].isoformat() if r[11] else None,
        "performed_by": r[12],
        "reference_id": r[13],
        "note": r[14],
        "received_at": r[15].isoformat() if r[15] else None,
    } for r in recv_history_rows]

    return {
        "business_type": b_type,
        "store_capability": cap,
        "summary": {
            "total_reorders": len(pending_reorders),
            "low_stock_count": len(low_stock),
            "expired_count": len(expired_stock),
            "expiring_soon_count": len(expiring_soon_stock),
            "manual_reorders_count": manual_reorders_count,
            "partially_received_count": partially_received_count,
        },
        "low_stock": low_stock,
        "expired_stock": expired_stock,
        "expiring_soon_stock": expiring_soon_stock,
        "previously_ordered": previously_ordered,
        "frequently_ordered": frequently_ordered,
        "recently_ordered": recently_ordered,
        "suggested_reorders": suggested,
        "pending_reorders": pending_reorders,
        "completed_reorders": completed_reorders,
        "receiving_history": receiving_history,
    }


@router.get("/export-csv")
def export_reorder_csv(
    ids: Optional[str] = Query(None, description="Comma-separated reorder item IDs. Defaults to all pending/partially received."),
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    local_db: Session = Depends(get_local_db)
):
    """
    Exports the reorder stock list into an Excel/Spreadsheet-safe UTF-8 CSV with BOM
    using the canonical schema and formula neutralization in reorder_service.
    """
    b_type = getattr(user, "business_type_val", "grocery") or "grocery"
    cap = get_store_capability(b_type)

    where_clause = "rl.status IN ('pending', 'partially_received', 'ordered')"
    params: Dict[str, Any] = {}
    id_list = parse_positive_int_ids(ids)
    if id_list is not None:
        where_clause += " AND rl.id = ANY(:ids)"
        params["ids"] = id_list

    sql = f"""
        SELECT p.product_name, p.id, p.sku, COALESCE(p.barcode, ''), COALESCE(p.unit, 'unit'),
               rl.current_stock, rl.reorder_level, rl.selected_quantity,
               COALESCE(rl.received_quantity, 0) as received_qty,
               GREATEST(rl.selected_quantity - COALESCE(rl.received_quantity, 0), 0) as remaining_qty,
               p.purchase_price,
               ROUND(GREATEST(rl.selected_quantity - COALESCE(rl.received_quantity, 0), 0) * p.purchase_price, 2) as estimated_cost,
               COALESCE(rl.reason, 'Stock Reorder'), COALESCE(s.name, 'Default Supplier'),
               COALESCE(rl.status, 'pending'), COALESCE(rl.notes, ''),
               p.size, p.color, p.style, p.variant_name, p.pack_size, p.brand,
               (SELECT ib.lot_number FROM inventory_batches ib WHERE ib.product_id = p.id AND ib.quantity > 0 ORDER BY ib.id DESC LIMIT 1) as latest_batch,
               (SELECT TO_CHAR(ib.expiry_date, 'YYYY-MM-DD') FROM inventory_batches ib WHERE ib.product_id = p.id AND ib.quantity > 0 ORDER BY ib.expiry_date ASC LIMIT 1) as earliest_exp
        FROM reorder_list rl
        JOIN products p ON rl.product_id = p.id
        LEFT JOIN suppliers s ON rl.supplier_id = s.id
        WHERE {where_clause}
        ORDER BY p.product_name ASC
    """
    rows = local_db.execute(text(sql), params).fetchall()
    row_dicts = [
        {
            "product_name": r[0],
            "product_id": r[1],
            "sku": str(r[2] or ""),
            "barcode": str(r[3] or ""),
            "unit": r[4],
            "current_stock": float(r[5] or 0),
            "reorder_level": float(r[6] or 0),
            "selected_quantity": float(r[7] or 0),
            "received_quantity": float(r[8] or 0),
            "remaining_quantity": float(r[9] or 0),
            "purchase_price": float(r[10] or 0),
            "estimated_cost": float(r[11] or 0),
            "reason": r[12],
            "supplier_name": r[13],
            "status": r[14],
            "notes": r[15],
            "size": r[16] or "",
            "color": r[17] or "",
            "style": r[18] or "",
            "variant_name": r[19] or "",
            "pack_size": r[20] or "",
            "batch_number": r[22] or "",
            "expiry_date": r[23] or "",
        }
        for r in rows
    ]
    csv_data, filename = format_reorder_csv_rows(row_dicts, capability=cap, business_type=b_type)

    return StreamingResponse(
        iter([csv_data.encode("utf-8")]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )


@router.post("/item")
@limiter.limit("20/minute")
def add_to_reorder(
    request: Request,
    body: ReorderItemInput,
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    local_db: Session = Depends(get_local_db)
):
    """
    Add a product manually to the pending reorder list.
    Includes duplicate protection (Section 51):
    Alerts store manager if product is already in the active reorder list,
    with options to Increase Quantity or Edit Existing.
    """
    b_type = getattr(user, "business_type_val", "grocery") or "grocery"
    valid_qty = float(
        validate_positive_quantity(
            body.selected_quantity, "Selected quantity", require_whole=False, business_type=b_type
        )
    )
    valid_suggested = float(
        validate_positive_quantity(
            body.suggested_quantity, "Suggested quantity", require_whole=False, business_type=b_type
        )
    )

    if body.product_id is None:
        if not body.product_name or not body.product_name.strip():
            raise HTTPException(422, "Choose a catalog product or enter a new product name.")
        local_db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"), {
            # Each tenant has its own local database, so the lock only needs to
            # serialize SKU allocation within this database.
            "lock_key": "local-product-sku-sequence"
        })
        existing_skus = local_db.execute(text("SELECT sku FROM products WHERE sku ~* '^SKU-[0-9]+$'")).fetchall()
        serials = [int(match.group(1)) for (sku,) in existing_skus if sku and (match := re.fullmatch(r"SKU-(\d+)", sku, re.IGNORECASE))]
        generated_sku = f"SKU-{max(serials, default=0) + 1:04d}"
        supplier_id = None
        if body.supplier_name and body.supplier_name.strip():
            name = body.supplier_name.strip()
            supplier_row = local_db.execute(text("SELECT id FROM suppliers WHERE lower(name) = lower(:name)"), {"name": name}).fetchone()
            if supplier_row:
                supplier_id = supplier_row[0]
            else:
                supplier_id = local_db.execute(text("INSERT INTO suppliers (name) VALUES (:name) RETURNING id"), {"name": name}).scalar()
        product_id = local_db.execute(text("""
            INSERT INTO products (
                sku, product_name, unit, current_stock, reorder_level, minimum_stock,
                maximum_stock, selling_price, purchase_price, supplier_id, category,
                size, color, style, variant_name, status
            ) VALUES (
                :sku, :name, :unit, 0, 0, 0, 500, 0, :purchase_price, :supplier_id,
                :category, :size, :color, :style, :variant_name, 'active'
            ) RETURNING id
        """), {
            "sku": generated_sku,
            "name": body.product_name.strip(),
            "unit": body.product_unit or "unit",
            "purchase_price": body.purchase_price or 0,
            "supplier_id": supplier_id,
            "category": body.product_category,
            "size": body.product_size,
            "color": body.product_color,
            "style": body.product_style,
            "variant_name": " ".join(value for value in (body.product_color, body.product_size) if value) or None,
        }).scalar()
        body.product_id = int(product_id)

    prod = local_db.execute(
        text("""
            SELECT id, current_stock, reorder_level, supplier_id, purchase_price, product_name, unit, size, color
            FROM products WHERE id = :id
        """),
        {"id": body.product_id}
    ).fetchone()
    if not prod:
        raise HTTPException(404, "Product not found in local catalog.")

    # Check for existing active reorder item
    existing = local_db.execute(text("""
        SELECT id, selected_quantity, received_quantity, status, reason
        FROM reorder_list
        WHERE product_id = :pid AND status IN ('pending', 'partially_received', 'ordered')
    """), {"pid": body.product_id}).fetchone()

    if existing and not body.force_update and body.mode == "prompt":
        return {
            "duplicate": True,
            "reorder_id": existing[0],
            "existing_reorder_id": existing[0],
            "current_requested_quantity": float(existing[1] or 0),
            "already_received_quantity": float(existing[2] or 0),
            "status": existing[3],
            "message": f'"{prod[5]}" is already in the active reorder list with requested quantity {float(existing[1] or 0)}. Choose to increase quantity or edit existing.'
        }

    final_qty = valid_qty
    if existing and body.mode == "increase":
        final_qty = float(existing[1] or 0) + valid_qty

    sup_id = body.supplier_id or prod[3]

    res = local_db.execute(text("""
        INSERT INTO reorder_list (
            product_id, supplier_id, current_stock, reorder_level,
            suggested_quantity, selected_quantity, received_quantity, status,
            source, reason, notes, created_at, updated_at
        ) VALUES (
            :pid, :sid, :cstock, :rlevel,
            :sug, :sel, 0, 'pending',
            :src, :reason, :notes, NOW(), NOW()
        )
        ON CONFLICT (product_id) DO UPDATE SET
            selected_quantity = :final_qty,
            received_quantity = CASE
                WHEN reorder_list.status = 'received' OR :mode = 'replace' THEN 0
                ELSE reorder_list.received_quantity
            END,
            suggested_quantity = CASE WHEN reorder_list.suggested_quantity <= 0 THEN :sug ELSE reorder_list.suggested_quantity END,
            supplier_id = COALESCE(reorder_list.supplier_id, EXCLUDED.supplier_id),
            reason = EXCLUDED.reason,
            notes = COALESCE(EXCLUDED.notes, reorder_list.notes),
            source = 'manual',
            status = 'pending',
            updated_at = NOW()
        RETURNING id
    """), {
        "pid": body.product_id,
        "sid": sup_id,
        "cstock": float(prod[1] or 0),
        "rlevel": float(prod[2] or 0),
        "sug": valid_suggested,
        "sel": valid_qty,
        "final_qty": final_qty,
        "mode": body.mode or "prompt",
        "src": body.source or "manual",
        "reason": body.reason or "Manual addition by store manager",
        "notes": body.notes
    })
    local_db.commit()
    reorder_id = res.fetchone()[0]

    return {
        "message": f'"{prod[5]}" added to reorder list (Qty: {final_qty} {prod[6] or "units"}).',
        "reorder_id": reorder_id,
        "quantity": final_qty
    }


@router.put("/item/{reorder_id}")
def update_reorder_item(
    reorder_id: int,
    body: ReorderItemUpdate,
    user: User = Depends(require_permission(REORDER_PERMISSION_UPDATE)),
    local_db: Session = Depends(get_local_db)
):
    """Edit requested quantity, supplier, reason, or notes for a reorder item."""
    fields = []
    params: Dict[str, Any] = {"id": reorder_id}
    b_type = getattr(user, "business_type_val", "grocery") or "grocery"

    if body.selected_quantity is not None:
        valid_qty = float(
            validate_positive_quantity(
                body.selected_quantity,
                "Selected quantity",
                require_whole=False,
                business_type=b_type,
            )
        )
        current_recv = local_db.execute(
            text("SELECT COALESCE(received_quantity, 0) FROM reorder_list WHERE id = :id"),
            {"id": reorder_id},
        ).fetchone()
        if current_recv is None:
            raise HTTPException(404, "Reorder item not found.")
        fields.append("selected_quantity = :qty")
        params["qty"] = max(valid_qty, float(current_recv[0] or 0))
    if body.supplier_id is not None:
        fields.append("supplier_id = :sid")
        params["sid"] = body.supplier_id
    if body.status is not None:
        fields.append("status = :status")
        params["status"] = validate_reorder_status(body.status, error_code=422)
    if body.reason is not None:
        fields.append("reason = :reason")
        params["reason"] = body.reason[:300]
    if body.notes is not None:
        fields.append("notes = :notes")
        params["notes"] = body.notes

    if not fields:
        return {"message": "No changes requested"}

    fields.append("updated_at = NOW()")
    sql = f"UPDATE reorder_list SET {', '.join(fields)} WHERE id = :id"
    result = local_db.execute(text(sql), params)
    if result.rowcount == 0:
        local_db.rollback()
        raise HTTPException(404, "Reorder item not found.")
    local_db.commit()

    return {"message": "Reorder item updated successfully."}


@router.delete("/item/{reorder_id}")
def remove_reorder_item(
    reorder_id: int,
    user: User = Depends(require_permission(REORDER_PERMISSION_UPDATE)),
    local_db: Session = Depends(get_local_db)
):
    """Remove item from pending reorder list without deleting the product itself."""
    result = local_db.execute(text("DELETE FROM reorder_list WHERE id = :id"), {"id": reorder_id})
    if result.rowcount == 0:
        local_db.rollback()
        raise HTTPException(404, "Reorder item not found.")
    local_db.commit()
    return {"message": "Item removed from pending reorder list."}


@router.post("/receive")
@limiter.limit("20/minute")
def receive_reorder_stock_into_inventory(
    request: Request,
    body: ReceiveStockInput,
    user: User = Depends(require_permission(REORDER_PERMISSION_UPDATE)),
    local_db: Session = Depends(get_local_db)
):
    """
    Physical Stock Receiving into Local Stock:
    - Supports receiving single item or bulk items (Select All).
    - Requires manager to enter actual received quantity (never assumes requested == received).
    - Supports full receipt and partial delivery (updates remaining quantity and sets status to 'partially_received').
    - Concurrency-safe: locks product row FOR UPDATE.
    - Server-authoritative transaction:
      1. Updates products.current_stock
      2. Creates inventory_batches (lot, serial, expiry, cost)
      3. Records inventory_transactions (type: 'REORDER_RECEIVED')
      4. Updates reorder_list item (marks received or partially_received)
    """
    if not body.items:
        raise HTTPException(400, "No items provided for stock receiving.")

    b_type = getattr(user, "business_type_val", "grocery") or "grocery"
    received_summary = []
    skipped_items = []
    total_qty_received = 0.0

    try:
        for idx, item in enumerate(body.items):
            pid = item.product_id
            recv_qty = float(
                validate_positive_quantity(
                    item.received_quantity,
                    f"Received quantity for product {pid}",
                    require_whole=False,
                    business_type=b_type,
                )
            )
            validated_cost = validate_non_negative_finite(item.purchase_price, f"Purchase price for product {pid}")
            validated_mrp = validate_non_negative_finite(item.mrp, f"MRP for product {pid}")

            # 1. Fetch current product record with FOR UPDATE row lock
            prod = local_db.execute(
                text("""
                    SELECT id, product_name, current_stock, purchase_price, barcode, unit, size, color
                    FROM products WHERE id = :id FOR UPDATE
                """),
                {"id": pid}
            ).fetchone()
            if not prod:
                skipped_items.append({"product_id": pid, "reason": "Product not found in local catalog."})
                continue

            prod_id, prod_name, curr_stock, curr_cost, curr_barcode, unit, psize, pcolor = prod
            prev_stock = float(curr_stock or 0)
            new_stock = prev_stock + recv_qty
            total_qty_received += recv_qty

            cost_price = validated_cost if validated_cost is not None else float(curr_cost or 0)
            barcode_val = item.barcode or curr_barcode
            lot_no = item.batch_number or item.serial_number or f"LOT-RECV-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}-{idx+1}"
            serial_no = clean_str_code(item.serial_number)

            # 2. Update Product Stock and Price
            local_db.execute(text("""
                UPDATE products
                SET current_stock = :new_stock,
                    purchase_price = CASE WHEN :cost > 0 THEN :cost ELSE purchase_price END,
                    mrp = COALESCE(:mrp, mrp),
                    barcode = COALESCE(:bc, barcode),
                    updated_at = NOW()
                WHERE id = :id
            """), {
                "new_stock": new_stock,
                "cost": cost_price,
                "mrp": validated_mrp,
                "bc": barcode_val,
                "id": prod_id
            })

            # 3. Create Inventory Batch
            exp_date_val = None
            if item.expiry_date:
                try:
                    exp_date_val = datetime.strptime(item.expiry_date[:10], "%Y-%m-%d").date()
                except Exception:
                    exp_date_val = None

            batch_res = local_db.execute(text("""
                INSERT INTO inventory_batches (
                    product_id, lot_number, serial_number, quantity, cost_price,
                    manufacturing_date, expiry_date, status, created_at
                ) VALUES (
                    :pid, :lot, :sn, :qty, :cost,
                    CURRENT_DATE, :exp, 'active', NOW()
                ) RETURNING id
            """), {
                "pid": prod_id,
                "lot": lot_no,
                "sn": serial_no,
                "qty": recv_qty,
                "cost": cost_price,
                "exp": exp_date_val
            })
            batch_id = batch_res.fetchone()[0]

            # 4. Record Inventory Transaction
            ref_code = f"RECV-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}-{idx+1}"
            note_str = item.note or body.general_note or f"Stock received into local inventory | Lot: {lot_no} | S/N: {serial_no or '-'}"
            local_db.execute(text("""
                INSERT INTO inventory_transactions (
                    product_id, batch_id, transaction_type, quantity,
                    previous_stock, new_stock, reference_id, performed_by, note, timestamp
                ) VALUES (
                    :pid, :bid, 'REORDER_RECEIVED', :qty,
                    :prev, :new, :ref, :user, :note, NOW()
                )
            """), {
                "pid": prod_id,
                "bid": batch_id,
                "qty": recv_qty,
                "prev": prev_stock,
                "new": new_stock,
                "ref": ref_code,
                "user": user.email,
                "note": note_str
            })

            # 5. Update Reorder List (Handle partial vs full delivery)
            new_status = "received"
            reorder_id_target = item.reorder_id

            if not reorder_id_target:
                active_rl = local_db.execute(text("""
                    SELECT id FROM reorder_list
                    WHERE product_id = :pid AND status IN ('pending', 'partially_received', 'ordered')
                    ORDER BY id DESC LIMIT 1
                """), {"pid": prod_id}).fetchone()
                if active_rl:
                    reorder_id_target = active_rl[0]

            if reorder_id_target:
                rl_row = local_db.execute(text("""
                    SELECT selected_quantity, COALESCE(received_quantity, 0), product_id, status
                    FROM reorder_list WHERE id = :rid FOR UPDATE
                """), {"rid": reorder_id_target}).fetchone()
                if rl_row:
                    requested_qty = float(rl_row[0] or 0)
                    prev_recv = float(rl_row[1] or 0)
                    if rl_row[2] != prod_id or rl_row[3] not in ACTIVE_REORDER_STATUSES:
                        raise HTTPException(422, "Reorder item does not match this product.")
                    cum_recv, new_status = compute_receive_status(
                        requested_qty,
                        prev_recv,
                        recv_qty,
                        product_name=prod_name,
                        reorder_id=reorder_id_target,
                    )

                    local_db.execute(text("""
                        UPDATE reorder_list
                        SET received_quantity = :cum_recv,
                            status = :st,
                            updated_at = NOW()
                        WHERE id = :rid
                    """), {
                        "cum_recv": cum_recv,
                        "st": new_status,
                        "rid": reorder_id_target
                    })

            received_summary.append({
                "product_id": prod_id,
                "product_name": prod_name,
                "received_quantity": recv_qty,
                "previous_stock": prev_stock,
                "new_stock": new_stock,
                "unit": unit or "unit",
                "batch_id": batch_id,
                "lot_number": lot_no,
                "serial_number": serial_no,
                "status": new_status,
                "barcode": barcode_val
            })

        local_db.commit()

        return {
            "status": "success",
            "message": (
                f"Successfully received {len(received_summary)} item(s) ({total_qty_received} total units) into local stock."
                + (f" Skipped {len(skipped_items)} nonexistent product(s)." if skipped_items else "")
            ),
            "received_count": len(received_summary),
            "total_units": total_qty_received,
            "items": received_summary,
            "skipped_product_ids": [entry["product_id"] for entry in skipped_items],
            "skipped_items": skipped_items,
        }

    except HTTPException:
        local_db.rollback()
        raise
    except Exception:
        local_db.rollback()
        logger.exception("Stock receiving transaction failed")
        raise HTTPException(500, "Stock receiving transaction failed and was rolled back.")


@router.post("/upload-wholesaler")
@limiter.limit("10/minute")
async def upload_wholesaler_document(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    local_db: Session = Depends(get_local_db),
    master_db: Session = Depends(get_master_db)
):
    """
    Wholesaler Document Ingestion Pipeline:
    1. Validates file format (.csv, .xlsx, .xls, .json, .txt, .pdf, .jpg, .png, .webp).
    2. Computes file hash to protect against duplicate deliveries (Section 52).
    3. Extracts line items, supplier, invoice, barcodes, serials, batch, expiry, sizes, colors.
    4. Matches items against catalog using strict priority:
       Barcode > SKU > Serial > Variant (Size/Color) > Exact Name > Fuzzy Match.
    5. Categorizes rows: 'matched', 'needs_review' (with candidate dropdown choices), 'not_found', 'invalid', 'duplicate'.
    6. Does NOT immediately modify stock — presents structured review preview for store manager confirmation.
    """
    file_bytes = await read_upload_limited(file)
    return await run_in_threadpool(_process_wholesaler_document, file, file_bytes, user, local_db, master_db)


def _process_wholesaler_document(file, file_bytes, user, local_db, master_db):
    ext = validate_receipt_file(file, file_bytes)

    # 1. Compute file hash and check duplicate delivery
    file_hash = compute_file_hash(file_bytes)

    raw_text = ""
    if ext in {".jpg", ".jpeg", ".png", ".webp"}:
        raw_text = extract_text_from_image(file_bytes)
    elif ext == ".pdf":
        raw_text = extract_text_from_pdf_with_ocr(file_bytes)
        if not raw_text.strip():
            raise HTTPException(422, "No readable text was found in this PDF. Check scan quality or enter delivery details manually.")
    elif ext == ".txt":
        raw_text = file_bytes.decode("utf-8-sig", errors="replace")

    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    extracted_data = parse_receipt_text_or_vision(
        raw_text=raw_text,
        filename=file.filename or f"wholesaler_doc{ext}",
        business_type=business_type,
        file_bytes=file_bytes
    )

    supplier_name = extracted_data.get("supplier_name", "Wholesaler")
    invoice_number = extracted_data.get("invoice_number", f"WS-{uuid.uuid4().hex[:6].upper()}")

    # Check duplicate delivery
    is_dup_delivery, dup_delivery_warning = check_duplicate_delivery(
        local_db=local_db,
        file_hash=file_hash,
        supplier_name=supplier_name,
        invoice_number=invoice_number
    )

    # Multi-signal catalog matching normalized via canonical helper (real candidates & prices)
    matched_items = normalize_wholesaler_upload_items(
        match_items_with_catalogs(extracted_data.get("items", []), local_db, master_db)
    )
    summary = summarize_wholesaler_items(matched_items)

    return {
        "status": "success",
        "filename": file.filename,
        "format": ext,
        "file_hash": file_hash,
        "duplicate_delivery_warning": dup_delivery_warning,
        "supplier_name": supplier_name,
        "invoice_number": invoice_number,
        "invoice_date": extracted_data.get("invoice_date", business_today().isoformat()),
        "subtotal": extracted_data.get("subtotal", 0.0),
        "total_amount": extracted_data.get("total_amount", 0.0),
        "items_count": len(matched_items),
        "summary": summary,
        "items": matched_items
    }


@router.post("/confirm-wholesaler")
@limiter.limit("10/minute")
def confirm_wholesaler_into_stock(
    request: Request,
    body: WholesalerConfirmRequest,
    user: User = Depends(require_permission(REORDER_PERMISSION_CREATE)),
    local_db: Session = Depends(get_local_db)
):
    """
    Final Wholesaler Stock Confirmation:
    - Server-authoritative transaction.
    - Reuses canonical duplicate file_hash/invoice guard and matched-subset / real-price validation.
    - Adds verified quantities directly into products.current_stock.
    - Supports new product creation only with verified unit cost and selling price/MRP.
    - Creates inventory_batches with batch numbers, serial numbers, expiry dates.
    - Creates inventory_transactions for every line item.
    - Links and updates matching active reorders to 'received' or 'partially_received'.
    - Records purchase record and audit trail.
    """
    if not body.items:
        raise HTTPException(400, "No wholesaler items provided.")

    b_type = getattr(user, "business_type_val", "grocery") or "grocery"
    imported_count = 0
    total_qty = 0.0
    skipped_items = []
    inv_num = (body.invoice_number or f"WS-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}").strip()[:100]
    sup_name = (body.supplier_name or "Wholesaler").strip()[:150]

    try:
        staged_rows = None
        if body.import_id is not None:
            imp_row = local_db.execute(
                text("""
                    SELECT id, file_hash, processing_status
                    FROM receipt_imports WHERE id = :id FOR UPDATE
                """),
                {"id": body.import_id},
            ).fetchone()
            if imp_row is None:
                raise HTTPException(404, "Uploaded delivery document not found; upload it again.")
            if imp_row[2] != "review_required":
                raise HTTPException(409, "This delivery has already been confirmed.")
            effective_hash = body.file_hash or imp_row[1]
            if effective_hash:
                local_db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                    {"lock_key": f"wholesaler-hash:{effective_hash}"},
                )
                existing_delivery = local_db.execute(
                    text("""
                        SELECT id FROM receipt_imports
                        WHERE file_hash = :fhash AND processing_status = 'imported' AND id != :imp_id
                        LIMIT 1
                    """),
                    {"fhash": effective_hash, "imp_id": body.import_id},
                ).fetchone()
                check_wholesaler_duplicate_guard(existing_import_id=existing_delivery[0] if existing_delivery else None)
            raw_staged = local_db.execute(
                text("""
                    SELECT id, matched_product_id, raw_product_name, unit, master_product_id
                    FROM receipt_import_items
                    WHERE receipt_import_id = :imp_id
                    ORDER BY id
                """),
                {"imp_id": body.import_id},
            ).fetchall()
            staged_rows = [
                SimpleNamespace(
                    id=r[0],
                    matched_product_id=r[1],
                    raw_product_name=r[2],
                    unit=r[3],
                    master_product_id=r[4],
                )
                for r in raw_staged
            ]
        elif body.file_hash:
            # Serialize and reject duplicate delivery/file_hash replay inside the transaction.
            local_db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"wholesaler-hash:{body.file_hash}"},
            )
            existing_delivery = local_db.execute(
                text("SELECT id FROM receipt_imports WHERE file_hash = :fhash AND processing_status = 'imported' LIMIT 1"),
                {"fhash": body.file_hash},
            ).fetchone()
            check_wholesaler_duplicate_guard(existing_import_id=existing_delivery[0] if existing_delivery else None)

        # Find or create supplier
        sup_row = local_db.execute(text("SELECT id FROM suppliers WHERE name = :name"), {"name": sup_name}).fetchone()
        if sup_row:
            supplier_id = sup_row[0]
        else:
            new_sup = local_db.execute(text("""
                INSERT INTO suppliers (name, contact_person, email)
                VALUES (:name, 'Accounts Dept', :email)
                RETURNING id
            """), {"name": sup_name, "email": user.email})
            supplier_id = new_sup.fetchone()[0]

        dup_invoice = local_db.execute(
            text("SELECT id FROM purchases WHERE supplier_id = :sid AND invoice_number = :inv LIMIT 1"),
            {"sid": supplier_id, "inv": inv_num},
        ).fetchone()
        check_wholesaler_duplicate_guard(
            existing_invoice_id=dup_invoice[0] if dup_invoice else None,
            supplier_name=sup_name,
            invoice_number=inv_num,
        )

        # Resolve barcode/name matches before canonical validation so existing products
        # aren't misclassified as brand-new products missing selling prices.
        raw_items_payload: list[dict[str, Any]] = []
        for item in body.items:
            row_dict = item.model_dump()
            if row_dict.get("product_id") is None and row_dict.get("matched_product_id") is None:
                barcode_hint = clean_str_code(row_dict.get("barcode"))
                if barcode_hint:
                    b_row = local_db.execute(
                        text("SELECT id FROM products WHERE barcode = :bc LIMIT 1"),
                        {"bc": barcode_hint},
                    ).fetchone()
                    if b_row:
                        row_dict["product_id"] = b_row[0]
                if row_dict.get("product_id") is None and row_dict.get("product_name"):
                    p_row = local_db.execute(
                        text("SELECT id FROM products WHERE product_name ILIKE :name LIMIT 1"),
                        {"name": row_dict["product_name"].strip()[:180]},
                    ).fetchone()
                    if p_row:
                        row_dict["product_id"] = p_row[0]
            raw_items_payload.append(row_dict)

        def _lookup_local_product(pid: int) -> dict[str, Any] | None:
            row = local_db.execute(
                text("SELECT id, product_name, purchase_price, selling_price FROM products WHERE id = :id"),
                {"id": pid},
            ).fetchone()
            if row is None:
                return None
            return {
                "id": row[0],
                "product_name": row[1],
                "purchase_price": row[2],
                "selling_price": row[3],
            }

        validated_items = validate_wholesaler_confirm_rows(
            raw_items_payload,
            staged_rows=staged_rows,
            import_id=body.import_id,
            lookup_product=_lookup_local_product,
            require_whole_quantity=False,
            business_type=b_type,
            allow_mrp_as_selling=True,
        )

        # Create purchase record
        subtotal = sum(float(i["quantity"]) * float(i["purchase_price"]) for i in validated_items)
        pur_res = local_db.execute(text("""
            INSERT INTO purchases (
                supplier_id, invoice_number, purchase_date,
                subtotal, gst_amount, total_amount, payment_status, source, created_at
            ) VALUES (
                :sid, :inv, CURRENT_DATE, :sub, 0, :sub, 'PAID', 'wholesaler_import', NOW()
            ) RETURNING id
        """), {"sid": supplier_id, "inv": inv_num, "sub": round(subtotal, 2)})
        purchase_id = pur_res.fetchone()[0]

        for idx, item in enumerate(validated_items):
            raw_name = str(item["product_name"]).strip()[:180]
            qty = float(item["quantity"])
            cost = float(item["purchase_price"])
            mrp = float(item["mrp"]) if item.get("mrp") is not None else None
            barcode = clean_str_code(item.get("barcode"))
            serial_no = clean_str_code(item.get("serial_number"))
            lot_no = (item.get("batch_number") or serial_no or f"LOT-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}-{idx+1}")[:80]

            exp_date_val = None
            if item.get("expiry_date"):
                try:
                    exp_date_val = datetime.strptime(str(item["expiry_date"])[:10], "%Y-%m-%d").date()
                except Exception:
                    exp_date_val = None

            prod_id = item["matched_product_id"]

            if prod_id:
                # Update existing product
                p_info = local_db.execute(
                    text("SELECT current_stock FROM products WHERE id = :id FOR UPDATE"),
                    {"id": prod_id}
                ).fetchone()
                if p_info is None:
                    raise HTTPException(422, f"Matched product {prod_id} was not found in local catalog.")
                prev_stock = float(p_info[0] or 0)
                new_stock = prev_stock + qty
                local_db.execute(text("""
                    UPDATE products
                    SET current_stock = :new_stock,
                        purchase_price = CASE WHEN :cost > 0 THEN :cost ELSE purchase_price END,
                        mrp = COALESCE(:mrp, mrp),
                        barcode = COALESCE(:bc, barcode),
                        size = COALESCE(:sz, size),
                        color = COALESCE(:clr, color),
                        updated_at = NOW()
                    WHERE id = :id
                """), {
                    "new_stock": new_stock,
                    "cost": cost,
                    "mrp": mrp,
                    "bc": barcode,
                    "sz": item.get("size"),
                    "clr": item.get("color"),
                    "id": prod_id
                })
            else:
                # Create brand-new product from wholesaler with verified cost and selling price
                sku_cand = f"SKU-{re.sub(r'[^A-Z0-9]', '', raw_name.upper())[:8]}-{uuid.uuid4().hex[:4].upper()}"
                initial_selling = float(item["selling_price"])
                new_p = local_db.execute(text("""
                    INSERT INTO products (
                        sku, barcode, product_name, current_stock, reorder_level,
                        selling_price, purchase_price, mrp, unit, size, color, style,
                        variant_name, supplier_id, status, created_at, updated_at
                    ) VALUES (
                        :sku, :bc, :name, :stock, 10,
                        :selling, :cost, :mrp, :unit, :sz, :clr, :sty,
                        :vname, :sid, 'active', NOW(), NOW()
                    ) RETURNING id
                """), {
                    "sku": sku_cand,
                    "bc": barcode or f"BAR-{sku_cand}",
                    "name": raw_name,
                    "stock": qty,
                    "selling": initial_selling,
                    "cost": cost,
                    "mrp": mrp,
                    "unit": str(item.get("unit") or "unit")[:30],
                    "sz": item.get("size"),
                    "clr": item.get("color"),
                    "sty": item.get("style"),
                    "vname": item.get("variant_name"),
                    "sid": supplier_id
                })
                prod_id = new_p.fetchone()[0]
                prev_stock = 0.0
                new_stock = qty

            # Create Inventory Batch
            batch_res = local_db.execute(text("""
                INSERT INTO inventory_batches (
                    product_id, lot_number, serial_number, quantity, cost_price,
                    manufacturing_date, expiry_date, status, created_at
                ) VALUES (
                    :pid, :lot, :sn, :qty, :cost,
                    CURRENT_DATE, :exp, 'active', NOW()
                ) RETURNING id
            """), {
                "pid": prod_id,
                "lot": lot_no,
                "sn": serial_no,
                "qty": qty,
                "cost": cost,
                "exp": exp_date_val
            })
            batch_id = batch_res.fetchone()[0]

            # Record Inventory Transaction
            local_db.execute(text("""
                INSERT INTO inventory_transactions (
                    product_id, batch_id, transaction_type, quantity,
                    previous_stock, new_stock, reference_id, performed_by, note, timestamp
                ) VALUES (
                    :pid, :bid, 'Purchase', :qty,
                    :prev, :new, :ref, :user, :note, NOW()
                )
            """), {
                "pid": prod_id,
                "bid": batch_id,
                "qty": qty,
                "prev": prev_stock,
                "new": new_stock,
                "ref": inv_num,
                "user": user.email,
                "note": f"Wholesaler Delivery {inv_num} | S/N: {serial_no or '-'} | Barcode: {barcode or '-'}"
            })

            # Record purchase item
            local_db.execute(text("""
                INSERT INTO purchase_items (
                    purchase_id, product_id, product_name, quantity, unit,
                    unit_price, mrp, line_total, batch_number, expiry_date
                ) VALUES (
                    :pur_id, :pid, :name, :qty, :unit,
                    :price, :mrp, :tot, :batch, :exp
                )
            """), {
                "pur_id": purchase_id,
                "pid": prod_id,
                "name": raw_name,
                "qty": qty,
                "unit": item.get("unit") or "unit",
                "price": cost,
                "mrp": mrp,
                "tot": round(qty * cost, 2),
                "batch": lot_no,
                "exp": exp_date_val
            })

            # Check if pending in reorder_list and mark received / partially_received
            rl_match = local_db.execute(text("""
                SELECT id, selected_quantity, COALESCE(received_quantity, 0)
                FROM reorder_list
                WHERE product_id = :pid AND status IN ('pending', 'partially_received', 'ordered')
                ORDER BY id DESC LIMIT 1
                FOR UPDATE
            """), {"pid": prod_id}).fetchone()

            if rl_match:
                cum_recv, st = compute_receive_status(
                    float(rl_match[1] or 0),
                    float(rl_match[2] or 0),
                    qty,
                    product_name=raw_name,
                    reorder_id=rl_match[0],
                    allow_over_receive=True,
                )
                local_db.execute(text("""
                    UPDATE reorder_list
                    SET received_quantity = :cum, status = :st, updated_at = NOW()
                    WHERE id = :rid
                """), {"cum": cum_recv, "st": st, "rid": rl_match[0]})

            imported_count += 1
            total_qty += qty

        # Update existing staged import or store import record with file_hash
        if body.import_id is not None:
            local_db.execute(text("""
                UPDATE receipt_imports
                SET supplier_id = :sid,
                    supplier_name_extracted = :sname,
                    invoice_number = :inv,
                    processing_status = 'imported',
                    subtotal = :sub,
                    total_amount = :sub,
                    confirmed_at = NOW(),
                    confirmed_by = :user
                WHERE id = :imp_id
            """), {
                "sid": supplier_id,
                "sname": sup_name,
                "inv": inv_num,
                "sub": round(subtotal, 2),
                "user": user.email,
                "imp_id": body.import_id,
            })
        elif body.file_hash:
            local_db.execute(text("""
                INSERT INTO receipt_imports (
                    file_name, file_hash, uploaded_by, supplier_id, supplier_name_extracted,
                    invoice_number, invoice_date, processing_status,
                    subtotal, total_amount, confirmed_at, confirmed_by, created_at
                ) VALUES (
                    :fname, :fhash, :user, :sid, :sname,
                    :inv, CURRENT_DATE, 'imported',
                    :sub, :sub, NOW(), :user, NOW()
                )
            """), {
                "fname": f"Delivery_{inv_num}.csv",
                "fhash": body.file_hash,
                "user": user.email,
                "sid": supplier_id,
                "sname": sup_name,
                "inv": inv_num,
                "sub": round(subtotal, 2)
            })

        # Store Audit Log
        local_db.execute(text("""
            INSERT INTO audit_logs (
                user_id, action, resource, resource_id, metadata, timestamp
            ) VALUES (
                :user, 'CONFIRMED_SUPPLIER_IMPORT', 'purchases', :res_id, :meta, NOW()
            )
        """), {
            "user": user.id,
            "res_id": str(purchase_id),
            "meta": json.dumps({
                "invoice_number": inv_num,
                "supplier": sup_name,
                "items_count": imported_count,
                "total_units": total_qty,
                "subtotal": round(subtotal, 2)
            })
        })

        if imported_count == 0 and skipped_items:
            local_db.rollback()
            raise HTTPException(404, "None of the selected products were found in the local catalog.")

        local_db.commit()

        return {
            "status": "success",
            "message": (
                f"Successfully added {imported_count} item(s) ({int(total_qty) if total_qty.is_integer() else total_qty} total units) from supplier into local stock."
                + (f" Skipped {len(skipped_items)} missing product(s)." if skipped_items else "")
            ),
            "imported_count": imported_count,
            "total_units": total_qty,
            "invoice_number": inv_num,
            "purchase_id": purchase_id,
            "skipped_items": skipped_items,
        }

    except HTTPException:
        local_db.rollback()
        raise
    except Exception:
        local_db.rollback()
        logger.exception("Wholesaler stock confirmation failed")
        raise HTTPException(500, "Wholesaler stock confirmation failed and was rolled back.")


@router.get("/history")
def get_reorder_and_receiving_history(
    q: Optional[str] = Query(None, description="Search by product name, SKU, or barcode"),
    status: Optional[str] = Query(None, description="Filter reorder status"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    include_reorders: bool = True,
    include_receipts: bool = True,
    user: User = Depends(require_permission(REORDER_PERMISSION_VIEW)),
    local_db: Session = Depends(get_local_db)
):
    """
    Historical view for Reorders and Physical Stock Receipts (Sections 29 & 50):
    Allows store managers to audit:
    - Reorder History (Date, Product, Requested Qty, Received Qty, Supplier, Status, Reasons)
    - Receiving History / Stock Transactions (Transaction ID, Product, Prev/New Stock, Units, Lots, Serials, Performer)
    """
    term_filter = ""
    params: Dict[str, Any] = {"limit": limit, "offset": offset}
    if q and q.strip():
        term_filter = "AND (p.product_name ILIKE :term ESCAPE '\\' OR p.sku ILIKE :term ESCAPE '\\' OR p.barcode ILIKE :term ESCAPE '\\')"
        params["term"] = f"%{escape_like(q.strip())}%"

    status_filter = ""
    if status and status.strip():
        status_filter = "AND rl.status = :status_val"
        params["status_val"] = validate_reorder_status(status, error_code=400)

    reorder_sql = f"""
        SELECT rl.id, rl.product_id, p.product_name, p.sku, p.barcode,
               rl.selected_quantity as requested_quantity,
               COALESCE(rl.received_quantity, 0) as received_quantity,
               p.unit, COALESCE(s.name, 'Default Supplier') as supplier_name,
               rl.status, rl.reason, rl.created_at, rl.updated_at,
               p.size, p.color, p.style, p.variant_name, rl.notes
        FROM reorder_list rl
        JOIN products p ON rl.product_id = p.id
        LEFT JOIN suppliers s ON rl.supplier_id = s.id
        WHERE 1=1 {term_filter} {status_filter}
        ORDER BY rl.updated_at DESC
        LIMIT :limit OFFSET :offset
    """
    reorder_rows = local_db.execute(text(reorder_sql), params).fetchall() if include_reorders else []

    reorders_list = [{
        "id": r[0],
        "product_id": r[1],
        "product_name": r[2],
        "sku": r[3],
        "barcode": r[4],
        "requested_quantity": float(r[5] or 0),
        "received_quantity": float(r[6] or 0),
        "remaining_quantity": max(float(r[5] or 0) - float(r[6] or 0), 0.0),
        "unit": r[7] or "unit",
        "supplier_name": r[8],
        "status": r[9],
        "reason": r[10],
        "reorder_date": r[11].isoformat() if r[11] else None,
        "updated_at": r[12].isoformat() if r[12] else None,
        "size": r[13],
        "color": r[14],
        "style": r[15],
        "variant_name": r[16],
        "notes": r[17],
    } for r in reorder_rows]

    # Receiving transactions history
    recv_sql = f"""
        SELECT it.id, it.product_id, p.product_name, p.sku, p.barcode,
               it.previous_stock, it.quantity as received_quantity, it.new_stock,
               p.unit, ib.lot_number, ib.serial_number, ib.expiry_date,
               it.performed_by, it.reference_id, it.note, it.timestamp,
               it.transaction_type, p.size, p.color
        FROM inventory_transactions it
        JOIN products p ON it.product_id = p.id
        LEFT JOIN inventory_batches ib ON it.batch_id = ib.id
        WHERE it.transaction_type IN ('REORDER_RECEIVED', 'Purchase')
          {term_filter}
        ORDER BY it.timestamp DESC
        LIMIT :limit OFFSET :offset
    """
    recv_rows = local_db.execute(text(recv_sql), params).fetchall() if include_receipts else []

    receipts_list = [{
        "id": r[0],
        "product_id": r[1],
        "product_name": r[2],
        "sku": r[3],
        "barcode": r[4],
        "previous_stock": float(r[5] or 0),
        "received_quantity": float(r[6] or 0),
        "new_stock": float(r[7] or 0),
        "unit": r[8] or "unit",
        "lot_number": r[9],
        "serial_number": r[10],
        "expiry_date": r[11].isoformat() if r[11] else None,
        "performed_by": r[12],
        "transaction_id": r[13] or f"TX-{r[0]}",
        "note": r[14],
        "received_at": r[15].isoformat() if r[15] else None,
        "source": r[16],
        "size": r[17],
        "color": r[18]
    } for r in recv_rows]

    return {
        "reorders": reorders_list,
        "receipts": receipts_list,
        "receiving_history": receipts_list,
        "count_reorders": len(reorders_list),
        "count_receipts": len(receipts_list)
    }



@router.post("/create-po")
@limiter.limit("15/minute")
def create_purchase_order_from_reorder(
    request: Request,
    body: CreatePOFromReorderInput,
    user: User = Depends(require_permission(ORDER_PERMISSION_CREATE)),
    local_db: Session = Depends(get_local_db)
):
    """Generate draft Purchase Order(s) from selected reorder items, grouped by supplier."""
    if not body.reorder_item_ids:
        raise HTTPException(400, "Please select at least one reorder item.")

    items = local_db.execute(text("""
        SELECT rl.id, rl.product_id, p.product_name,
               GREATEST(rl.selected_quantity - COALESCE(rl.received_quantity, 0), 0) as remaining_qty,
               p.purchase_price, rl.supplier_id
        FROM reorder_list rl
        JOIN products p ON rl.product_id = p.id
        WHERE rl.id = ANY(:ids) AND rl.status = ANY(:open_statuses)
        FOR UPDATE OF rl
    """), {
        "ids": body.reorder_item_ids,
        "open_statuses": list(OPEN_BASKET_STATUSES),
    }).fetchall()

    if not items:
        raise HTTPException(404, "No matching pending reorder items found.")

    item_dicts = [
        {
            "id": i[0],
            "product_id": i[1],
            "product_name": i[2],
            "remaining_qty": float(i[3] or 0),
            "purchase_price": float(i[4] or 0),
            "supplier_id": i[5],
        }
        for i in items
    ]
    grouped = group_items_by_supplier(
        item_dicts,
        fallback_supplier_id=body.supplier_id,
        allow_unassigned_fallback=True,
    )
    created_po_ids: list[int] = []
    po_numbers: list[str] = []
    total_amount = 0.0
    total_items_count = 0
    expected_delivery = (
        body.expected_delivery
        if body.expected_delivery
        else (business_today() + timedelta(days=DEFAULT_PO_DELIVERY_DAYS)).isoformat()
    )

    for group_supplier_id, group_rows in grouped.items():
        selected_items = [row for row in group_rows if row["remaining_qty"] > 0]
        if not selected_items:
            continue
        supplier_id_int = int(group_supplier_id)
        po_number = f"PO-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
        group_total = sum(i["remaining_qty"] * i["purchase_price"] for i in selected_items)

        po_res = local_db.execute(text("""
            INSERT INTO purchase_orders (
                po_number, supplier_id, status, total_amount, expected_delivery, created_by
            ) VALUES (
                :po_num, :sid, :status, :tot, :exp, :user
            ) RETURNING id
        """), {
            "po_num": po_number,
            "sid": supplier_id_int,
            "status": REORDER_STATUS_DRAFT,
            "tot": round(group_total, 2),
            "exp": expected_delivery,
            "user": user.email,
        })
        po_id = po_res.fetchone()[0]

        for item in selected_items:
            qty = item["remaining_qty"]
            cost = item["purchase_price"]
            local_db.execute(text("""
                INSERT INTO purchase_order_items (
                    purchase_order_id, product_id, product_name, quantity, unit_price, line_total
                ) VALUES (
                    :po_id, :pid, :name, :qty, :cost, :tot
                )
            """), {
                "po_id": po_id,
                "pid": item["product_id"],
                "name": item["product_name"],
                "qty": qty,
                "cost": cost,
                "tot": round(qty * cost, 2)
            })

        ordered_ids = [item["id"] for item in selected_items]
        local_db.execute(text("""
            UPDATE reorder_list
            SET status = 'ordered', supplier_id = COALESCE(supplier_id, :sid), updated_at = NOW()
            WHERE id = ANY(:ids)
        """), {"ids": ordered_ids, "sid": supplier_id_int})

        created_po_ids.append(po_id)
        po_numbers.append(po_number)
        total_amount += group_total
        total_items_count += len(selected_items)

    if not po_numbers:
        raise HTTPException(422, "Selected reorder items have no remaining quantities.")

    local_db.commit()

    return {
        "message": (
            f"Purchase Order {po_numbers[0]} created successfully."
            if len(po_numbers) == 1
            else f"Created {len(po_numbers)} draft purchase orders, grouped by supplier."
        ),
        "purchase_order_id": created_po_ids[0],
        "po_number": ", ".join(po_numbers),
        "po_numbers": po_numbers,
        "total_amount": round(total_amount, 2),
        "items_count": total_items_count
    }


@router.post("/reorder-previous/{purchase_id}")
@limiter.limit("15/minute")
def reorder_from_previous_purchase(
    request: Request,
    purchase_id: int,
    user: User = Depends(require_permission(ORDER_PERMISSION_CREATE)),
    local_db: Session = Depends(get_local_db)
):
    """Auto-populates a new draft purchase order from a previous purchase history record."""
    pur = local_db.execute(text("""
        SELECT id, supplier_id, invoice_number, total_amount
        FROM purchases WHERE id = :id
    """), {"id": purchase_id}).fetchone()

    if not pur:
        raise HTTPException(404, "Previous purchase record not found.")

    items = local_db.execute(text("""
        SELECT product_id, product_name, quantity, unit_price
        FROM purchase_items WHERE purchase_id = :id
    """), {"id": purchase_id}).fetchall()

    if not items:
        raise HTTPException(400, "Purchase record has no items to reorder.")

    valid_lines = [i for i in items if float(i[2] or 0) > 0]
    if not valid_lines:
        raise HTTPException(400, "Purchase record has no valid item quantities to reorder.")

    po_number = f"PO-RE-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
    total_amount = sum(float(i[2] or 0) * float(i[3] or 0) for i in valid_lines)

    po_res = local_db.execute(text("""
        INSERT INTO purchase_orders (
            po_number, supplier_id, status, total_amount, expected_delivery, created_by
        ) VALUES (
            :po_num, :sid, :status, :tot, :exp, :user
        ) RETURNING id
    """), {
        "po_num": po_number,
        "sid": pur[1],
        "status": REORDER_STATUS_DRAFT,
        "tot": round(total_amount, 2),
        "exp": (business_today() + timedelta(days=PREVIOUS_PO_DELIVERY_DAYS)).isoformat(),
        "user": user.email
    })
    po_id = po_res.fetchone()[0]

    for item in valid_lines:
        pid, pname, qty, price = item
        local_db.execute(text("""
            INSERT INTO purchase_order_items (
                purchase_order_id, product_id, product_name, quantity, unit_price, line_total
            ) VALUES (
                :po_id, :pid, :name, :qty, :cost, :tot
            )
        """), {
            "po_id": po_id,
            "pid": pid,
            "name": pname,
            "qty": qty,
            "cost": price,
            "tot": round(float(qty) * float(price), 2)
        })

    local_db.commit()

    return {
        "message": f"Generated reorder PO {po_number} from previous purchase.",
        "purchase_order_id": po_id,
        "po_number": po_number,
        "total_amount": round(total_amount, 2),
        "items_count": len(valid_lines)
    }


