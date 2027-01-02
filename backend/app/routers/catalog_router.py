"""Master catalog search and tenant-scoped product import."""

import json
import logging
import uuid
from ..dates import business_today
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from ..dependencies import get_catalog_business_db, get_current_user, get_master_db, require_permission
from ..database_manager import is_single_database_mode
from ..models import AuditLog, Category, InventoryBatch, InventoryTransaction, Product, Supplier, User
from ..rate_limit import limiter

router = APIRouter(prefix="/api/catalog", tags=["Master Catalog"])
logger = logging.getLogger(__name__)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_optional_supplier_id(db: Session, supplier_id: Optional[Any]) -> Optional[str]:
    if supplier_id is None or str(supplier_id).strip() == "":
        return None
    raw = str(supplier_id).strip()
    if db.get_bind().dialect.name == "postgresql":
        try:
            return str(uuid.UUID(raw))
        except ValueError as exc:
            raise HTTPException(422, "Invalid supplier_id format.") from exc
    return raw


class ImportProductInput(BaseModel):
    master_product_id: str
    selling_price: float = Field(ge=0)
    purchase_price: float = Field(ge=0)
    mrp: Optional[float] = Field(default=None, ge=0)
    initial_stock: float = Field(default=0.0, ge=0)
    reorder_level: float = Field(default=10.0, ge=0)
    supplier_id: Optional[str] = None
    batch_number: Optional[str] = None
    expiry_date: Optional[str] = None


@router.get("/search")
def search_catalog_products(
    q: str = Query(default=""),
    category: Optional[str] = None,
    limit: int = Query(default=1000, ge=1, le=2000),
    user: User = Depends(get_current_user),
    local_db: Session = Depends(get_catalog_business_db),
    master_db: Session = Depends(get_master_db),
):
    """
    Search or list the current business catalog and its read-only master catalog.
    When `q` is empty, returns all products in the business type's global master catalog.
    """
    raw_q = q.strip()
    query_term = f"%{_escape_like(raw_q)}%" if raw_q else None

    # 1. Search products already held by this business.
    local_sql = """
        SELECT id, master_product_id, sku, barcode, product_name, brand, category,
               current_stock, reorder_level, selling_price, purchase_price, mrp, status
        FROM products
        WHERE 1=1
    """
    params: Dict[str, Any] = {}
    if query_term:
        local_sql += " AND (product_name ILIKE :q ESCAPE '\\' OR sku ILIKE :q ESCAPE '\\' OR barcode ILIKE :q ESCAPE '\\' OR brand ILIKE :q ESCAPE '\\')"
        params["q"] = query_term
    if category:
        cat_term = f"%{_escape_like(category.strip())}%"
        local_sql += " AND category ILIKE :cat ESCAPE '\\'"
        params["cat"] = cat_term
    local_sql += " LIMIT :limit"
    params["limit"] = limit

    if is_single_database_mode():
        stmt = select(Product, Category.name).join(Category, Product.category_id == Category.id)
        if query_term:
            stmt = stmt.where(
                or_(Product.name.ilike(query_term, escape="\\"), Product.sku.ilike(query_term, escape="\\"),
                    Product.barcode.ilike(query_term, escape="\\"), Product.brand.ilike(query_term, escape="\\"))
            )
        if category:
            stmt = stmt.where(Category.name.ilike(f"%{_escape_like(category.strip())}%", escape="\\"))
        local_rows = local_db.execute(stmt.limit(limit)).all()
        local_results = [{
            "id": product.id, "master_product_id": product.master_product_id, "sku": product.sku,
            "barcode": product.barcode, "product_name": product.name, "brand": product.brand,
            "category": category_name, "current_stock": float(product.current_stock or 0),
            "reorder_level": float(product.reorder_point or 0), "selling_price": float(product.price or 0),
            "purchase_price": float(product.purchase_price or 0), "mrp": float(product.mrp) if product.mrp is not None else None,
            "status": product.status, "is_local": True,
        } for product, category_name in local_rows]
    else:
        local_rows = local_db.execute(text(local_sql), params).fetchall()
        local_results = [{
            "id": r[0], "master_product_id": r[1], "sku": r[2], "barcode": r[3],
            "product_name": r[4], "brand": r[5], "category": r[6],
            "current_stock": float(r[7] or 0), "reorder_level": float(r[8] or 0),
            "selling_price": float(r[9] or 0), "purchase_price": float(r[10] or 0),
            "mrp": float(r[11]) if r[11] is not None else None, "status": r[12], "is_local": True,
        } for r in local_rows]

    # Keep track of master IDs already imported locally
    imported_master_ids = {str(row["master_product_id"]) for row in local_results if row["master_product_id"]}

    # 2. Search/list the per-type read-only master database.
    master_sql = """
        SELECT id, sku, barcode, product_name, brand, category, subcategory, description
        FROM catalog.products
        WHERE is_active = true
    """
    m_params: Dict[str, Any] = {"limit": limit}
    if query_term:
        master_sql += " AND (product_name ILIKE :q ESCAPE '\\' OR sku ILIKE :q ESCAPE '\\' OR barcode ILIKE :q ESCAPE '\\' OR brand ILIKE :q ESCAPE '\\')"
        m_params["q"] = query_term
    if category:
        master_sql += " AND category ILIKE :cat ESCAPE '\\'"
        m_params["cat"] = f"%{_escape_like(category.strip())}%"
    master_sql += " ORDER BY sku ASC LIMIT :limit"

    master_catalog_available = True
    try:
        master_rows = master_db.execute(text(master_sql), m_params).fetchall()
    except Exception as exc:
        logger.warning("Master catalog search failed for query %r: %s", q, exc, exc_info=True)
        try:
            master_db.rollback()
        except Exception:
            pass
        master_rows = []
        master_catalog_available = False
    master_results = []

    for r in master_rows:
        m_id_str = str(r[0])
        # If already in this business catalog, mark as imported.
        is_imported = m_id_str in imported_master_ids
        master_results.append({
            "master_id": m_id_str,
            "sku": r[1],
            "barcode": r[2],
            "product_name": r[3],
            "brand": r[4],
            "category": r[5],
            "subcategory": r[6],
            "description": r[7],
            "already_imported": is_imported,
            "is_local": False
        })

    return {
        "query": q,
        "business_type": getattr(user, "business_type_val", "unknown"),
        "local_count": len(local_results),
        "master_count": len(master_results),
        "master_catalog_available": master_catalog_available,
        "local_products": local_results,
        "master_products": master_results
    }


@router.post("/import", status_code=201)
@limiter.limit("15/minute")
def import_master_product(
    request: Request,
    body: ImportProductInput,
    user: User = Depends(require_permission("inventory.create")),
    local_db: Session = Depends(get_catalog_business_db),
    master_db: Session = Depends(get_master_db),
):
    """
    Import a single master product into the tenant-scoped business catalog.
    Does NOT copy the whole catalog - only imports the specific required product.
    Store sets its own store selling price, purchase price, initial stock, and supplier.
    """
    # 1. Fetch from Master DB without casting id::text
    raw_master_id = body.master_product_id.strip()
    if raw_master_id.isdigit():
        lookup_sql = """
            SELECT id, sku, barcode, product_name, brand, category, subcategory, description
            FROM catalog.products
            WHERE id = :num_id OR sku = :sku
        """
        lookup_params: Dict[str, Any] = {"num_id": int(raw_master_id), "sku": raw_master_id}
    else:
        parsed_uuid: Optional[str] = None
        try:
            parsed_uuid = str(uuid.UUID(raw_master_id))
        except ValueError:
            parsed_uuid = None
        if parsed_uuid is not None:
            lookup_sql = """
                SELECT id, sku, barcode, product_name, brand, category, subcategory, description
                FROM catalog.products
                WHERE id = :uuid_id OR sku = :sku
            """
            lookup_params = {"uuid_id": parsed_uuid, "sku": raw_master_id}
        else:
            lookup_sql = """
                SELECT id, sku, barcode, product_name, brand, category, subcategory, description
                FROM catalog.products
                WHERE sku = :sku
            """
            lookup_params = {"sku": raw_master_id}
    try:
        m_row = master_db.execute(text(lookup_sql), lookup_params).fetchone()
    except Exception as exc:
        raise HTTPException(503, "The master catalog database is unavailable.") from exc

    if not m_row:
        raise HTTPException(404, "Product not found in the master catalog.")

    m_id, m_sku, m_barcode, m_name, m_brand, m_cat, m_subcat, m_desc = m_row

    if is_single_database_mode():
        business_id = local_db.info.get("business_id")
        if business_id is None:
            raise HTTPException(403, "Catalog import requires an active business workspace.")
        sku_value = str(m_sku or f"MASTER-{m_id}")[:50]
        duplicate = local_db.scalar(select(Product.id).where(
            or_(Product.master_product_id == str(m_id), Product.sku == sku_value)
        ).limit(1))
        if duplicate:
            raise HTTPException(409, "This master product or SKU is already in your business catalog.")
        try:
            stock_dec = Decimal(str(body.initial_stock))
            if not stock_dec.is_finite() or stock_dec < 0 or stock_dec != stock_dec.to_integral_value():
                raise HTTPException(422, "Initial stock must be a non-negative whole number in the current inventory schema.")
            expiry_date = date.fromisoformat(body.expiry_date) if body.expiry_date else None
            mrp_value = Decimal(str(body.mrp if body.mrp is not None else round(body.selling_price * 1.05, 2)))
            cost_value = Decimal(str(body.purchase_price))
            selling_value = Decimal(str(body.selling_price))
        except (ValueError, InvalidOperation) as exc:
            raise HTTPException(422, "Catalog import contains an invalid date or price.") from exc

        category_name = str(m_cat or "General")[:100]
        category = local_db.scalar(select(Category).where(Category.name == category_name).limit(1))
        if category is None:
            category = Category(business_id=business_id, name=category_name)
            local_db.add(category)
            local_db.flush()
        supplier_id = _parse_optional_supplier_id(local_db, body.supplier_id)
        supplier = None
        if supplier_id is not None:
            supplier = local_db.scalar(select(Supplier).where(Supplier.id == supplier_id).limit(1))
            if supplier is None:
                raise HTTPException(422, "Selected supplier is not available in this business workspace.")
        else:
            supplier = local_db.scalar(select(Supplier).where(Supplier.name == "Default Supplier").limit(1))
            if supplier is None:
                supplier = Supplier(business_id=business_id, name="Default Supplier")
                local_db.add(supplier)
                local_db.flush()

        product = Product(
            business_id=business_id, master_product_id=str(m_id)[:100], sku=sku_value,
            barcode=str(m_barcode)[:100] if m_barcode else None, name=str(m_name or sku_value)[:180],
            brand=str(m_brand)[:120] if m_brand else None,
            subcategory=str(m_subcat)[:120] if m_subcat else None,
            description=str(m_desc) if m_desc else None, category_id=category.id, unit="unit", price=selling_value,
            purchase_price=cost_value, mrp=mrp_value, supplier_id=supplier.id,
            current_stock=int(stock_dec), minimum_stock=5, maximum_stock=500,
            reorder_point=int(body.reorder_level), status="active",
        )
        local_db.add(product)
        local_db.flush()
        if stock_dec > 0:
            lot = body.batch_number or f"LOT-IMP-{uuid.uuid4().hex[:6].upper()}"
            local_db.add(InventoryBatch(
                business_id=business_id, product_id=product.id, lot_number=lot[:80],
                quantity=int(stock_dec), received_date=business_today(), expiry_date=expiry_date,
            ))
            local_db.add(InventoryTransaction(
                business_id=business_id, product_id=product.id, quantity_delta=int(stock_dec),
                stock_before=0, stock_after=int(stock_dec), transaction_type="purchase",
                source="catalog_import", reference_id=f"IMP-{product.id}",
                note="Initial stock on master product import", user_id=user.id,
            ))
        local_db.add(AuditLog(
            business_id=business_id, user_id=user.id, action="PRODUCT_IMPORTED", entity="products",
            entity_id=str(product.id), payload={"master_id": str(m_id), "product_name": m_name},
        ))
        local_db.commit()
        return {
            "message": f"Successfully imported '{m_name}' to your business catalog.",
            "product_id": product.id, "product_name": product.name, "sku": product.sku,
            "current_stock": int(stock_dec), "selling_price": float(selling_value),
        }

    # Check if already imported
    existing = local_db.execute(
        text("SELECT id, product_name FROM products WHERE master_product_id = :mid OR sku = :sku"),
        {"mid": str(m_id), "sku": m_sku}
    ).fetchone()

    if existing:
        raise HTTPException(409, f"Product '{existing[1]}' is already present in your local inventory (ID: {existing[0]}).")

    mrp_val = body.mrp if body.mrp is not None else round(body.selling_price * 1.05, 2)

    # Specific metadata query from master DB if medical, dairy, etc.
    b_type = getattr(user, "business_type_val", "grocery")
    gen_name, form, strg, mfg, rx = None, None, None, None, False
    exp_req, st_temp, shelf_l = False, None, None

    if b_type == "medical":
        med = master_db.execute(text("""
            SELECT generic_name, dosage_form, strength, manufacturer, prescription_required
            FROM catalog.medical_product_details WHERE product_id::text = :id
        """), {"id": str(m_id)}).fetchone()
        if med:
            gen_name, form, strg, mfg, rx = med[0], med[1], med[2], med[3], bool(med[4])
    elif b_type == "dairy":
        dry = master_db.execute(text("""
            SELECT expiry_required, storage_temperature, shelf_life
            FROM catalog.dairy_product_details WHERE product_id::text = :id
        """), {"id": str(m_id)}).fetchone()
        if dry:
            exp_req, st_temp, shelf_l = bool(dry[0]), dry[1], dry[2]

    supplier_id = _parse_optional_supplier_id(local_db, body.supplier_id)
    expiry_date_val = None
    if body.expiry_date:
        try:
            expiry_date_val = date.fromisoformat(body.expiry_date)
        except ValueError as exc:
            raise HTTPException(422, "Catalog import contains an invalid expiry date.") from exc

    # Insert into local products
    ins = local_db.execute(text("""
        INSERT INTO products (
            master_product_id, sku, barcode, product_name, brand, category, subcategory,
            current_stock, reorder_level, minimum_stock, maximum_stock,
            selling_price, purchase_price, mrp, gst_percentage, supplier_id, status,
            generic_name, dosage_form, strength, manufacturer, prescription_required,
            expiry_required, storage_temperature, shelf_life
        ) VALUES (
            :mid, :sku, :barcode, :name, :brand, :cat, :subcat,
            :stock, :rlevel, 5, 500,
            :sell, :cost, :mrp, 12.0, :sup_id, 'active',
            :gen, :form, :strg, :mfg, :rx,
            :exp_req, :st_temp, :shelf_l
        ) RETURNING id
    """), {
        "mid": str(m_id),
        "sku": m_sku,
        "barcode": m_barcode or f"BAR-{m_sku}",
        "name": m_name,
        "brand": m_brand,
        "cat": m_cat,
        "subcat": m_subcat,
        "stock": body.initial_stock,
        "rlevel": body.reorder_level,
        "sell": body.selling_price,
        "cost": body.purchase_price,
        "mrp": mrp_val,
        "sup_id": supplier_id,
        "gen": gen_name,
        "form": form,
        "strg": strg,
        "mfg": mfg,
        "rx": rx,
        "exp_req": exp_req,
        "st_temp": st_temp,
        "shelf_l": shelf_l
    })
    new_id = ins.fetchone()[0]

    # If initial stock > 0, create batch and transaction
    if body.initial_stock > 0:
        lot = body.batch_number or f"LOT-IMP-{uuid.uuid4().hex[:6].upper()}"
        local_db.execute(text("""
            INSERT INTO inventory_batches (
                product_id, lot_number, quantity, cost_price, manufacturing_date, expiry_date, status
            ) VALUES (
                :pid, :lot, :qty, :cost, CURRENT_DATE, :exp, 'active'
            )
        """), {
            "pid": new_id,
            "lot": lot,
            "qty": body.initial_stock,
            "cost": body.purchase_price,
            "exp": expiry_date_val,
        })

        local_db.execute(text("""
            INSERT INTO inventory_transactions (
                product_id, transaction_type, quantity, previous_stock, new_stock,
                reference_id, performed_by, note
            ) VALUES (
                :pid, 'Purchase', :qty, 0, :qty,
                :ref, :user, 'Initial stock on master product import'
            )
        """), {
            "pid": new_id,
            "qty": body.initial_stock,
            "ref": f"IMP-{new_id}",
            "user": user.email
        })

    # Log in audit log
    local_db.execute(text("""
        INSERT INTO audit_logs (user_id, action, resource, resource_id, metadata)
        VALUES (:user, 'PRODUCT_IMPORTED', 'products', :pid, :meta)
    """), {
        "user": user.id,
        "pid": str(new_id),
        "meta": json.dumps({"master_id": str(m_id), "product_name": m_name})
    })

    local_db.commit()

    return {
        "message": f"Successfully imported '{m_name}' to local inventory.",
        "product_id": new_id,
        "product_name": m_name,
        "sku": m_sku,
        "current_stock": body.initial_stock,
        "selling_price": body.selling_price
    }
