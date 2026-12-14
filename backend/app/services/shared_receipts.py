"""Tenant-scoped receipt staging and confirmation for the shared application schema."""
from datetime import date, datetime
from difflib import SequenceMatcher
from decimal import Decimal, InvalidOperation
from typing import Any
import re
import uuid

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..models import (
    AuditLog, Category, InventoryBatch, InventoryTransaction, Product,
    Purchase, PurchaseItem, ReceiptImport, ReceiptImportItem, Supplier, User,
)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _date_or_none(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def match_shared_products(items: list[dict[str, Any]], db: Session, master_db: Session | None = None) -> list[dict[str, Any]]:
    """Match against tenant products and the business type's read-only master catalog."""
    products = db.scalars(select(Product)).all()
    master_products = []
    if master_db is not None:
        try:
            master_products = master_db.execute(text("""
                SELECT id, sku, barcode, product_name, brand, category
                FROM catalog.products
            """)).fetchall()
        except Exception:
            # A missing per-type catalog should not prevent receipt staging;
            # local tenant matching remains available.
            master_products = []
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        raw_name = str(item.get("raw_product_name") or "").strip()
        barcode = str(item.get("barcode") or "").strip() or None
        qty = _number(item.get("quantity"))
        key = (raw_name.casefold(), barcode or "")
        duplicate = key in seen
        seen.add(key)
        best = None
        best_master = None
        score = 0.0
        if qty > 0 and not duplicate:
            for product in products:
                if barcode and product.barcode and barcode == product.barcode:
                    best, score = product, 1.0
                    break
                candidate = SequenceMatcher(None, raw_name.casefold(), product.name.casefold()).ratio()
                if candidate > score:
                    best, score = product, candidate
            for master in master_products:
                if barcode and master[2] and barcode == str(master[2]).strip():
                    best, best_master, score = None, master, 1.0
                    break
                candidate = SequenceMatcher(None, raw_name.casefold(), str(master[3] or "").casefold()).ratio()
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
            "error_message": "Quantity must be greater than 0." if qty <= 0 else None,
            "unit": item.get("unit") or (best.unit if best else "unit"),
            "purchase_price": item.get("purchase_price") if item.get("purchase_price") is not None else (float(best.purchase_price) if best and best.purchase_price is not None else 0),
            "selling_price": float(best.price) if best else None,
            "mrp": item.get("mrp") if item.get("mrp") is not None else (float(best.mrp) if best and best.mrp is not None else None),
            "gst_percentage": item.get("gst_percentage") if item.get("gst_percentage") is not None else (float(best.gst_percentage) if best and best.gst_percentage is not None else None),
        })
    return output


def save_shared_receipt(
    db: Session, *, filename: str, uploaded_by: str,
    parsed: dict[str, Any], items: list[dict[str, Any]],
) -> int:
    business_id = db.info.get("business_id")
    if business_id is None:
        raise HTTPException(403, "Receipt uploads require an active business workspace.")
    file_hash = parsed.get("file_hash")
    if file_hash:
        existing = db.scalar(select(ReceiptImport.id).where(ReceiptImport.file_hash == file_hash).limit(1))
        if existing:
            parsed["duplicate_warning"] = True
    confidence = sum(_number(item.get("confidence_score")) for item in items) / max(len(items), 1)
    receipt = ReceiptImport(
        business_id=business_id, file_name=filename[:255], file_hash=file_hash,
        duplicate_warning=bool(parsed.get("duplicate_warning")), uploaded_by=uploaded_by,
        supplier_name_extracted=(parsed.get("supplier_name") or None),
        invoice_number=parsed.get("invoice_number"), invoice_date=_date_or_none(parsed.get("invoice_date")),
        processing_status="review_required", subtotal=_number(parsed.get("subtotal")),
        gst_amount=_number(parsed.get("gst_amount")), total_amount=_number(parsed.get("grand_total")),
        ai_confidence=round(confidence, 1), raw_extraction_json=parsed,
    )
    for item in items:
        receipt.items.append(ReceiptImportItem(
            business_id=business_id, raw_product_name=item["raw_product_name"],
            matched_product_id=item.get("matched_product_id"), match_source=item.get("match_source", "new_unmatched"),
            master_product_id=item.get("master_product_id"), quantity=_number(item.get("quantity"), 1),
            unit=item.get("unit") or "unit", barcode=item.get("barcode"), serial_number=item.get("serial_number"),
            size=item.get("size"), color=item.get("color"), error_message=item.get("error_message"),
            mrp=item.get("mrp"), purchase_price=item.get("purchase_price"), gst_percentage=item.get("gst_percentage"),
            batch_number=item.get("batch_number"), expiry_date=_date_or_none(item.get("expiry_date")),
            confidence_score=_number(item.get("confidence_score")), confidence_level=item.get("confidence_level") or "UNKNOWN",
            review_status=item.get("review_status") or "pending",
        ))
    db.add(receipt)
    db.commit()
    return receipt.id


def serialize_receipt(receipt: ReceiptImport) -> dict[str, Any]:
    return {
        "id": receipt.id, "file_name": receipt.file_name, "uploaded_by": receipt.uploaded_by,
        "supplier_name": receipt.supplier_name_extracted, "invoice_number": receipt.invoice_number,
        "invoice_date": receipt.invoice_date.isoformat() if receipt.invoice_date else None,
        "processing_status": receipt.processing_status, "subtotal": float(receipt.subtotal or 0),
        "gst_amount": float(receipt.gst_amount or 0), "total_amount": float(receipt.total_amount or 0),
        "ai_confidence": float(receipt.ai_confidence or 0), "created_at": receipt.created_at.isoformat() if receipt.created_at else None,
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
        } for row in receipt.items],
    }


def confirm_shared_receipt(
    db: Session, *, import_id: int, user_email: str, payload: dict[str, Any], master_db: Session | None = None,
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
        supplier_name = str(payload.get("supplier_name") or "").strip()
        invoice_number = str(payload.get("invoice_number") or "").strip()
        invoice_date = date.fromisoformat(str(payload.get("invoice_date") or ""))
        items = payload.get("items") or []
        if not supplier_name or not invoice_number or not items:
            raise HTTPException(422, "Verified supplier, invoice number, date, and at least one item are required.")

        supplier = db.scalar(select(Supplier).where(Supplier.name == supplier_name).limit(1))
        if supplier is None:
            supplier = Supplier(business_id=business_id, name=supplier_name, gstin=payload.get("supplier_gstin"))
            db.add(supplier)
            db.flush()
        duplicate_purchase = db.scalar(select(Purchase.id).where(
            Purchase.supplier_id == supplier.id,
            Purchase.invoice_number == invoice_number,
        ).limit(1))
        if duplicate_purchase:
            raise HTTPException(409, "This supplier invoice has already been imported.")

        prepared: list[tuple[dict[str, Any], Product, int, Decimal, Decimal, Decimal]] = []
        receipt_items_by_id = {row.id: row for row in receipt.items}
        for item in items:
            qty_dec = Decimal(str(item.get("quantity", 0)))
            cost = Decimal(str(item.get("purchase_price", 0)))
            if not qty_dec.is_finite() or qty_dec <= 0 or qty_dec != qty_dec.to_integral_value():
                raise HTTPException(422, "Quantity must be a positive whole number because stock is currently stored as units.")
            if not cost.is_finite() or cost <= 0:
                raise HTTPException(422, "Every receipt line needs a verified unit cost greater than zero.")
            product = None
            matched_id = item.get("matched_product_id")
            if matched_id:
                product = db.scalar(select(Product).where(Product.id == int(matched_id)))
                if product is None:
                    raise HTTPException(422, "A selected product is not available in this business catalog.")
            else:
                selling = Decimal(str(item.get("selling_price") or 0))
                if not selling.is_finite() or selling <= 0:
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
                product_barcode = item.get("barcode") or (master_row[2] if master_row else None)
                product = Product(
                    business_id=business_id, sku=f"RCPT-{clean_sku}-{uuid.uuid4().hex[:8].upper()}",
                    name=str(item.get("raw_product_name") or "New product")[:180], category_id=category.id,
                    unit=str(item.get("unit") or "unit")[:30], price=selling, purchase_price=cost,
                    mrp=item.get("mrp"), gst_percentage=item.get("gst_percentage"), barcode=product_barcode,
                    brand=master_row[4] if master_row else None,
                    subcategory=master_row[6] if master_row else None,
                    description=master_row[7] if master_row else None,
                    master_product_id=item.get("master_product_id"), current_stock=0, supplier_id=supplier.id,
                )
                db.add(product)
                db.flush()
            gst = Decimal(str(item.get("gst_percentage") or 0))
            if gst < 0 or gst > 100:
                raise HTTPException(422, "GST percentage must be between 0 and 100.")
            mrp_value = Decimal(str(item.get("mrp") or 0))
            if not mrp_value.is_finite() or mrp_value < 0:
                raise HTTPException(422, "MRP must be zero or greater.")
            receipt_item_id = item.get("id")
            if receipt_item_id is not None:
                receipt_item = receipt_items_by_id.get(int(receipt_item_id))
                if receipt_item is None:
                    raise HTTPException(422, "A receipt line does not belong to this import.")
                receipt_item.raw_product_name = str(item.get("raw_product_name") or receipt_item.raw_product_name)[:255]
                receipt_item.matched_product_id = product.id
                receipt_item.quantity = qty_dec
                receipt_item.unit = str(item.get("unit") or "unit")[:30]
                receipt_item.barcode = item.get("barcode")
                receipt_item.mrp = mrp_value if mrp_value > 0 else None
                receipt_item.purchase_price = cost
                receipt_item.gst_percentage = gst
                receipt_item.batch_number = item.get("batch_number")
                receipt_item.expiry_date = _date_or_none(item.get("expiry_date"))
                receipt_item.review_status = "verified"
                receipt_item.edited_by = user_email
            prepared.append((item, product, int(qty_dec), cost, gst, mrp_value))

        subtotal = sum(Decimal(qty) * cost for _, _, qty, cost, _, _ in prepared)
        gst_total = sum(Decimal(qty) * cost * gst / Decimal(100) for _, _, qty, cost, gst, _ in prepared)
        purchase = Purchase(
            business_id=business_id, supplier_id=supplier.id, invoice_number=invoice_number[:100],
            purchase_date=invoice_date, subtotal=subtotal, gst_amount=gst_total, total_amount=subtotal + gst_total,
            payment_status="PAID", source="receipt_ai",
        )
        db.add(purchase)
        db.flush()

        for item, product, qty, cost, gst, mrp in prepared:
            before = int(product.current_stock or 0)
            product.current_stock = before + qty
            product.purchase_price = cost
            product.mrp = mrp if mrp > 0 else product.mrp
            product.gst_percentage = gst
            if item.get("barcode"):
                product.barcode = str(item["barcode"])
            expiry = date.fromisoformat(item["expiry_date"]) if item.get("expiry_date") else None
            batch = item.get("batch_number") or f"INV-{invoice_number}"[:80]
            db.add(InventoryBatch(business_id=business_id, product_id=product.id, lot_number=batch[:80], quantity=qty, received_date=invoice_date, expiry_date=expiry))
            db.add(InventoryTransaction(
                business_id=business_id, product_id=product.id, quantity_delta=qty,
                stock_before=before, stock_after=before + qty, transaction_type="purchase",
                source="receipt_ai", reference_id=invoice_number[:100], note=f"Receipt import #{import_id}",
            ))
            db.add(PurchaseItem(
                business_id=business_id, purchase_id=purchase.id, product_id=product.id,
                product_name=product.name, quantity=qty, unit=str(item.get("unit") or product.unit)[:30],
                unit_price=cost, mrp=mrp if mrp > 0 else None, gst_percentage=gst,
                line_total=Decimal(qty) * cost, batch_number=batch[:80], expiry_date=expiry,
            ))

        receipt.supplier_id = supplier.id
        receipt.supplier_name_extracted = supplier_name
        receipt.invoice_number = invoice_number
        receipt.invoice_date = invoice_date
        receipt.processing_status = "imported"
        receipt.confirmed_at = datetime.utcnow()
        receipt.confirmed_by = user_email
        receipt.subtotal = subtotal
        receipt.gst_amount = gst_total
        receipt.total_amount = subtotal + gst_total
        actor_id = db.scalar(select(User.id).where(User.email == user_email).limit(1))
        db.add(AuditLog(
            business_id=business_id, user_id=actor_id, action="RECEIPT_IMPORTED", entity="receipt_imports",
            entity_id=str(import_id), payload={"invoice_number": invoice_number, "supplier": supplier_name,
                "items_count": len(prepared), "total_amount": float(subtotal + gst_total)},
        ))
        db.commit()
        return {"status": "success", "message": f"Successfully imported receipt {invoice_number} with {len(prepared)} items.",
            "import_id": import_id, "purchase_id": purchase.id, "total_amount": float(subtotal + gst_total),
            "items_imported": len(prepared)}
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
