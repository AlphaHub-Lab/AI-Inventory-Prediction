"""Tenant-scoped receipt staging and confirmation for the shared application schema."""
from datetime import date, datetime, timezone
from difflib import SequenceMatcher
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
from typing import Any, Callable
import re
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session, selectinload

from ..models import (
    AuditLog, Category, InventoryBatch, InventoryTransaction, Product,
    Purchase, PurchaseItem, ReceiptImport, ReceiptImportItem, Supplier, User,
)

_TWO_DP = Decimal("0.01")


def _number(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value) if value is not None else default
        return num if math.isfinite(num) else default
    except (TypeError, ValueError):
        return default


def _finite_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _trunc(value: Any, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _date_or_none(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    candidate = raw[:10].replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y"):
        try:
            return datetime.strptime(candidate, fmt).date()
        except ValueError:
            continue
    return None


def _to_decimal(value: Any, label: str) -> Decimal:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise HTTPException(422, f"Invalid numeric value for {label}.") from exc
    if not dec.is_finite():
        raise HTTPException(422, f"Value for {label} must be finite.")
    return dec


def match_shared_products(
    items: list[dict[str, Any]],
    db: Session,
    master_db: Session | None = None,
    *,
    master_db_factory: Callable[[], Session | None] | None = None,
) -> list[dict[str, Any]]:
    """Match against tenant products and lazily fall back to the read-only master catalog."""
    products = db.scalars(select(Product)).all()
    barcode_map: dict[str, Product] = {}
    sku_map: dict[str, Product] = {}
    name_map: dict[str, Product] = {}
    local_entries: list[tuple[Product, str]] = []
    for product in products:
        if product.barcode:
            bc = product.barcode.strip()
            if bc and bc not in barcode_map:
                barcode_map[bc] = product
        if product.sku:
            sku_key = product.sku.strip().casefold()
            if sku_key and sku_key not in sku_map:
                sku_map[sku_key] = product
        name_cf = (product.name or "").strip().casefold()
        if name_cf and name_cf not in name_map:
            name_map[name_cf] = product
        local_entries.append((product, name_cf))

    master_loaded = False
    master_barcode_map: dict[str, Any] = {}
    master_sku_map: dict[str, Any] = {}
    master_entries: list[tuple[Any, str]] = []
    opened_master_db: Session | None = None

    def _ensure_master_loaded() -> None:
        nonlocal master_loaded, opened_master_db
        if master_loaded:
            return
        master_loaded = True
        session = master_db
        if session is None and master_db_factory is not None:
            opened_master_db = master_db_factory()
            session = opened_master_db
        if session is None:
            return
        try:
            rows = session.execute(text("""
                SELECT id, sku, barcode, product_name, brand, category
                FROM catalog.products
            """)).fetchall()
        except Exception:
            # A missing per-type catalog should not prevent receipt staging;
            # local tenant matching remains available.
            rows = []
        for master in rows:
            m_sku = str(master[1] or "").strip().casefold()
            if m_sku and m_sku not in master_sku_map:
                master_sku_map[m_sku] = master
            m_bc = str(master[2] or "").strip()
            if m_bc and m_bc not in master_barcode_map:
                master_barcode_map[m_bc] = master
            master_entries.append((master, str(master[3] or "").strip().casefold()))

    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    try:
        for item in items:
            raw_name = str(item.get("raw_product_name") or "").strip()
            raw_cf = raw_name.casefold()
            barcode = str(item.get("barcode") or "").strip() or None
            sku_hint = str(item.get("sku") or "").strip().casefold() or None
            qty = _number(item.get("quantity"))
            key = (raw_cf, barcode or "")
            duplicate = key in seen
            seen.add(key)
            best = None
            best_master = None
            score = 0.0
            candidates: list[dict[str, Any]] = []
            if qty > 0 and not duplicate:
                if barcode and barcode in barcode_map:
                    best, score = barcode_map[barcode], 1.0
                elif sku_hint and sku_hint in sku_map:
                    best, score = sku_map[sku_hint], 1.0
                elif raw_cf and raw_cf in name_map:
                    best, score = name_map[raw_cf], 1.0
                else:
                    scored_local: list[tuple[float, Product]] = []
                    for product, name_cf in local_entries:
                        candidate = SequenceMatcher(None, raw_cf, name_cf).ratio() if raw_cf and name_cf else 0.0
                        if candidate >= 0.50:
                            scored_local.append((candidate, product))
                        if candidate > score:
                            best, score = product, candidate
                    if scored_local and score < 1.0:
                        scored_local.sort(key=lambda pair: pair[0], reverse=True)
                        candidates = [
                            {
                                "product_id": p.id,
                                "product_name": p.name,
                                "sku": p.sku,
                                "barcode": p.barcode,
                                "size": p.size,
                                "color": p.color,
                                "score": round(s * 100, 1),
                            }
                            for s, p in scored_local[:5]
                        ]
                # Never overwrite an accepted local match (especially exact barcode/SKU) with master catalog.
                if best is None or score < 0.75:
                    _ensure_master_loaded()
                    if barcode and barcode in master_barcode_map:
                        best, best_master, score = None, master_barcode_map[barcode], 1.0
                    elif sku_hint and sku_hint in master_sku_map:
                        best, best_master, score = None, master_sku_map[sku_hint], 1.0
                    else:
                        for master, master_cf in master_entries:
                            candidate = SequenceMatcher(None, raw_cf, master_cf).ratio() if raw_cf and master_cf else 0.0
                            if candidate > score:
                                best, best_master, score = None, master, candidate
            confidence = round(score * 100, 1)
            has_candidate = best is not None or best_master is not None
            accepted_candidate = has_candidate and confidence >= 75
            status = "duplicate" if duplicate else "invalid" if qty <= 0 else "matched" if accepted_candidate and confidence >= 92 else "needs_review" if accepted_candidate else "not_found"
            match_source = "local" if best and accepted_candidate else "master" if best_master and accepted_candidate else "new_unmatched"
            output.append({
                **item,
                "raw_product_name": raw_name or "Unknown item",
                "matched_product_id": best.id if best and status in {"matched", "needs_review"} else None,
                "matched_product_name": best.name if best else (str(best_master[3]) if best_master else None),
                "master_product_id": str(best_master[0]) if best_master and status in {"matched", "needs_review"} else None,
                "match_source": match_source,
                "confidence_score": confidence,
                "confidence_level": "HIGH" if confidence >= 92 else "MEDIUM" if confidence >= 75 else "LOW",
                "review_status": status,
                "candidates": candidates if status == "needs_review" else [],
                "error_message": "Quantity must be greater than 0." if qty <= 0 else None,
                "unit": item.get("unit") or (best.unit if best else "unit"),
                "purchase_price": item.get("purchase_price") if item.get("purchase_price") is not None else (float(best.purchase_price) if best and best.purchase_price is not None else 0),
                "selling_price": float(best.price) if best else None,
                "mrp": item.get("mrp") if item.get("mrp") is not None else (float(best.mrp) if best and best.mrp is not None else None),
                "gst_percentage": item.get("gst_percentage") if item.get("gst_percentage") is not None else (float(best.gst_percentage) if best and best.gst_percentage is not None else None),
            })
    finally:
        if opened_master_db is not None:
            opened_master_db.close()
    return output


def save_shared_receipt(
    db: Session, *, filename: str, uploaded_by: str,
    parsed: dict[str, Any], items: list[dict[str, Any]],
) -> int:
    business_id = db.info.get("business_id")
    if business_id is None:
        raise HTTPException(403, "Receipt uploads require an active business workspace.")
    file_hash = _trunc(parsed.get("file_hash"), 64)
    if file_hash:
        existing = db.scalar(select(ReceiptImport.id).where(ReceiptImport.file_hash == file_hash).limit(1))
        if existing:
            parsed["duplicate_warning"] = True
    confidence = sum(_number(item.get("confidence_score")) for item in items) / max(len(items), 1)
    receipt = ReceiptImport(
        business_id=business_id,
        file_name=_trunc(filename, 255) or "receipt",
        file_hash=file_hash,
        duplicate_warning=bool(parsed.get("duplicate_warning")),
        uploaded_by=_trunc(uploaded_by, 255) or "unknown",
        supplier_name_extracted=_trunc(parsed.get("supplier_name"), 255),
        invoice_number=_trunc(parsed.get("invoice_number"), 100),
        invoice_date=_date_or_none(parsed.get("invoice_date")),
        processing_status="review_required",
        subtotal=_number(parsed.get("subtotal")),
        gst_amount=_number(parsed.get("gst_amount")),
        total_amount=_number(parsed.get("grand_total")),
        ai_confidence=round(confidence, 1),
        raw_extraction_json=parsed,
    )
    for item in items:
        receipt.items.append(ReceiptImportItem(
            business_id=business_id,
            raw_product_name=_trunc(item.get("raw_product_name"), 255) or "Unknown item",
            matched_product_id=item.get("matched_product_id"),
            match_source=_trunc(item.get("match_source"), 50) or "new_unmatched",
            master_product_id=_trunc(item.get("master_product_id"), 100),
            quantity=_number(item.get("quantity"), 1),
            unit=_trunc(item.get("unit"), 30) or "unit",
            barcode=_trunc(item.get("barcode"), 100),
            serial_number=_trunc(item.get("serial_number"), 100),
            size=_trunc(item.get("size"), 50),
            color=_trunc(item.get("color"), 50),
            error_message=str(item["error_message"]) if item.get("error_message") else None,
            mrp=_finite_or_none(item.get("mrp")),
            purchase_price=_finite_or_none(item.get("purchase_price")),
            gst_percentage=_finite_or_none(item.get("gst_percentage")),
            batch_number=_trunc(item.get("batch_number"), 80),
            expiry_date=_date_or_none(item.get("expiry_date")),
            confidence_score=_number(item.get("confidence_score")),
            confidence_level=_trunc(item.get("confidence_level"), 50) or "UNKNOWN",
            review_status=_trunc(item.get("review_status"), 50) or "pending",
        ))
    db.add(receipt)
    db.commit()
    return receipt.id


def _summarize_receipt_items(items: list[Any]) -> dict[str, Any]:
    expiries = [row.expiry_date for row in items if getattr(row, "expiry_date", None) is not None]
    batches = sorted({
        batch.strip()
        for row in items
        if (batch := getattr(row, "batch_number", None)) and batch.strip()
    })
    if len(batches) > 3:
        batch_summary = f"{', '.join(batches[:3])} (+{len(batches) - 3} more)"
    elif batches:
        batch_summary = ", ".join(batches)
    else:
        batch_summary = None
    return {
        "item_count": len(items),
        "earliest_expiry": min(expiries).isoformat() if expiries else None,
        "batch_summary": batch_summary,
    }


def serialize_receipt(
    receipt: ReceiptImport,
    supplier_gstin: str | None = None,
    *,
    include_items: bool = True,
    purchase: Purchase | None = None,
    item_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_gstin = supplier_gstin
    resolved_purchase = purchase
    session = object_session(receipt) if include_items else None
    if include_items and not resolved_gstin and receipt.supplier_id is not None and session is not None:
        resolved_gstin = session.scalar(select(Supplier.gstin).where(Supplier.id == receipt.supplier_id).limit(1))
    if include_items and resolved_purchase is None and receipt.supplier_id is not None and receipt.invoice_number and session is not None:
        resolved_purchase = session.scalar(
            select(Purchase)
            .where(
                Purchase.supplier_id == receipt.supplier_id,
                Purchase.invoice_number == receipt.invoice_number,
            )
            .limit(1)
        )
    if not resolved_gstin and isinstance(receipt.raw_extraction_json, dict):
        resolved_gstin = receipt.raw_extraction_json.get("supplier_gstin")
    summary = (
        item_summary
        if item_summary is not None
        else (_summarize_receipt_items(receipt.items) if include_items else {"item_count": 0, "earliest_expiry": None, "batch_summary": None})
    )
    payment_status = (
        resolved_purchase.payment_status or "PAID"
        if resolved_purchase is not None
        else ("PENDING" if receipt.processing_status != "imported" else "PAID")
    )
    updated_at = getattr(receipt, "updated_at", None)
    return {
        "id": receipt.id, "file_name": receipt.file_name, "uploaded_by": receipt.uploaded_by,
        "supplier_id": str(receipt.supplier_id) if receipt.supplier_id is not None else None,
        "supplier_name": receipt.supplier_name_extracted,
        "supplier_gstin": resolved_gstin,
        "invoice_number": receipt.invoice_number,
        "invoice_date": receipt.invoice_date.isoformat() if receipt.invoice_date else None,
        "processing_status": receipt.processing_status,
        "duplicate_warning": bool(getattr(receipt, "duplicate_warning", False)),
        "purchase_id": resolved_purchase.id if resolved_purchase is not None else None,
        "payment_status": payment_status,
        "item_count": summary["item_count"],
        "earliest_expiry": summary["earliest_expiry"],
        "batch_summary": summary["batch_summary"],
        "subtotal": float(receipt.subtotal or 0),
        "gst_amount": float(receipt.gst_amount or 0), "total_amount": float(receipt.total_amount or 0),
        "ai_confidence": float(receipt.ai_confidence or 0), "created_at": receipt.created_at.isoformat() if receipt.created_at else None,
        "updated_at": updated_at.isoformat() if updated_at else None,
        "confirmed_at": receipt.confirmed_at.isoformat() if receipt.confirmed_at else None,
        "confirmed_by": receipt.confirmed_by,
        "items": [{
            "id": row.id, "raw_product_name": row.raw_product_name,
            "matched_product_id": row.matched_product_id, "match_source": row.match_source,
            "matched_product_name": row.matched_product.name if row.matched_product else None,
            "selling_price": float(row.matched_product.price) if row.matched_product else None,
            "master_product_id": row.master_product_id, "quantity": float(row.quantity or 1), "unit": row.unit,
            "mrp": float(row.mrp) if row.mrp is not None else None,
            "purchase_price": float(row.purchase_price) if row.purchase_price is not None else None,
            "gst_percentage": float(row.gst_percentage) if row.gst_percentage is not None else None,
            "batch_number": row.batch_number, "expiry_date": row.expiry_date.isoformat() if row.expiry_date else None,
            "confidence_score": float(row.confidence_score or 0), "confidence_level": row.confidence_level,
            "review_status": row.review_status, "barcode": row.barcode, "serial_number": row.serial_number,
        } for row in receipt.items] if include_items else [],
    }


def confirm_shared_receipt(
    db: Session, *, import_id: int, user_email: str, payload: dict[str, Any],
    master_db: Session | None = None, actor_user_id: Any = None,
) -> dict[str, Any]:
    business_id = db.info.get("business_id")
    if business_id is None:
        raise HTTPException(403, "Receipt confirmation requires an active business workspace.")
    try:
        receipt = db.scalar(
            select(ReceiptImport).options(selectinload(ReceiptImport.items))
            .where(ReceiptImport.id == import_id).with_for_update()
        )
        if receipt is None:
            raise HTTPException(404, "Receipt import not found.")
        if receipt.processing_status != "review_required":
            raise HTTPException(409, "Receipt is not awaiting review and cannot be imported again.")
        supplier_name = _trunc(payload.get("supplier_name"), 150) or ""
        invoice_number = _trunc(payload.get("invoice_number"), 100) or ""
        supplier_gstin = _trunc(payload.get("supplier_gstin"), 20)
        try:
            invoice_date = date.fromisoformat(str(payload.get("invoice_date") or ""))
        except ValueError as exc:
            raise HTTPException(422, "Invoice date must be a valid YYYY-MM-DD date.") from exc
        items = payload.get("items") or []
        if not supplier_name or not invoice_number or not items:
            raise HTTPException(422, "Verified supplier, invoice number, date, and at least one item are required.")
        payment_status = str(payload.get("payment_status") or "PAID").strip().upper()
        if payment_status not in {"PAID", "PENDING"}:
            raise HTTPException(422, "Payment status must be PAID or PENDING.")

        supplier = db.scalar(select(Supplier).where(func.lower(Supplier.name) == supplier_name.lower()).limit(1))
        if supplier is None:
            supplier = Supplier(business_id=business_id, name=supplier_name, gstin=supplier_gstin)
            db.add(supplier)
            db.flush()
        elif supplier_gstin and not supplier.gstin:
            supplier.gstin = supplier_gstin
        duplicate_purchase = db.scalar(select(Purchase.id).where(
            Purchase.supplier_id == supplier.id,
            Purchase.invoice_number == invoice_number,
        ).limit(1))
        if duplicate_purchase:
            raise HTTPException(409, "This supplier invoice has already been imported.")

        prepared: list[tuple[dict[str, Any], Product, int, Decimal, Decimal | None, Decimal | None, str]] = []
        original_items = list(receipt.items)
        receipt_items_by_id = {row.id: row for row in original_items}
        submitted_ids: set[int] = set()
        fallback_batch = _trunc(f"INV-{invoice_number}", 80) or f"RCPT-{import_id}"
        for item in items:
            qty_dec = _to_decimal(item.get("quantity", 0), "quantity")
            cost = _to_decimal(item.get("purchase_price", 0), "purchase_price")
            if qty_dec <= 0 or qty_dec != qty_dec.to_integral_value():
                raise HTTPException(422, "Quantity must be a positive whole number because stock is currently stored as units.")
            if cost <= 0:
                raise HTTPException(422, "Every receipt line needs a verified unit cost greater than zero.")
            product = None
            matched_id = item.get("matched_product_id")
            if matched_id:
                product = db.scalar(select(Product).where(Product.id == int(matched_id)).with_for_update())
                if product is None:
                    raise HTTPException(422, "A selected product is not available in this business catalog.")
            else:
                selling = _to_decimal(item.get("selling_price") or 0, "selling_price")
                if selling <= 0:
                    raise HTTPException(422, "Enter a verified selling price for each new product.")
                master_row = None
                if item.get("master_product_id") and master_db is not None:
                    master_row = master_db.execute(text("""
                        SELECT id, sku, barcode, product_name, brand, category, subcategory, description
                        FROM catalog.products WHERE id::text = :id LIMIT 1
                    """), {"id": str(item["master_product_id"])}).fetchone()
                    if master_row is None:
                        raise HTTPException(422, "Selected master catalog product is no longer available.")
                category_name = (master_row[5] if master_row else None) or "Imported"
                category = db.scalar(select(Category).where(Category.name == category_name).limit(1))
                if category is None:
                    category = Category(business_id=business_id, name=category_name)
                    db.add(category)
                    db.flush()
                master_sku = str(master_row[1]) if master_row and master_row[1] else ""
                clean_sku = re.sub(r"[^A-Z0-9]", "", str(item.get("barcode") or master_sku or item.get("raw_product_name") or "ITEM").upper())[:28] or "ITEM"
                product_barcode = _trunc(item.get("barcode") or (master_row[2] if master_row else None), 100)
                gst_new = None
                if item.get("gst_percentage") is not None and item.get("gst_percentage") != "":
                    gst_new = _to_decimal(item.get("gst_percentage"), "gst_percentage")
                mrp_new = None
                if item.get("mrp") is not None and item.get("mrp") != "":
                    mrp_new = _to_decimal(item.get("mrp"), "mrp")
                product = Product(
                    business_id=business_id, sku=f"RCPT-{clean_sku}-{uuid.uuid4().hex[:8].upper()}",
                    name=_trunc(item.get("raw_product_name"), 180) or "New product", category_id=category.id,
                    unit=_trunc(item.get("unit"), 30) or "unit", price=selling, purchase_price=cost,
                    mrp=mrp_new, gst_percentage=gst_new, barcode=product_barcode,
                    brand=_trunc(master_row[4], 120) if master_row else None,
                    subcategory=_trunc(master_row[6], 120) if master_row else None,
                    description=master_row[7] if master_row else None,
                    master_product_id=_trunc(item.get("master_product_id"), 100), current_stock=0, supplier_id=supplier.id,
                )
                db.add(product)
                db.flush()

            gst: Decimal | None = None
            if item.get("gst_percentage") is not None and item.get("gst_percentage") != "":
                gst = _to_decimal(item.get("gst_percentage"), "gst_percentage")
                if gst < 0 or gst > 100:
                    raise HTTPException(422, "GST percentage must be between 0 and 100.")
            mrp_value: Decimal | None = None
            if item.get("mrp") is not None and item.get("mrp") != "":
                mrp_value = _to_decimal(item.get("mrp"), "mrp")
                if mrp_value < 0:
                    raise HTTPException(422, "MRP must be zero or greater.")

            batch_value = _trunc(item.get("batch_number"), 80) or fallback_batch
            expiry_value = _date_or_none(item.get("expiry_date"))
            receipt_item_id = item.get("id")
            if receipt_item_id is not None:
                receipt_item = receipt_items_by_id.get(int(receipt_item_id))
                if receipt_item is None:
                    raise HTTPException(422, "A receipt line does not belong to this import.")
                submitted_ids.add(int(receipt_item_id))
                receipt_item.raw_product_name = _trunc(item.get("raw_product_name") or receipt_item.raw_product_name, 255) or receipt_item.raw_product_name
                receipt_item.matched_product_id = product.id
                receipt_item.quantity = qty_dec
                receipt_item.unit = _trunc(item.get("unit"), 30) or "unit"
                receipt_item.barcode = _trunc(item.get("barcode"), 100)
                receipt_item.mrp = mrp_value if mrp_value is not None and mrp_value > 0 else None
                receipt_item.purchase_price = cost
                receipt_item.gst_percentage = gst
                receipt_item.batch_number = batch_value
                receipt_item.expiry_date = expiry_value
                receipt_item.review_status = "verified"
                receipt_item.edited_by = _trunc(user_email, 255)
            else:
                db.add(ReceiptImportItem(
                    business_id=business_id,
                    receipt_import_id=receipt.id,
                    raw_product_name=_trunc(item.get("raw_product_name"), 255) or product.name,
                    matched_product_id=product.id,
                    match_source="manual",
                    master_product_id=_trunc(item.get("master_product_id"), 100),
                    quantity=qty_dec,
                    unit=_trunc(item.get("unit"), 30) or "unit",
                    barcode=_trunc(item.get("barcode"), 100),
                    serial_number=_trunc(item.get("serial_number"), 100),
                    mrp=mrp_value if mrp_value is not None and mrp_value > 0 else None,
                    purchase_price=cost,
                    gst_percentage=gst,
                    batch_number=batch_value,
                    expiry_date=expiry_value,
                    confidence_score=100,
                    confidence_level="HIGH",
                    review_status="verified",
                    edited_by=_trunc(user_email, 255),
                ))
            prepared.append((item, product, int(qty_dec), cost, gst, mrp_value, batch_value))

        if submitted_ids:
            for existing_row in original_items:
                if existing_row.id not in submitted_ids:
                    db.delete(existing_row)

        subtotal = sum((Decimal(qty) * cost for _, _, qty, cost, _, _, _ in prepared), Decimal("0")).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        gst_total = sum(
            (Decimal(qty) * cost * (gst if gst is not None else Decimal("0")) / Decimal("100") for _, _, qty, cost, gst, _, _ in prepared),
            Decimal("0"),
        ).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        grand_total = (subtotal + gst_total).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

        purchase = Purchase(
            business_id=business_id, supplier_id=supplier.id, invoice_number=invoice_number,
            purchase_date=invoice_date, subtotal=subtotal, gst_amount=gst_total, total_amount=grand_total,
            payment_status=payment_status, source="receipt_ai",
        )
        db.add(purchase)
        db.flush()

        actor_id = actor_user_id if actor_user_id is not None else db.scalar(select(User.id).where(User.email == user_email).limit(1))

        for item, product, qty, cost, gst, mrp, batch in prepared:
            before = int(product.current_stock or 0)
            product.current_stock = before + qty
            product.purchase_price = cost
            if mrp is not None and mrp > 0:
                product.mrp = mrp
            if gst is not None:
                product.gst_percentage = gst
            if item.get("barcode"):
                product.barcode = _trunc(item["barcode"], 100)
            expiry = _date_or_none(item.get("expiry_date"))
            db.add(InventoryBatch(business_id=business_id, product_id=product.id, lot_number=batch, quantity=qty, received_date=invoice_date, expiry_date=expiry))
            db.add(InventoryTransaction(
                business_id=business_id, product_id=product.id, quantity_delta=qty,
                stock_before=before, stock_after=before + qty, transaction_type="purchase",
                source="receipt_ai", reference_id=invoice_number, note=f"Receipt import #{import_id}",
                user_id=actor_id,
            ))
            line_total = (Decimal(qty) * cost).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
            db.add(PurchaseItem(
                business_id=business_id, purchase_id=purchase.id, product_id=product.id,
                product_name=product.name, quantity=qty, unit=_trunc(item.get("unit") or product.unit, 30) or "unit",
                unit_price=cost, mrp=mrp if mrp is not None and mrp > 0 else None, gst_percentage=gst,
                line_total=line_total, batch_number=batch, expiry_date=expiry,
            ))

        receipt.supplier_id = supplier.id
        receipt.supplier_name_extracted = supplier_name
        receipt.invoice_number = invoice_number
        receipt.invoice_date = invoice_date
        receipt.processing_status = "imported"
        receipt.confirmed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        receipt.confirmed_by = _trunc(user_email, 255)
        receipt.subtotal = subtotal
        receipt.gst_amount = gst_total
        receipt.total_amount = grand_total
        db.add(AuditLog(
            business_id=business_id, user_id=actor_id, action="RECEIPT_IMPORTED", entity="receipt_imports",
            entity_id=str(import_id), payload={"invoice_number": invoice_number, "supplier": supplier_name,
                "items_count": len(prepared), "total_amount": float(grand_total), "payment_status": payment_status},
        ))
        db.commit()
        return {"status": "success", "message": f"Successfully imported receipt {invoice_number} with {len(prepared)} items.",
            "import_id": import_id, "purchase_id": purchase.id, "payment_status": payment_status,
            "total_amount": float(grand_total), "items_imported": len(prepared)}
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "This supplier invoice was imported concurrently or already exists.") from exc
    except (ValueError, InvalidOperation) as exc:
        db.rollback()
        raise HTTPException(422, "Receipt contains an invalid date or numeric value.") from exc
    except Exception:
        db.rollback()
        raise
