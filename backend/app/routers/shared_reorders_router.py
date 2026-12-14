"""Shared-schema reorder workflow, scoped to the authenticated business."""
import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from ..db import get_db
from ..dependencies import get_master_db, require_permission
from ..models import (
    Category, InventoryBatch, InventoryTransaction, Product, Purchase, PurchaseItem,
    PurchaseOrder, PurchaseOrderItem, ReceiptImport, ReorderBasketItem, Supplier, User,
)
from ..rate_limit import limiter
from ..services.receipt_service import (
    compute_file_hash, extract_text_from_image, extract_text_from_pdf_with_ocr,
    parse_receipt_text_or_vision, validate_receipt_file,
)
from ..services.shared_receipts import match_shared_products, save_shared_receipt, confirm_shared_receipt
from ..services.store_config import get_store_capability

router = APIRouter(prefix="/api/reorders", tags=["Reorder List"])


def _tenant(db: Session, user: User) -> str:
    if user.role == "admin" or user.business_id is None:
        raise HTTPException(403, "Select a business workspace before using reorders.")
    db.info["business_id"] = user.business_id
    db.info["auth_email"] = user.email
    return str(user.business_id)


def _whole_quantity(value: float, label: str) -> int:
    amount = Decimal(str(value))
    if not amount.is_finite() or amount <= 0 or amount != amount.to_integral_value():
        raise HTTPException(422, f"{label} must be a positive whole number because inventory is stored in units.")
    return int(amount)


def _product_row(product: Product, supplier: Supplier | None = None, **extra) -> dict[str, Any]:
    supplier = supplier or product.supplier
    stock, point = int(product.current_stock or 0), int(product.reorder_point or 0)
    suggested = max(point * 2 - stock, 1)
    return {
        "product_id": product.id, "sku": product.sku, "barcode": product.barcode,
        "product_name": product.name, "brand": product.brand,
        "category": product.category.name if product.category else None,
        "current_stock": stock, "reorder_level": point, "target_stock": product.maximum_stock,
        "purchase_price": float(product.purchase_price or 0), "selling_price": float(product.price or 0),
        "supplier_id": str(supplier.id) if supplier else None,
        "supplier_name": supplier.name if supplier else "Unassigned",
        "unit": product.unit or "unit", "pack_size": product.pack_size,
        "size": product.size, "color": product.color, "style": product.style,
        "variant_name": product.variant_name, "suggested_quantity": suggested, **extra,
    }


def _basket_row(row: ReorderBasketItem) -> dict[str, Any]:
    stock = int(row.product.current_stock or 0) if row.product else 0
    return {
        "id": row.id, "product_id": row.product_id or 0, "product_name": row.product_name,
        "sku": row.sku or "", "barcode": row.barcode, "supplier_id": str(row.supplier_id) if row.supplier_id else None,
        "supplier_name": row.supplier.name if row.supplier else "Unassigned", "current_stock": stock,
        "reorder_level": int(row.product.reorder_point or 0) if row.product else 0,
        "target_stock": int(row.product.maximum_stock or 0) if row.product else 0,
        "suggested_quantity": row.suggested_quantity, "selected_quantity": row.selected_quantity,
        "received_quantity": row.received_quantity,
        "remaining_quantity": max(row.selected_quantity - row.received_quantity, 0),
        "status": row.status, "purchase_price": float(row.purchase_price or 0),
        "estimated_cost": float(row.purchase_price or 0) * max(row.selected_quantity - row.received_quantity, 0),
        "source": row.source, "reason": row.reason, "notes": row.notes,
        "unit": row.unit, "size": row.product.size if row.product else None,
        "color": row.product.color if row.product else None, "style": row.product.style if row.product else None,
        "variant_name": row.product.variant_name if row.product else None,
    }


def _active_baskets(db: Session):
    return db.scalars(
        select(ReorderBasketItem).options(joinedload(ReorderBasketItem.product), joinedload(ReorderBasketItem.supplier))
        .where(ReorderBasketItem.status.in_(["pending", "partially_received", "ordered"]))
        .order_by(ReorderBasketItem.created_at.desc())
    ).unique().all()


def _overview(db: Session, user: User) -> dict[str, Any]:
    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    capability = get_store_capability(business_type)
    # The shared stock ledger stores integer units; do not advertise fractional
    # receiving until the product and movement schema supports decimal stock.
    capability["allow_decimals"] = False
    capability["quantity_step"] = 1
    products = db.scalars(select(Product).options(joinedload(Product.category), joinedload(Product.supplier)).where(Product.status == "active")).unique().all()
    low = [_product_row(p) for p in products if p.reorder_point and p.current_stock * 5 < p.reorder_point]
    today = date.today()
    batches = db.scalars(select(InventoryBatch).options(joinedload(InventoryBatch.product)).where(InventoryBatch.quantity > 0, InventoryBatch.expiry_date.is_not(None))).unique().all()
    expired_by_product: dict[int, list[InventoryBatch]] = {}
    expiring_by_product: dict[int, list[InventoryBatch]] = {}
    warn_days = capability.get("expiry_warning_days", 7)
    for batch in batches:
        if batch.expiry_date <= today:
            expired_by_product.setdefault(batch.product_id, []).append(batch)
        elif batch.expiry_date <= today + timedelta(days=warn_days):
            expiring_by_product.setdefault(batch.product_id, []).append(batch)
    expired = []
    for product_id, rows in expired_by_product.items():
        product = next((p for p in products if p.id == product_id), None)
        if product:
            expired.append(_product_row(product, expired_quantity=sum(r.quantity for r in rows), earliest_expiry=min(r.expiry_date for r in rows).isoformat(), expired_batches_count=len(rows)))
    expiring = []
    for product_id, rows in expiring_by_product.items():
        product = next((p for p in products if p.id == product_id), None)
        if product:
            expiring.append(_product_row(product, expiring_quantity=sum(r.quantity for r in rows), earliest_expiry=min(r.expiry_date for r in rows).isoformat()))
    basket_rows = _active_baskets(db)
    pending = [_basket_row(r) for r in basket_rows if r.status in {"pending", "partially_received"}]
    purchase_rows = db.scalars(select(PurchaseItem).options(joinedload(PurchaseItem.purchase)).order_by(PurchaseItem.id.desc()).limit(300)).unique().all()
    counts: dict[int, int] = {}
    last: dict[int, PurchaseItem] = {}
    for item in purchase_rows:
        counts[item.product_id] = counts.get(item.product_id, 0) + 1
        last.setdefault(item.product_id, item)
    previously, frequently, recently = [], [], []
    for product in products:
        item = last.get(product.id)
        if not item:
            continue
        row = _product_row(product, order_count=counts[product.id], last_order_quantity=float(item.quantity), last_order_date=item.purchase.purchase_date.isoformat() if item.purchase else None, average_order_quantity=float(item.quantity), average_quantity=float(item.quantity))
        previously.append(row)
        if counts[product.id] >= 3:
            frequently.append(row)
        if item.purchase and item.purchase.purchase_date >= today - timedelta(days=90):
            recently.append(row)
    suggested = [row for row in low if row["product_id"] not in {r.product_id for r in basket_rows}]
    orders = db.scalars(select(PurchaseOrder).options(joinedload(PurchaseOrder.items), joinedload(PurchaseOrder.supplier)).where(PurchaseOrder.status != "draft").order_by(PurchaseOrder.created_at.desc()).limit(100)).unique().all()
    completed = [{"id": i, "po_number": f"PO-{str(po.id)[:8].upper()}", "supplier_id": str(po.supplier_id), "supplier_name": po.supplier.name if po.supplier else "Supplier", "status": po.status, "total_amount": sum(float(line.unit_price or 0) * line.quantity for line in po.items), "created_at": po.created_at.isoformat() if po.created_at else "", "expected_delivery": po.expected_delivery.isoformat() if po.expected_delivery else None, "item_count": len(po.items)} for i, po in enumerate(orders, 1)]
    txns = db.execute(select(InventoryTransaction, Product).join(Product, Product.id == InventoryTransaction.product_id).where(InventoryTransaction.transaction_type == "purchase").order_by(InventoryTransaction.created_at.desc()).limit(100)).all()
    history = [{"id": i, "product_id": t.product_id, "product_name": product.name, "sku": product.sku, "barcode": product.barcode, "previous_stock": t.stock_before or 0, "received_quantity": t.quantity_delta, "new_stock": t.stock_after or 0, "unit": product.unit or "unit", "lot_number": t.reference_id, "performed_by": "System", "transaction_id": str(t.id), "note": t.note, "received_at": t.created_at.isoformat() if t.created_at else None, "source": t.source} for i, (t, product) in enumerate(txns, 1)]
    return {
        "business_type": business_type, "store_capability": capability,
        "summary": {"total_reorders": len(pending), "low_stock_count": len(low), "expired_count": len(expired), "expiring_soon_count": len(expiring), "manual_reorders_count": sum(r["source"] == "manual" for r in pending), "partially_received_count": sum(r["status"] == "partially_received" for r in pending)},
        "low_stock": low, "expired_stock": expired, "expiring_soon_stock": expiring,
        "previously_ordered": previously, "frequently_ordered": frequently, "recently_ordered": recently,
        "suggested_reorders": suggested, "pending_reorders": pending, "completed_reorders": completed,
        "receiving_history": history,
    }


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
    suggested_quantity: float = Field(10, gt=0)
    selected_quantity: float = Field(10, gt=0)
    source: str = "manual"
    reason: str = "Manual replenishment"
    notes: str | None = None
    mode: str = "prompt"


class BasketUpdate(BaseModel):
    selected_quantity: int = Field(gt=0)


class ReceiveLine(BaseModel):
    reorder_id: int | None = None
    product_id: int
    received_quantity: int = Field(gt=0)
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
    supplier_name: str = Field(min_length=2, max_length=150)
    invoice_number: str = Field(min_length=1, max_length=100)
    file_hash: str = Field(min_length=32, max_length=64)
    items: list[dict[str, Any]] = Field(min_length=1)


@router.get("/overview")
def overview(user: User = Depends(require_permission("reorder.view")), db: Session = Depends(get_db)):
    _tenant(db, user)
    return _overview(db, user)


@router.get("/catalog-search")
def catalog_search(q: str = Query("", min_length=1, max_length=120), user: User = Depends(require_permission("reorder.view")), db: Session = Depends(get_db)):
    _tenant(db, user)
    term = f"%{q.strip()}%"
    rows = db.scalars(select(Product).options(joinedload(Product.category), joinedload(Product.supplier)).where(Product.status == "active", or_(Product.name.ilike(term), Product.sku.ilike(term), Product.barcode.ilike(term), Product.size.ilike(term), Product.color.ilike(term), Product.variant_name.ilike(term))).order_by(Product.name).limit(30)).unique().all()
    return [_product_row(p) for p in rows]


@router.post("/auto-populate")
@limiter.limit("10/minute")
def auto_populate(request: Request, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db)):
    business_id = _tenant(db, user)
    existing = {r.product_id for r in db.scalars(select(ReorderBasketItem).where(ReorderBasketItem.status.in_(["pending", "partially_received", "ordered"]))).all()}
    low = db.scalars(select(Product).where(Product.status == "active", Product.reorder_point > 0, Product.current_stock * 5 < Product.reorder_point)).all()
    capability = get_store_capability(getattr(user, "business_type_val", "grocery"))
    warning_date = date.today() + timedelta(days=capability.get("expiry_warning_days", 7))
    expiring_batches = db.scalars(select(InventoryBatch).where(InventoryBatch.quantity > 0, InventoryBatch.expiry_date.is_not(None), InventoryBatch.expiry_date <= warning_date)).all()
    expiry_by_product: dict[int, int] = {}
    expired_ids: set[int] = set()
    for batch in expiring_batches:
        expiry_by_product[batch.product_id] = expiry_by_product.get(batch.product_id, 0) + batch.quantity
        if batch.expiry_date and batch.expiry_date <= date.today():
            expired_ids.add(batch.product_id)
    candidates = {p.id: p for p in low}
    if capability["features"].get("expiry"):
        for product in db.scalars(select(Product).where(Product.id.in_(expiry_by_product), Product.status == "active")).all():
            candidates.setdefault(product.id, product)
    count = 0
    for product in candidates.values():
        if product.id in existing:
            continue
        reason = "Expired stock replacement" if product.id in expired_ids else "Expiring stock replacement" if product.id in expiry_by_product else "Below reorder threshold"
        quantity = max(product.reorder_point * 2 - product.current_stock, expiry_by_product.get(product.id, 0), 1)
        db.add(ReorderBasketItem(business_id=business_id, product_id=product.id, supplier_id=product.supplier_id, product_name=product.name, sku=product.sku, barcode=product.barcode, unit=product.unit, suggested_quantity=quantity, selected_quantity=quantity, purchase_price=product.purchase_price or 0, source="auto", reason=reason, status="pending"))
        count += 1
    db.commit()
    return {"message": f"Reorder list synced. {count} product(s) added.", "synced_count": count, "business_type": getattr(user, "business_type_val", "grocery")}


@router.post("/item")
@limiter.limit("30/minute")
def add_item(request: Request, body: BasketInput, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db)):
    business_id = _tenant(db, user)
    product = db.get(Product, body.product_id) if body.product_id else None
    if body.product_id and not product:
        raise HTTPException(404, "Product not found in this business.")
    supplier = db.get(Supplier, body.supplier_id) if body.supplier_id else (product.supplier if product else None)
    if body.supplier_id and not supplier:
        raise HTTPException(404, "Supplier not found in this business.")
    if product is None:
        name = (body.product_name or "").strip()
        if not name:
            raise HTTPException(422, "Choose a product or enter a product name.")
        supplier_name = (body.supplier_name or "Unassigned").strip()
        supplier = db.scalar(select(Supplier).where(func.lower(Supplier.name) == supplier_name.lower()).limit(1))
        if supplier is None:
            supplier = Supplier(business_id=business_id, name=supplier_name)
            db.add(supplier); db.flush()
        category_name = (body.product_category or "Imported")[:100]
        category = db.scalar(select(Category).where(Category.name == category_name).limit(1))
        if category is None:
            category = Category(business_id=business_id, name=category_name)
            db.add(category); db.flush()
        sku = f"MAN-{uuid.uuid4().hex[:12].upper()}"
        product = Product(business_id=business_id, sku=sku, name=name, category_id=category.id, unit=(body.product_unit or "unit")[:30], price=0, purchase_price=body.purchase_price or 0, current_stock=0, supplier_id=supplier.id, size=body.product_size, color=body.product_color, style=body.product_style, status="active")
        db.add(product); db.flush()
    active = db.scalar(select(ReorderBasketItem).where(ReorderBasketItem.product_id == product.id, ReorderBasketItem.status.in_(["pending", "partially_received"])).limit(1))
    quantity = _whole_quantity(body.selected_quantity, "Selected quantity")
    suggested_quantity = _whole_quantity(body.suggested_quantity, "Suggested quantity")
    if active:
        if body.mode == "prompt":
            return {"duplicate": True, "existing_reorder_id": active.id, "current_requested_quantity": active.selected_quantity, "already_received_quantity": active.received_quantity, "status": active.status, "message": "This product is already on the pending reorder list."}
        active.selected_quantity = quantity if body.mode == "replace" else active.selected_quantity + quantity
        active.suggested_quantity = max(active.suggested_quantity, quantity)
        active.reason = body.reason[:300]
        db.commit()
        return {"reorder_id": active.id, "message": "Existing reorder item updated."}
    row = ReorderBasketItem(business_id=business_id, product_id=product.id, supplier_id=supplier.id if supplier else None, product_name=product.name, sku=product.sku, barcode=product.barcode, unit=product.unit, suggested_quantity=suggested_quantity, selected_quantity=quantity, purchase_price=body.purchase_price if body.purchase_price is not None else product.purchase_price or 0, source=body.source[:40], reason=body.reason[:300], notes=body.notes, status="pending")
    db.add(row); db.commit(); db.refresh(row)
    return {"reorder_id": row.id, "message": f"Added {product.name} to the reorder basket."}


@router.put("/item/{reorder_id}")
def update_item(reorder_id: int, body: BasketUpdate, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db)):
    _tenant(db, user)
    row = db.get(ReorderBasketItem, reorder_id)
    if row is None or row.status not in {"pending", "partially_received"}:
        raise HTTPException(404, "Pending reorder item not found.")
    row.selected_quantity = max(body.selected_quantity, row.received_quantity)
    db.commit()
    return {"message": "Reorder quantity updated."}


@router.delete("/item/{reorder_id}")
def delete_item(reorder_id: int, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db)):
    _tenant(db, user)
    row = db.get(ReorderBasketItem, reorder_id)
    if row is None or row.status not in {"pending", "partially_received"}:
        raise HTTPException(404, "Pending reorder item not found.")
    row.status = "cancelled"; db.commit()
    return {"message": "Reorder item removed."}


@router.post("/receive")
@limiter.limit("20/minute")
def receive_stock(request: Request, body: ReceivePayload, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db)):
    business_id = _tenant(db, user); total = 0
    try:
        for line in body.items:
            product = db.scalar(select(Product).where(Product.id == line.product_id).with_for_update())
            if not product:
                raise HTTPException(404, f"Product {line.product_id} not found.")
            before = int(product.current_stock or 0); qty = line.received_quantity
            product.current_stock = before + qty
            if line.barcode:
                product.barcode = line.barcode[:100]
            if line.size:
                product.size = line.size[:50]
            if line.color:
                product.color = line.color[:50]
            batch = (line.batch_number or f"RCV-{uuid.uuid4().hex[:10].upper()}")[:80]
            db.add(InventoryBatch(business_id=business_id, product_id=product.id, lot_number=batch, quantity=qty, received_date=date.today(), expiry_date=line.expiry_date))
            receive_note = line.note or body.general_note or "Stock received"
            if line.serial_number:
                receive_note += f" Serial: {line.serial_number}"
            db.add(InventoryTransaction(business_id=business_id, product_id=product.id, quantity_delta=qty, stock_before=before, stock_after=before + qty, transaction_type="purchase", source="reorder", reference_id=batch, note=receive_note[:500], user_id=user.id))
            product.purchase_price = line.purchase_price or product.purchase_price
            if line.reorder_id:
                reorder = db.scalar(select(ReorderBasketItem).where(ReorderBasketItem.id == line.reorder_id).with_for_update())
                if reorder is None or reorder.product_id != product.id or reorder.status not in {"pending", "partially_received", "ordered"}:
                    raise HTTPException(422, "Reorder item does not match this product.")
                reorder.received_quantity += qty
                reorder.status = "received" if reorder.received_quantity >= reorder.selected_quantity else "partially_received"
            total += qty
        db.commit()
    except Exception:
        db.rollback(); raise
    return {"message": f"Received {len(body.items)} item line(s), {total} unit(s) total.", "received_count": len(body.items), "total_units": total}


@router.post("/create-po")
def create_purchase_order(body: CreateOrderPayload, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db)):
    business_id = _tenant(db, user)
    rows = db.scalars(select(ReorderBasketItem).options(joinedload(ReorderBasketItem.product)).where(ReorderBasketItem.id.in_(body.reorder_item_ids), ReorderBasketItem.status.in_(["pending", "partially_received"])).with_for_update()).unique().all()
    if not rows: raise HTTPException(422, "No pending reorder items were selected.")
    grouped: dict[str, list[ReorderBasketItem]] = {}
    for row in rows:
        supplier_id = str(row.supplier_id or body.supplier_id)
        grouped.setdefault(supplier_id, []).append(row)
    po_numbers = []
    total_amount = Decimal("0")
    for supplier_id, grouped_rows in grouped.items():
        supplier = db.get(Supplier, supplier_id)
        if not supplier:
            raise HTTPException(404, "A supplier for a selected reorder item is no longer available.")
        po = PurchaseOrder(business_id=business_id, supplier_id=supplier.id, status="ordered", expected_delivery=body.expected_delivery, created_by=user.id)
        for row in grouped_rows:
            if not row.product_id:
                raise HTTPException(422, "Every purchase order line must reference a catalog product.")
            qty = max(row.selected_quantity - row.received_quantity, 0)
            if qty <= 0:
                continue
            unit_cost = Decimal(str(row.purchase_price or 0))
            po.items.append(PurchaseOrderItem(business_id=business_id, product_id=row.product_id, quantity=qty, received_quantity=0, unit_price=unit_cost))
            row.status = "ordered"
            row.supplier_id = supplier.id
            total_amount += unit_cost * qty
        if po.items:
            db.add(po)
            db.flush()
            po_numbers.append(f"PO-{str(po.id)[:8].upper()}")
    if not po_numbers:
        raise HTTPException(422, "Selected reorder items have no remaining quantities.")
    db.commit()
    return {"message": f"Created {len(po_numbers)} purchase order(s), grouped by supplier.", "po_number": ", ".join(po_numbers), "po_numbers": po_numbers, "total_amount": float(total_amount)}


@router.get("/export-csv")
def export_csv(ids: str | None = None, user: User = Depends(require_permission("reorder.view")), db: Session = Depends(get_db)):
    _tenant(db, user)
    selected = {int(value) for value in ids.split(",") if value.strip().isdigit()} if ids else None
    rows = [r for r in _active_baskets(db) if r.status in {"pending", "partially_received"} and (selected is None or r.id in selected)]
    output = io.StringIO(); writer = csv.writer(output)
    writer.writerow(["Product", "SKU", "Barcode", "Supplier", "Unit", "Current Stock", "Requested", "Received", "Remaining", "Purchase Price", "Reason"])
    for row in rows:
        writer.writerow([row.product_name,row.sku,row.barcode or "",row.supplier.name if row.supplier else "Unassigned",row.unit,row.product.current_stock if row.product else 0,row.selected_quantity,row.received_quantity,max(row.selected_quantity-row.received_quantity,0),row.purchase_price,row.reason])
    return StreamingResponse(iter(["\ufeff" + output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=reorder-stock.csv"})


@router.get("/history")
def history(q: str | None = None, status: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), user: User = Depends(require_permission("reorder.view")), db: Session = Depends(get_db)):
    _tenant(db, user); conditions = []
    if status: conditions.append(ReorderBasketItem.status == status)
    if q:
        pattern = f"%{q.strip()}%"; conditions.append(or_(ReorderBasketItem.product_name.ilike(pattern), ReorderBasketItem.sku.ilike(pattern), ReorderBasketItem.barcode.ilike(pattern)))
    rows = db.scalars(select(ReorderBasketItem).options(joinedload(ReorderBasketItem.product), joinedload(ReorderBasketItem.supplier)).where(*conditions).order_by(ReorderBasketItem.updated_at.desc()).limit(limit).offset(offset)).unique().all()
    reorders = [{**_basket_row(row), "requested_quantity": row.selected_quantity, "remaining_quantity": max(row.selected_quantity-row.received_quantity,0), "created_at": row.created_at.isoformat() if row.created_at else None, "updated_at": row.updated_at.isoformat() if row.updated_at else None} for row in rows]
    overview_data = _overview(db, user)
    return {"reorders": reorders, "receiving_history": overview_data["receiving_history"][offset:offset+limit], "limit": limit, "offset": offset}


@router.post("/upload-wholesaler")
@limiter.limit("10/minute")
async def upload_wholesaler(request: Request, file: UploadFile = File(...), user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db), master_db: Session = Depends(get_master_db)):
    _tenant(db, user); raw = await file.read(); ext = validate_receipt_file(file, raw)
    text = ""
    if ext in {".jpg", ".jpeg", ".png", ".webp"}: text = extract_text_from_image(raw)
    elif ext == ".pdf": text = extract_text_from_pdf_with_ocr(raw)
    parsed = parse_receipt_text_or_vision(text, file.filename or "delivery", getattr(user,"business_type_val","grocery"), file_bytes=raw)
    parsed["file_hash"] = compute_file_hash(raw)
    matched = match_shared_products(parsed.get("items", []), db, master_db)
    receipt_id = save_shared_receipt(db, filename=file.filename or "delivery", uploaded_by=user.email, parsed=parsed, items=matched)
    items = []
    for i, row in enumerate(matched):
        items.append({"id": i, "raw_product_name": row["raw_product_name"], "matched_product_id": row.get("matched_product_id"), "matched_product_name": row.get("matched_product_name"), "quantity": row.get("quantity",1), "unit": row.get("unit","unit"), "barcode": row.get("barcode"), "batch_number": row.get("batch_number"), "expiry_date": row.get("expiry_date"), "purchase_price": row.get("purchase_price",0), "mrp": row.get("mrp"), "size": row.get("size"), "color": row.get("color"), "confidence_score": row.get("confidence_score",0), "status": "matched" if row.get("matched_product_id") else "needs_review" if row.get("review_status")=="needs_review" else "not_found", "error_message": row.get("error_message"), "candidates": []})
    return {"status":"review_required","import_id":receipt_id,"filename":file.filename or "delivery","format":ext.lstrip("."),"file_hash":parsed["file_hash"],"duplicate_delivery_warning":"This file was uploaded before." if parsed.get("duplicate_warning") else None,"supplier_name":parsed.get("supplier_name") or "","invoice_number":parsed.get("invoice_number") or "","invoice_date":str(parsed.get("invoice_date") or date.today().isoformat())[:10],"subtotal":parsed.get("subtotal") or 0,"total_amount":parsed.get("grand_total") or 0,"items_count":len(items),"items":items,"summary":{"total_rows":len(items),"matched":sum(i["status"]=="matched" for i in items),"needs_review":sum(i["status"]=="needs_review" for i in items),"not_found":sum(i["status"]=="not_found" for i in items),"invalid":0,"duplicates":0,"ready_to_add":sum(i["status"]=="matched" for i in items)}}


@router.post("/confirm-wholesaler")
@limiter.limit("10/minute")
def confirm_wholesaler(request: Request, body: WholesalerConfirm, user: User = Depends(require_permission("reorder.create")), db: Session = Depends(get_db), master_db: Session = Depends(get_master_db)):
    _tenant(db, user)
    receipt_id = db.scalar(select(ReceiptImport.id).where(ReceiptImport.file_hash == body.file_hash).order_by(ReceiptImport.id.desc()).limit(1))
    if not receipt_id: raise HTTPException(404, "Uploaded delivery document not found; upload it again.")
    receipt = db.get(ReceiptImport, receipt_id)
    items = [{"id": row.get("id"), "raw_product_name": row.get("product_name") or row.get("raw_product_name"), "matched_product_id": row.get("product_id"), "quantity": row.get("quantity"), "unit": row.get("unit") or "unit", "purchase_price": row.get("purchase_price") or 0.01, "selling_price": 1, "mrp": row.get("mrp"), "batch_number": row.get("batch_number"), "expiry_date": row.get("expiry_date")} for row in body.items]
    receipt_rows = db.scalars(select(ReceiptImport).where(ReceiptImport.id == receipt_id)).first()
    if receipt_rows and receipt_rows.processing_status != "review_required": raise HTTPException(409, "This delivery has already been confirmed.")
    # Receipt confirmation needs the persisted receipt line IDs; map UI line positions to staged rows.
    from ..models import ReceiptImportItem
    staged = db.scalars(select(ReceiptImportItem).where(ReceiptImportItem.receipt_import_id == receipt_id).order_by(ReceiptImportItem.id)).all()
    if len(items) != len(staged): raise HTTPException(422, "Delivery rows changed. Upload the document again and review it.")
    for i, item in enumerate(items):
        item["id"] = staged[i].id
    result = confirm_shared_receipt(db, import_id=receipt_id, user_email=user.email, payload={"supplier_name":body.supplier_name,"invoice_number":body.invoice_number,"invoice_date":receipt.invoice_date.isoformat() if receipt.invoice_date else date.today().isoformat(),"items":items}, master_db=master_db)
    return {"message": result["message"], "imported_count": result["items_imported"], "total_units": sum(int(i["quantity"]) for i in items)}
