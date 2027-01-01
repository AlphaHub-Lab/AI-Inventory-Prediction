"""Canonical reorder, basket, receiving, PO, CSV, and wholesaler import service.

Shared across both the single-database (shared ORM) router and the dedicated
per-tenant SQL router so validation, CSV schema, status transitions, supplier
grouping, and wholesaler confirmation rules never drift.
"""
from __future__ import annotations

import csv
import io
import logging
import math
import uuid
from ..dates import business_today
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Sequence

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..database_manager import get_master_session
from ..models import (
    Category,
    InventoryBatch,
    InventoryTransaction,
    Product,
    Purchase,
    PurchaseItem,
    PurchaseOrder,
    PurchaseOrderItem,
    ReceiptImport,
    ReceiptImportItem,
    ReorderBasketItem,
    Supplier,
    User,
)
from .receipt_service import (
    compute_file_hash,
    extract_text_from_image,
    extract_text_from_pdf_with_ocr,
    parse_receipt_text_or_vision,
)
from .shared_receipts import (
    confirm_shared_receipt,
    match_shared_products,
    save_shared_receipt,
)
from .store_config import (
    get_store_capability,
    is_low_stock,
    validate_store_item_quantity,
)

logger = logging.getLogger(__name__)

# Canonical status and permission constants
ALLOWED_REORDER_STATUSES: frozenset[str] = frozenset(
    {"pending", "ordered", "partially_received", "received", "cancelled"}
)
ACTIVE_REORDER_STATUSES: tuple[str, ...] = ("pending", "partially_received", "ordered")
OPEN_BASKET_STATUSES: tuple[str, ...] = ("pending", "partially_received")
REORDER_STATUS_DRAFT = "draft"

REORDER_PERMISSION_VIEW = "reorder.view"
REORDER_PERMISSION_CREATE = "reorder.create"
REORDER_PERMISSION_UPDATE = "reorder.update"
ORDER_PERMISSION_CREATE = "orders.create"

DEFAULT_PO_DELIVERY_DAYS = 5
PREVIOUS_PO_DELIVERY_DAYS = 4

BASE_REORDER_CSV_COLUMNS: tuple[str, ...] = (
    "Product Name",
    "Product ID",
    "SKU",
    "Barcode",
    "Requested Quantity",
    "Received Quantity",
    "Remaining Quantity",
    "Unit",
    "Current Stock",
    "Reorder Level",
    "Unit Price (INR)",
    "Estimated Cost (INR)",
    "Supplier",
    "Status",
    "Reason",
    "Notes",
)


# ---------------------------------------------------------------------------
# Pure helpers & validators (shared by both routers)
# ---------------------------------------------------------------------------

def escape_like(term: str) -> str:
    """Escape SQL LIKE wildcard characters using backslash escape char."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def csv_safe(value: Any) -> Any:
    """Neutralize spreadsheet formula injection while preserving numbers."""
    if value is None:
        return ""
    if isinstance(value, (int, float, Decimal)):
        return value
    s = str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def parse_uuid_or_400(value: str | None, field_name: str) -> str | None:
    """Validate and canonicalize an optional UUID string or raise HTTP 400."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return str(uuid.UUID(raw))
    except ValueError as exc:
        raise HTTPException(400, f"Invalid UUID format for '{field_name}'.") from exc


def parse_positive_int_ids(ids: str | None, *, param_name: str = "ids") -> list[int] | None:
    """Parse comma-separated positive integer IDs or raise HTTP 400."""
    if not ids:
        return None
    raw_parts = [part.strip() for part in ids.split(",") if part.strip()]
    if not raw_parts:
        raise HTTPException(400, f"Parameter '{param_name}' must contain comma-separated integer IDs.")
    parsed: list[int] = []
    seen: set[int] = set()
    for part in raw_parts:
        try:
            value = int(part)
        except ValueError as exc:
            raise HTTPException(
                400, f"Invalid reorder item ID '{part}'. Expected comma-separated integers."
            ) from exc
        if value <= 0:
            raise HTTPException(400, f"Reorder item ID must be positive: '{part}'.")
        if value not in seen:
            seen.add(value)
            parsed.append(value)
    return parsed


def validate_reorder_status(raw_status: str, *, error_code: int = 422) -> str:
    """Normalize and validate a reorder status string against ALLOWED_REORDER_STATUSES."""
    normalized = raw_status.strip().lower()
    if normalized not in ALLOWED_REORDER_STATUSES:
        allowed_str = ", ".join(sorted(ALLOWED_REORDER_STATUSES))
        raise HTTPException(error_code, f"Invalid status '{raw_status}'. Allowed: {allowed_str}.")
    return normalized


def _to_decimal(value: Any, label: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise HTTPException(422, f"{label} must be a valid number.") from exc
    if not amount.is_finite():
        raise HTTPException(422, f"{label} must be a finite number.")
    return amount


def validate_positive_quantity(
    value: Any,
    label: str = "Quantity",
    *,
    require_whole: bool = True,
    business_type: str | None = None,
) -> int | float:
    """Validate a positive finite quantity under whole-unit or store rules."""
    amount = _to_decimal(value, label)
    if amount <= 0:
        raise HTTPException(422, f"{label} must be greater than zero.")
    if require_whole:
        if amount != amount.to_integral_value():
            raise HTTPException(
                422,
                f"{label} must be a positive whole number because inventory is stored in units.",
            )
        return int(amount)
    if business_type is not None:
        try:
            return float(validate_store_item_quantity(business_type, float(amount)))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return float(amount)


def validate_non_negative_finite(value: Any, label: str) -> float | None:
    """Validate an optional finite number >= 0, returning None when absent."""
    if value is None or value == "":
        return None
    amount = _to_decimal(value, label)
    if amount < 0:
        raise HTTPException(422, f"{label} cannot be negative.")
    return float(amount)


def merge_reorder_reason(
    *,
    is_low: bool,
    is_expired: bool,
    is_expiring: bool,
    current_stock: int | float,
    reorder_level: int | float,
    unit: str,
    expired_qty: int | float = 0,
    expiring_qty: int | float = 0,
    earliest_expiry: date | str | None = None,
    low_source: str = "auto",
) -> tuple[str, str]:
    """Build a single deduplicated (source, reason) pair for a reorder candidate."""
    if is_expired and is_low:
        source = "expired_and_low"
        reason = (
            f"Low stock ({current_stock}/{reorder_level} {unit}), "
            f"Expired ({expired_qty} {unit})"
        )
    elif is_expired:
        source = "expired_stock"
        if earliest_expiry is not None:
            exp_label = (
                earliest_expiry.isoformat()
                if isinstance(earliest_expiry, date)
                else str(earliest_expiry)
            )
            reason = f"Expired stock: {expired_qty} {unit} expired on {exp_label}"
        else:
            reason = f"Expired stock replacement ({expired_qty} {unit})"
    elif is_low and is_expiring:
        source = "expiring_and_low"
        reason = (
            f"Low stock ({current_stock}/{reorder_level} {unit}), "
            f"Expiring soon ({expiring_qty} {unit})"
        )
    elif is_expiring:
        source = "expiring_soon"
        reason = f"Expiring soon replacement ({expiring_qty} {unit})"
    else:
        source = low_source
        reason = f"Below reorder threshold ({current_stock}/{reorder_level} {unit})"
    return source, reason[:300]


def _format_qty(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(int(value))
    return f"{value.normalize():f}"


def compute_receive_status(
    selected_quantity: int | float | Decimal,
    already_received: int | float | Decimal,
    incoming_quantity: int | float | Decimal,
    *,
    product_name: str = "item",
    reorder_id: int | None = None,
    allow_over_receive: bool = False,
) -> tuple[int | float, str]:
    """Compute cumulative received quantity and resulting reorder status.

    Enforces an over-receive cap by default using exact Decimal arithmetic.
    """
    selected = _to_decimal(selected_quantity, "Selected quantity")
    already = _to_decimal(already_received, "Already received quantity")
    incoming = _to_decimal(incoming_quantity, "Received quantity")
    if incoming <= 0:
        raise HTTPException(422, f"Received quantity for '{product_name}' must be greater than zero.")

    remaining = max(selected - already, Decimal("0"))
    if not allow_over_receive and incoming > remaining:
        rid_suffix = f" on reorder #{reorder_id}" if reorder_id is not None else ""
        raise HTTPException(
            422,
            f"Cannot receive {_format_qty(incoming)} unit(s) for '{product_name}'; "
            f"only {_format_qty(remaining)} unit(s) remain{rid_suffix}.",
        )

    cumulative = already + incoming
    new_status = "received" if cumulative >= selected else "partially_received"
    all_int = (
        isinstance(selected_quantity, int)
        and isinstance(already_received, int)
        and isinstance(incoming_quantity, int)
        and cumulative == cumulative.to_integral_value()
    )
    return (int(cumulative) if all_int else float(cumulative)), new_status


def _read_attr_or_key(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def group_items_by_supplier(
    rows: Sequence[Any],
    *,
    fallback_supplier_id: str | int | None = None,
    strict_supplier_id: str | int | None = None,
    allow_unassigned_fallback: bool = True,
) -> dict[str, list[Any]]:
    """Group reorder rows strictly by supplier, never reassigning Supplier B to A.

    - If a row already has a `supplier_id`, it stays under that supplier.
    - When `strict_supplier_id` is given (single-PO endpoints), a row whose
      `supplier_id` differs raises HTTP 422 instead of silently switching suppliers.
    - When a row has no `supplier_id`, `fallback_supplier_id` is used only when
      `allow_unassigned_fallback=True`; otherwise HTTP 422 is raised.
    """
    strict_str = str(strict_supplier_id).strip() if strict_supplier_id is not None else ""
    fallback_str = str(fallback_supplier_id).strip() if fallback_supplier_id is not None else ""

    grouped: dict[str, list[Any]] = {}
    for row in rows:
        row_id = _read_attr_or_key(row, "id")
        raw_sid = _read_attr_or_key(row, "supplier_id")
        row_sid = str(raw_sid).strip() if raw_sid is not None else ""
        if row_sid:
            if strict_str and row_sid != strict_str:
                label = f"Reorder item #{row_id}" if row_id is not None else "A selected reorder item"
                raise HTTPException(
                    422,
                    f"{label} belongs to supplier '{row_sid}', not '{strict_str}'. "
                    "Create separate purchase orders per supplier.",
                )
            effective_sid = row_sid
        elif allow_unassigned_fallback and fallback_str:
            effective_sid = fallback_str
        else:
            label = f"Reorder item #{row_id}" if row_id is not None else "A selected reorder item"
            raise HTTPException(422, f"{label} must have an assigned supplier.")
        grouped.setdefault(effective_sid, []).append(row)
    return grouped


def _real_price_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed < 0:
        return None
    return parsed


def _normalize_candidates(raw_candidates: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_candidates, list):
        return []
    normalized: list[dict[str, Any]] = []
    for cand in raw_candidates:
        if not isinstance(cand, dict):
            continue
        pid = cand.get("product_id") if cand.get("product_id") is not None else cand.get("id")
        pname = cand.get("product_name") or cand.get("name")
        if pid is None or not pname:
            continue
        entry = dict(cand)
        entry["product_id"] = pid
        entry["product_name"] = pname
        normalized.append(entry)
    return normalized


def normalize_wholesaler_upload_items(
    items_or_persisted_rows: Sequence[Any],
    match_infos: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Normalize wholesaler upload items with real candidates and real prices.

    Never fabricates hardcoded fallback prices (e.g. ₹1 / ₹0.01) or synthetic
    candidates. Supports both:
      - shared mode: `(persisted_db_rows, match_infos)`
      - dedicated mode: `(matched_item_dicts,)`
    """
    normalized: list[dict[str, Any]] = []
    if match_infos is not None:
        for row_obj, match_info in zip(items_or_persisted_rows, match_infos):
            review_status = match_info.get("review_status")
            status_val = (
                "duplicate" if review_status == "duplicate"
                else "invalid" if review_status == "invalid"
                else "matched" if match_info.get("matched_product_id") and review_status == "matched"
                else "needs_review" if review_status == "needs_review"
                else "not_found"
            )
            expiry = getattr(row_obj, "expiry_date", None)
            expiry_str = expiry.isoformat() if hasattr(expiry, "isoformat") else (str(expiry) if expiry else None)
            normalized.append({
                "id": row_obj.id,
                "raw_product_name": row_obj.raw_product_name,
                "matched_product_id": row_obj.matched_product_id,
                "matched_product_name": match_info.get("matched_product_name"),
                "quantity": float(row_obj.quantity or 0),
                "unit": row_obj.unit or "unit",
                "barcode": row_obj.barcode,
                "serial_number": row_obj.serial_number,
                "batch_number": row_obj.batch_number,
                "expiry_date": expiry_str,
                "purchase_price": _real_price_or_none(row_obj.purchase_price),
                "mrp": _real_price_or_none(row_obj.mrp),
                "size": row_obj.size,
                "color": row_obj.color,
                "confidence_score": float(row_obj.confidence_score or 0),
                "status": status_val,
                "error_message": row_obj.error_message,
                "candidates": _normalize_candidates(match_info.get("candidates")),
            })
        return normalized

    for item in items_or_persisted_rows:
        entry = dict(item)
        entry["purchase_price"] = _real_price_or_none(entry.get("purchase_price"))
        entry["mrp"] = _real_price_or_none(entry.get("mrp"))
        entry["candidates"] = _normalize_candidates(entry.get("candidates"))
        normalized.append(entry)
    return normalized


def summarize_wholesaler_items(items: Sequence[dict[str, Any]]) -> dict[str, int]:
    """Compute consistent preview counts for wholesaler upload responses."""
    matched = sum(1 for i in items if i.get("status") == "matched")
    return {
        "total_rows": len(items),
        "matched": matched,
        "needs_review": sum(1 for i in items if i.get("status") == "needs_review"),
        "not_found": sum(1 for i in items if i.get("status") == "not_found"),
        "invalid": sum(1 for i in items if i.get("status") == "invalid"),
        "duplicates": sum(1 for i in items if i.get("status") == "duplicate"),
        "ready_to_add": matched,
    }


def check_wholesaler_duplicate_guard(
    *,
    existing_import_id: Any = None,
    existing_invoice_id: Any = None,
    supplier_name: str = "",
    invoice_number: str = "",
) -> None:
    """Reject replayed wholesaler delivery files (file_hash) or invoices with HTTP 409."""
    if existing_import_id is not None:
        raise HTTPException(409, "This delivery file has already been imported into stock.")
    if existing_invoice_id is not None:
        raise HTTPException(
            409,
            f"Invoice '{invoice_number}' from '{supplier_name}' has already been imported.",
        )


def validate_wholesaler_confirm_rows(
    rows: Sequence[dict[str, Any]],
    *,
    staged_rows: Sequence[Any] | None = None,
    import_id: int | None = None,
    lookup_product: Callable[[int], Any] | None = None,
    require_whole_quantity: bool = True,
    business_type: str | None = None,
    allow_mrp_as_selling: bool = False,
) -> list[dict[str, Any]]:
    """Validate wholesaler confirmation rows for matched-subset and new items.

    - Supports matched-subset confirmation keyed by persisted DB line `id`
      (rejecting unknown IDs or duplicate line IDs in the same request).
    - Requires finite positive quantities and non-negative finite prices.
    - Requires verified real unit cost (> 0) for every line; for new products,
      also requires a verified real selling price (> 0) (or positive MRP only
      when `allow_mrp_as_selling=True`).
    """
    if not rows:
        raise HTTPException(422, "No wholesaler items provided.")

    staged_by_id: dict[int, Any] = {}
    available_unmatched: list[Any] = []
    seen_staged_ids: set[int] = set()
    if staged_rows is not None:
        staged_by_id = {int(r.id): r for r in staged_rows}
        available_unmatched = list(staged_rows)

    prepared: list[dict[str, Any]] = []
    for row in rows:
        item_label = (
            row.get("product_name")
            or row.get("raw_product_name")
            or "item"
        )
        staged_row: Any = None
        if staged_rows is not None:
            raw_line_id = row.get("id")
            if raw_line_id is not None:
                try:
                    line_id = int(raw_line_id)
                except (TypeError, ValueError) as exc:
                    raise HTTPException(422, f"Invalid delivery item id '{raw_line_id}'.") from exc
                staged_row = staged_by_id.get(line_id)
                if staged_row is None:
                    import_suffix = f" import #{import_id}" if import_id is not None else " this import"
                    raise HTTPException(
                        422,
                        f"Delivery item id {line_id} does not belong to{import_suffix}.",
                    )
                if line_id in seen_staged_ids:
                    raise HTTPException(
                        422,
                        f"Duplicate delivery item id {line_id} in confirmation payload.",
                    )
                seen_staged_ids.add(line_id)
                if staged_row in available_unmatched:
                    available_unmatched.remove(staged_row)
            else:
                raw_name_key = str(
                    row.get("raw_product_name") or row.get("product_name") or ""
                ).strip().casefold()
                pid_hint = (
                    row.get("product_id")
                    if row.get("product_id") is not None
                    else row.get("matched_product_id")
                )
                for cand in available_unmatched:
                    cand_pid = getattr(cand, "matched_product_id", None)
                    cand_name = str(getattr(cand, "raw_product_name", "") or "").strip().casefold()
                    if (pid_hint is not None and cand_pid == int(pid_hint)) or (
                        raw_name_key and cand_name == raw_name_key
                    ):
                        staged_row = cand
                        seen_staged_ids.add(int(cand.id))
                        available_unmatched.remove(cand)
                        break

        qty = validate_positive_quantity(
            row.get("quantity"),
            f"Quantity for '{item_label}'",
            require_whole=require_whole_quantity,
            business_type=business_type,
        )
        provided_cost = validate_non_negative_finite(
            row.get("purchase_price"), f"Purchase price for '{item_label}'"
        )
        provided_selling = validate_non_negative_finite(
            row.get("selling_price"), f"Selling price for '{item_label}'"
        )
        mrp = validate_non_negative_finite(row.get("mrp"), f"MRP for '{item_label}'")
        gst_pct = validate_non_negative_finite(
            row.get("gst_percentage"), f"GST percentage for '{item_label}'"
        )

        matched_product_id = (
            row.get("product_id")
            if row.get("product_id") is not None
            else row.get("matched_product_id")
        )
        if matched_product_id is None and staged_row is not None:
            matched_product_id = getattr(staged_row, "matched_product_id", None)

        if matched_product_id is not None:
            try:
                matched_pid = int(matched_product_id)
            except (TypeError, ValueError) as exc:
                raise HTTPException(422, f"Invalid matched product id '{matched_product_id}'.") from exc
            product_info = lookup_product(matched_pid) if lookup_product is not None else None
            if lookup_product is not None and product_info is None:
                raise HTTPException(
                    422,
                    f"Matched product {matched_pid} was not found in this business catalog.",
                )
            prod_cost = (
                _read_attr_or_key(product_info, "purchase_price")
                if product_info is not None
                else None
            )
            prod_selling = (
                _read_attr_or_key(product_info, "price")
                if product_info is not None
                else None
            )
            if prod_selling is None and product_info is not None:
                prod_selling = _read_attr_or_key(product_info, "selling_price")
            prod_name = (
                _read_attr_or_key(product_info, "name")
                or _read_attr_or_key(product_info, "product_name")
                or item_label
            )

            effective_cost = (
                provided_cost
                if provided_cost is not None and provided_cost > 0
                else float(prod_cost)
                if prod_cost is not None and float(prod_cost) > 0
                else None
            )
            if effective_cost is None:
                raise HTTPException(
                    422,
                    f"Enter a verified unit cost greater than zero for '{prod_name}'.",
                )
            effective_selling = (
                float(prod_selling)
                if prod_selling is not None and float(prod_selling) > 0
                else (provided_selling if provided_selling is not None and provided_selling > 0 else None)
            )
        else:
            matched_pid = None
            new_label = row.get("product_name") or row.get("raw_product_name") or "new item"
            if provided_cost is None or provided_cost <= 0:
                raise HTTPException(
                    422,
                    f"Enter a verified unit cost greater than zero for '{new_label}'.",
                )
            effective_selling = provided_selling if (provided_selling is not None and provided_selling > 0) else None
            if effective_selling is None and allow_mrp_as_selling and mrp is not None and mrp > 0:
                effective_selling = mrp
            if effective_selling is None or effective_selling <= 0:
                raise HTTPException(
                    422,
                    f"Enter a verified selling price greater than zero for '{new_label}'.",
                )
            effective_cost = provided_cost

        staged_name = getattr(staged_row, "raw_product_name", "") if staged_row is not None else ""
        staged_unit = getattr(staged_row, "unit", None) if staged_row is not None else None
        master_pid = row.get("master_product_id") or (
            getattr(staged_row, "master_product_id", None) if staged_row is not None else None
        )
        prepared.append({
            "id": int(staged_row.id) if staged_row is not None else None,
            "raw_product_name": row.get("product_name") or row.get("raw_product_name") or staged_name,
            "product_name": row.get("product_name") or row.get("raw_product_name") or staged_name,
            "matched_product_id": matched_pid,
            "product_id": matched_pid,
            "master_product_id": master_pid,
            "quantity": qty,
            "unit": row.get("unit") or staged_unit or "unit",
            "purchase_price": effective_cost,
            "selling_price": effective_selling,
            "mrp": mrp,
            "gst_percentage": gst_pct,
            "barcode": row.get("barcode"),
            "serial_number": row.get("serial_number"),
            "batch_number": row.get("batch_number"),
            "expiry_date": row.get("expiry_date"),
            "size": row.get("size"),
            "color": row.get("color"),
            "style": row.get("style"),
            "variant_name": row.get("variant_name"),
        })

    return prepared


def format_reorder_csv_rows(
    rows: Sequence[dict[str, Any]],
    *,
    capability: dict[str, Any],
    business_type: str,
) -> tuple[str, str]:
    """Format reorder rows into a BOM-prefixed, formula-safe canonical CSV."""
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)

    features = capability.get("features") or {}
    is_clothing = bool(features.get("variants", False)) or business_type == "clothing"
    has_batch = bool(features.get("batch", False))
    has_expiry = bool(features.get("expiry", False))
    has_pack_size = bool(features.get("pack_size", False))

    header = list(BASE_REORDER_CSV_COLUMNS)
    if is_clothing:
        header.extend(["Size", "Color", "Style", "Variant Name"])
    if has_batch:
        header.append("Batch Number")
    if has_expiry:
        header.append("Expiry Date")
    if has_pack_size:
        header.append("Pack Size")
    writer.writerow(header)

    for row in rows:
        raw_barcode = str(row.get("barcode") or "").strip()
        formatted_barcode = f"'{raw_barcode}" if raw_barcode else ""
        req_qty = float(row.get("selected_quantity") or 0)
        recv_qty = float(row.get("received_quantity") or 0)
        rem_qty = float(
            row["remaining_quantity"]
            if row.get("remaining_quantity") is not None
            else max(req_qty - recv_qty, 0.0)
        )
        price = float(row.get("purchase_price") or 0)
        est_cost = float(
            row["estimated_cost"]
            if row.get("estimated_cost") is not None
            else round(rem_qty * price, 2)
        )

        record: list[Any] = [
            csv_safe(row.get("product_name") or ""),
            row.get("product_id") or 0,
            csv_safe(row.get("sku") or ""),
            formatted_barcode,
            req_qty,
            recv_qty,
            rem_qty,
            csv_safe(row.get("unit") or "unit"),
            float(row.get("current_stock") or 0),
            float(row.get("reorder_level") or 0),
            price,
            est_cost,
            csv_safe(row.get("supplier_name") or "Unassigned"),
            csv_safe(row.get("status") or "pending"),
            csv_safe(row.get("reason") or ""),
            csv_safe(row.get("notes") or ""),
        ]
        if is_clothing:
            record.extend([
                csv_safe(row.get("size") or ""),
                csv_safe(row.get("color") or ""),
                csv_safe(row.get("style") or ""),
                csv_safe(row.get("variant_name") or ""),
            ])
        if has_batch:
            record.append(csv_safe(row.get("batch_number") or ""))
        if has_expiry:
            record.append(csv_safe(row.get("expiry_date") or ""))
        if has_pack_size:
            record.append(csv_safe(row.get("pack_size") or ""))
        writer.writerow(record)

    return output.getvalue(), f"reorder-stock-{business_today().isoformat()}.csv"


# ---------------------------------------------------------------------------
# Shared-schema SQLAlchemy workflow (used by shared_reorders_router.py)
# ---------------------------------------------------------------------------

def set_tenant_context(db: Session, user: User) -> str:
    """Bind the authenticated business_id onto the SQLAlchemy session."""
    if user.role == "admin" or user.business_id is None:
        raise HTTPException(403, "Select a business workspace before using reorders.")
    db.info["business_id"] = user.business_id
    db.info["auth_email"] = user.email
    return str(user.business_id)


def open_master_db_safe(business_type: str) -> Session | None:
    """Open the optional read-only master catalog session, degrading gracefully."""
    try:
        return get_master_session(business_type)
    except Exception as exc:
        logger.warning(
            "Master catalog DB unavailable for business_type=%s (%s); continuing with local catalog only.",
            business_type,
            type(exc).__name__,
        )
        return None


def _shared_capability(business_type: str) -> dict[str, Any]:
    capability = get_store_capability(business_type)
    # The shared stock ledger stores integer units; do not advertise fractional
    # receiving until the product and movement schema supports decimal stock.
    capability["allow_decimals"] = False
    capability["quantity_step"] = 1
    return capability


def build_shared_receiving_history(
    db: Session,
    *,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    stmt = (
        select(InventoryTransaction, Product, User.email)
        .join(Product, Product.id == InventoryTransaction.product_id)
        .outerjoin(User, User.id == InventoryTransaction.user_id)
        .where(InventoryTransaction.transaction_type.in_(["purchase", "receipt", "REORDER_RECEIVED"]))
    )
    if q and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        stmt = stmt.where(
            or_(
                Product.name.ilike(pattern, escape="\\"),
                Product.sku.ilike(pattern, escape="\\"),
                Product.barcode.ilike(pattern, escape="\\"),
                InventoryTransaction.reference_id.ilike(pattern, escape="\\"),
            )
        )
    txns = db.execute(
        stmt.order_by(InventoryTransaction.created_at.desc()).limit(limit).offset(offset)
    ).all()
    product_ids = {t.product_id for t, _, _ in txns if t.product_id is not None}
    lot_numbers = {t.reference_id for t, _, _ in txns if t.reference_id}
    expiry_map: dict[tuple[int, str], str] = {}
    if product_ids and lot_numbers:
        batches = db.scalars(
            select(InventoryBatch).where(
                InventoryBatch.product_id.in_(product_ids),
                InventoryBatch.lot_number.in_(lot_numbers),
                InventoryBatch.expiry_date.is_not(None),
            )
        ).all()
        for batch in batches:
            key = (batch.product_id, batch.lot_number)
            iso = batch.expiry_date.isoformat()
            prev = expiry_map.get(key)
            if prev is None or iso < prev:
                expiry_map[key] = iso
    return [
        {
            "id": offset + i,
            "product_id": t.product_id,
            "product_name": product.name,
            "sku": product.sku,
            "barcode": product.barcode,
            "previous_stock": t.stock_before or 0,
            "received_quantity": t.quantity_delta,
            "new_stock": t.stock_after or 0,
            "unit": product.unit or "unit",
            "lot_number": t.reference_id,
            "expiry_date": expiry_map.get((t.product_id, t.reference_id)) if t.reference_id else None,
            "performed_by": actor_email or "System",
            "transaction_id": str(t.id),
            "note": t.note,
            "received_at": t.created_at.isoformat() if t.created_at else None,
            "source": t.source,
        }
        for i, (t, product, actor_email) in enumerate(txns, 1)
    ]


def serialize_shared_product_row(
    product: Product,
    supplier: Supplier | None = None,
    **extra: Any,
) -> dict[str, Any]:
    supplier = supplier or product.supplier
    stock, point = int(product.current_stock or 0), int(product.reorder_point or 0)
    suggested = max(point * 2 - stock, 1)
    return {
        "product_id": product.id,
        "sku": product.sku,
        "barcode": product.barcode,
        "product_name": product.name,
        "brand": product.brand,
        "category": product.category.name if product.category else None,
        "current_stock": stock,
        "reorder_level": point,
        "target_stock": product.maximum_stock,
        "purchase_price": float(product.purchase_price or 0),
        "selling_price": float(product.price or 0),
        "supplier_id": str(supplier.id) if supplier else None,
        "supplier_name": supplier.name if supplier else "Unassigned",
        "unit": product.unit or "unit",
        "pack_size": product.pack_size,
        "size": product.size,
        "color": product.color,
        "style": product.style,
        "variant_name": product.variant_name,
        "suggested_quantity": suggested,
        **extra,
    }


def serialize_shared_basket_row(row: ReorderBasketItem) -> dict[str, Any]:
    stock = int(row.product.current_stock or 0) if row.product else 0
    remaining = max(row.selected_quantity - row.received_quantity, 0)
    return {
        "id": row.id,
        "product_id": row.product_id or 0,
        "product_name": row.product_name,
        "sku": row.sku or "",
        "barcode": row.barcode,
        "supplier_id": str(row.supplier_id) if row.supplier_id else None,
        "supplier_name": row.supplier.name if row.supplier else "Unassigned",
        "current_stock": stock,
        "reorder_level": int(row.product.reorder_point or 0) if row.product else 0,
        "target_stock": int(row.product.maximum_stock or 0) if row.product else 0,
        "suggested_quantity": row.suggested_quantity,
        "selected_quantity": row.selected_quantity,
        "received_quantity": row.received_quantity,
        "remaining_quantity": remaining,
        "status": row.status,
        "purchase_price": float(row.purchase_price or 0),
        "estimated_cost": float(row.purchase_price or 0) * remaining,
        "source": row.source,
        "reason": row.reason,
        "notes": row.notes,
        "unit": row.unit,
        "expiry_date": row.product.expiry_date.isoformat() if row.product and row.product.expiry_date else None,
        "size": row.product.size if row.product else None,
        "color": row.product.color if row.product else None,
        "style": row.product.style if row.product else None,
        "variant_name": row.product.variant_name if row.product else None,
    }


def list_active_shared_baskets(db: Session) -> list[ReorderBasketItem]:
    return (
        db.scalars(
            select(ReorderBasketItem)
            .options(joinedload(ReorderBasketItem.product), joinedload(ReorderBasketItem.supplier))
            .where(ReorderBasketItem.status.in_(ACTIVE_REORDER_STATUSES))
            .order_by(ReorderBasketItem.created_at.desc())
        )
        .unique()
        .all()
    )


def search_shared_catalog(db: Session, *, q: str, limit: int = 30) -> list[dict[str, Any]]:
    term = f"%{escape_like(q.strip())}%"
    rows = (
        db.scalars(
            select(Product)
            .options(joinedload(Product.category), joinedload(Product.supplier))
            .where(
                Product.status == "active",
                or_(
                    Product.name.ilike(term, escape="\\"),
                    Product.sku.ilike(term, escape="\\"),
                    Product.barcode.ilike(term, escape="\\"),
                    Product.size.ilike(term, escape="\\"),
                    Product.color.ilike(term, escape="\\"),
                    Product.variant_name.ilike(term, escape="\\"),
                ),
            )
            .order_by(Product.name)
            .limit(limit)
        )
        .unique()
        .all()
    )
    return [serialize_shared_product_row(p) for p in rows]


def build_shared_overview(db: Session, user: User) -> dict[str, Any]:
    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    capability = _shared_capability(business_type)
    products = (
        db.scalars(
            select(Product)
            .options(joinedload(Product.category), joinedload(Product.supplier))
            .where(Product.status == "active")
        )
        .unique()
        .all()
    )
    low = [
        serialize_shared_product_row(p)
        for p in products
        if is_low_stock(p.current_stock, p.reorder_point, bool(p.is_weight_based))
    ]
    today = business_today()
    expired: list[dict[str, Any]] = []
    expiring: list[dict[str, Any]] = []
    if capability["features"].get("expiry", False):
        warn_days = capability.get("expiry_warning_days", 7)
        expiry_cutoff = today + timedelta(days=max(warn_days, 0))
        batches = (
            db.scalars(
                select(InventoryBatch)
                .where(
                    InventoryBatch.quantity > 0,
                    InventoryBatch.expiry_date.is_not(None),
                    InventoryBatch.expiry_date <= expiry_cutoff,
                )
            )
            .all()
        )
        expired_by_product: dict[int, list[InventoryBatch]] = {}
        expiring_by_product: dict[int, list[InventoryBatch]] = {}
        for batch in batches:
            if batch.expiry_date <= today:
                expired_by_product.setdefault(batch.product_id, []).append(batch)
            elif warn_days > 0:
                expiring_by_product.setdefault(batch.product_id, []).append(batch)
        products_by_id = {p.id: p for p in products}
        for product_id, rows in expired_by_product.items():
            product = products_by_id.get(product_id)
            if product:
                expired.append(
                    serialize_shared_product_row(
                        product,
                        expired_quantity=sum(r.quantity for r in rows),
                        earliest_expiry=min(r.expiry_date for r in rows).isoformat(),
                        expired_batches_count=len(rows),
                    )
                )
        for product_id, rows in expiring_by_product.items():
            product = products_by_id.get(product_id)
            if product:
                expiring.append(
                    serialize_shared_product_row(
                        product,
                        expiring_quantity=sum(r.quantity for r in rows),
                        earliest_expiry=min(r.expiry_date for r in rows).isoformat(),
                    )
                )

    basket_rows = list_active_shared_baskets(db)
    pending = [serialize_shared_basket_row(r) for r in basket_rows if r.status in OPEN_BASKET_STATUSES]

    # Aggregate the complete history in SQL; a fixed global limit can hide
    # older products and makes the average equal to the last purchase.
    purchase_stats = (
        db.execute(
            select(
                PurchaseItem.product_id,
                func.count(PurchaseItem.id),
                func.avg(PurchaseItem.quantity),
                func.max(PurchaseItem.id),
            ).group_by(PurchaseItem.product_id)
        ).all()
    )
    counts = {product_id: count for product_id, count, _, _ in purchase_stats}
    averages = {product_id: float(average or 0) for product_id, _, average, _ in purchase_stats}
    latest_ids = [latest_id for _, _, _, latest_id in purchase_stats if latest_id is not None]
    last = {}
    for offset in range(0, len(latest_ids), 500):
        items = db.scalars(
            select(PurchaseItem)
            .options(joinedload(PurchaseItem.purchase))
            .where(PurchaseItem.id.in_(latest_ids[offset:offset + 500]))
        ).all()
        last.update({item.product_id: item for item in items})

    previously, frequently, recently = [], [], []
    for product in products:
        item = last.get(product.id)
        if not item:
            continue
        row = serialize_shared_product_row(
            product,
            order_count=counts[product.id],
            last_order_quantity=float(item.quantity),
            last_order_date=item.purchase.purchase_date.isoformat() if item.purchase else None,
            purchase_id=item.purchase_id,
            average_order_quantity=averages[product.id],
            average_quantity=averages[product.id],
        )
        previously.append(row)
        if counts[product.id] >= 3:
            frequently.append(row)
        if item.purchase and item.purchase.purchase_date >= today - timedelta(days=90):
            recently.append(row)

    suggested = [
        {
            **row,
            "reason": (
                f"Low stock ({row['current_stock']}/{row['reorder_level']} {row.get('unit') or 'unit'})"
                if row.get("reorder_level", 0) > 0 and row.get("current_stock", 0) <= row.get("reorder_level", 0)
                else "Based on recent stock & order history"
            ),
        }
        for row in low
        if row["product_id"] not in {r.product_id for r in basket_rows}
    ]
    orders = (
        db.scalars(
            select(PurchaseOrder)
            .options(joinedload(PurchaseOrder.items), joinedload(PurchaseOrder.supplier))
            .order_by(PurchaseOrder.created_at.desc())
            .limit(100)
        )
        .unique()
        .all()
    )
    completed = [
        {
            "id": str(po.id),
            "po_number": f"PO-{str(po.id)[:8].upper()}",
            "supplier_id": str(po.supplier_id),
            "supplier_name": po.supplier.name if po.supplier else "Supplier",
            "status": po.status,
            "total_amount": sum(float(line.unit_price or 0) * line.quantity for line in po.items),
            "created_at": po.created_at.isoformat() if po.created_at else "",
            "expected_delivery": po.expected_delivery.isoformat() if po.expected_delivery else None,
            "item_count": len(po.items),
        }
        for po in orders
    ]
    history = build_shared_receiving_history(db, limit=100, offset=0)
    return {
        "business_type": business_type,
        "store_capability": capability,
        "summary": {
            "total_reorders": len(pending),
            "low_stock_count": len(low),
            "expired_count": len(expired),
            "expiring_soon_count": len(expiring),
            "manual_reorders_count": sum(r["source"] == "manual" for r in pending),
            "partially_received_count": sum(r["status"] == "partially_received" for r in pending),
        },
        "low_stock": low,
        "expired_stock": expired,
        "expiring_soon_stock": expiring,
        "previously_ordered": previously,
        "frequently_ordered": frequently,
        "recently_ordered": recently,
        "suggested_reorders": suggested,
        "pending_reorders": pending,
        "completed_reorders": completed,
        "receiving_history": history,
    }


def build_shared_history(
    db: Session,
    *,
    q: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    include_reorders: bool = True,
    include_receipts: bool = True,
) -> dict[str, Any]:
    conditions = []
    if status:
        conditions.append(ReorderBasketItem.status == validate_reorder_status(status, error_code=400))
    if q and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        conditions.append(
            or_(
                ReorderBasketItem.product_name.ilike(pattern, escape="\\"),
                ReorderBasketItem.sku.ilike(pattern, escape="\\"),
                ReorderBasketItem.barcode.ilike(pattern, escape="\\"),
            )
        )
    rows = (
        db.scalars(
            select(ReorderBasketItem)
            .options(joinedload(ReorderBasketItem.product), joinedload(ReorderBasketItem.supplier))
            .where(*conditions)
            .order_by(ReorderBasketItem.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        .unique()
        .all()
    ) if include_reorders else []
    reorders = [
        {
            **serialize_shared_basket_row(row),
            "requested_quantity": row.selected_quantity,
            "remaining_quantity": max(row.selected_quantity - row.received_quantity, 0),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]
    receiving_rows = build_shared_receiving_history(db, q=q, limit=limit, offset=offset) if include_receipts else []
    return {
        "reorders": reorders,
        "receiving_history": receiving_rows,
        "limit": limit,
        "offset": offset,
    }


def sync_shared_reorder_basket(db: Session, user: User, business_id: str) -> dict[str, Any]:
    existing = {
        r.product_id
        for r in db.scalars(
            select(ReorderBasketItem).where(ReorderBasketItem.status.in_(ACTIVE_REORDER_STATUSES))
        ).all()
    }
    active_products = db.scalars(select(Product).where(Product.status == "active")).all()
    low_map = {
        p.id: p
        for p in active_products
        if is_low_stock(p.current_stock, p.reorder_point, bool(p.is_weight_based))
    }
    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    capability = get_store_capability(business_type)
    supports_expiry = bool(capability["features"].get("expiry", False))
    expiry_by_product: dict[int, int] = {}
    expired_qty_by_product: dict[int, int] = {}
    expiring_qty_by_product: dict[int, int] = {}
    if supports_expiry:
        today = business_today()
        warn_days = capability.get("expiry_warning_days", 7)
        warning_date = today + timedelta(days=warn_days)
        expiring_batches = db.scalars(
            select(InventoryBatch).where(
                InventoryBatch.quantity > 0,
                InventoryBatch.expiry_date.is_not(None),
                InventoryBatch.expiry_date <= warning_date,
            )
        ).all()
        for batch in expiring_batches:
            expiry_by_product[batch.product_id] = expiry_by_product.get(batch.product_id, 0) + batch.quantity
            if batch.expiry_date and batch.expiry_date <= today:
                expired_qty_by_product[batch.product_id] = (
                    expired_qty_by_product.get(batch.product_id, 0) + batch.quantity
                )
            elif warn_days > 0:
                expiring_qty_by_product[batch.product_id] = (
                    expiring_qty_by_product.get(batch.product_id, 0) + batch.quantity
                )

    candidates: dict[int, Product] = dict(low_map)
    if supports_expiry and expiry_by_product:
        for product in active_products:
            if product.id in expiry_by_product:
                candidates.setdefault(product.id, product)

    count = 0
    for product in candidates.values():
        if product.id in existing:
            continue
        stock = int(product.current_stock or 0)
        rp = int(product.reorder_point or 0)
        unit = product.unit or "unit"
        source, reason = merge_reorder_reason(
            is_low=product.id in low_map,
            is_expired=product.id in expired_qty_by_product,
            is_expiring=product.id in expiring_qty_by_product,
            current_stock=stock,
            reorder_level=rp,
            unit=unit,
            expired_qty=expired_qty_by_product.get(product.id, 0),
            expiring_qty=expiring_qty_by_product.get(product.id, 0),
            low_source="auto",
        )
        quantity = max(rp * 2 - stock, expiry_by_product.get(product.id, 0), 1)
        db.add(
            ReorderBasketItem(
                business_id=business_id,
                product_id=product.id,
                supplier_id=product.supplier_id,
                product_name=product.name,
                sku=product.sku,
                barcode=product.barcode,
                unit=product.unit,
                suggested_quantity=quantity,
                selected_quantity=quantity,
                purchase_price=product.purchase_price or 0,
                source=source,
                reason=reason,
                status="pending",
            )
        )
        count += 1
    db.commit()
    return {
        "message": f"Reorder list synced. {count} product(s) added.",
        "synced_count": count,
        "business_type": business_type,
    }


def add_shared_basket_item(
    db: Session,
    *,
    business_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    product_id = payload.get("product_id")
    product = db.get(Product, product_id) if product_id else None
    if product_id and not product:
        raise HTTPException(404, "Product not found in this business.")

    supplier_id_uuid = parse_uuid_or_400(payload.get("supplier_id"), "supplier_id")
    supplier = db.get(Supplier, supplier_id_uuid) if supplier_id_uuid else (product.supplier if product else None)
    if supplier_id_uuid and not supplier:
        raise HTTPException(404, "Supplier not found in this business.")

    purchase_price = validate_non_negative_finite(payload.get("purchase_price"), "Purchase price")
    if product is None:
        name = (payload.get("product_name") or "").strip()
        if not name:
            raise HTTPException(422, "Choose a product or enter a product name.")
        if supplier is None:
            supplier_name = (payload.get("supplier_name") or "Unassigned").strip()[:150]
            supplier = db.scalar(
                select(Supplier).where(func.lower(Supplier.name) == supplier_name.lower()).limit(1)
            )
            if supplier is None:
                supplier = Supplier(business_id=business_id, name=supplier_name)
                db.add(supplier)
                db.flush()
        category_name = (payload.get("product_category") or "Imported")[:100]
        category = db.scalar(select(Category).where(Category.name == category_name).limit(1))
        if category is None:
            category = Category(business_id=business_id, name=category_name)
            db.add(category)
            db.flush()
        sku = f"MAN-{uuid.uuid4().hex[:12].upper()}"
        selling_price = payload.get("selling_price") if payload.get("selling_price") is not None else 0
        # Avoid activating ₹0 products in POS/catalog before a real selling price is set.
        initial_status = "active" if selling_price > 0 else REORDER_STATUS_DRAFT
        product = Product(
            business_id=business_id,
            sku=sku,
            name=name[:180],
            category_id=category.id,
            unit=(payload.get("product_unit") or "unit")[:30],
            price=selling_price,
            purchase_price=purchase_price or 0,
            current_stock=0,
            supplier_id=supplier.id,
            size=payload.get("product_size"),
            color=payload.get("product_color"),
            style=payload.get("product_style"),
            status=initial_status,
        )
        db.add(product)
        db.flush()

    active = db.scalar(
        select(ReorderBasketItem)
        .where(
            ReorderBasketItem.product_id == product.id,
            ReorderBasketItem.status.in_(OPEN_BASKET_STATUSES),
        )
        .limit(1)
    )
    quantity = int(validate_positive_quantity(payload.get("selected_quantity"), "Selected quantity", require_whole=True))
    suggested_quantity = int(
        validate_positive_quantity(payload.get("suggested_quantity"), "Suggested quantity", require_whole=True)
    )
    mode = payload.get("mode") or "prompt"
    reason = str(payload.get("reason") or "Manual replenishment")[:300]
    if active:
        if mode == "prompt":
            return {
                "duplicate": True,
                "existing_reorder_id": active.id,
                "current_requested_quantity": active.selected_quantity,
                "already_received_quantity": active.received_quantity,
                "status": active.status,
                "message": "This product is already on the pending reorder list.",
            }
        active.selected_quantity = quantity if mode == "replace" else active.selected_quantity + quantity
        active.suggested_quantity = max(active.suggested_quantity, quantity)
        active.reason = reason
        db.commit()
        return {"reorder_id": active.id, "message": "Existing reorder item updated."}

    row = ReorderBasketItem(
        business_id=business_id,
        product_id=product.id,
        supplier_id=supplier.id if supplier else None,
        product_name=product.name,
        sku=product.sku,
        barcode=product.barcode,
        unit=product.unit,
        suggested_quantity=suggested_quantity,
        selected_quantity=quantity,
        purchase_price=purchase_price if purchase_price is not None else product.purchase_price or 0,
        source=str(payload.get("source") or "manual")[:40],
        reason=reason,
        notes=payload.get("notes"),
        status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"reorder_id": row.id, "message": f"Added {product.name} to the reorder basket."}


def update_shared_basket_item(
    db: Session,
    *,
    reorder_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    row = db.get(ReorderBasketItem, reorder_id)
    if row is None or row.status not in OPEN_BASKET_STATUSES:
        raise HTTPException(404, "Pending reorder item not found.")
    if payload.get("selected_quantity") is not None:
        row.selected_quantity = max(int(payload["selected_quantity"]), row.received_quantity)
    if payload.get("supplier_id") is not None:
        sup_uuid = parse_uuid_or_400(payload["supplier_id"], "supplier_id")
        if sup_uuid is not None:
            supplier = db.get(Supplier, sup_uuid)
            if supplier is None:
                raise HTTPException(404, "Supplier not found in this business.")
            row.supplier_id = supplier.id
    if payload.get("status") is not None:
        row.status = validate_reorder_status(payload["status"], error_code=422)
    if payload.get("reason") is not None:
        row.reason = str(payload["reason"])[:300]
    if payload.get("notes") is not None:
        row.notes = payload["notes"]
    db.commit()
    return {"message": "Reorder item updated."}


def delete_shared_basket_item(db: Session, *, reorder_id: int) -> dict[str, Any]:
    row = db.get(ReorderBasketItem, reorder_id)
    if row is None or row.status not in OPEN_BASKET_STATUSES:
        raise HTTPException(404, "Pending reorder item not found.")
    row.status = "cancelled"
    db.commit()
    return {"message": "Reorder item removed."}


def receive_shared_stock(
    db: Session,
    *,
    business_id: str,
    user_id: Any,
    items: Sequence[dict[str, Any]],
    general_note: str | None = None,
) -> dict[str, Any]:
    total = 0
    try:
        product_ids = sorted({line["product_id"] for line in items if line.get("product_id") is not None})
        products_by_id = (
            {
                p.id: p
                for p in db.scalars(
                    select(Product).where(Product.id.in_(product_ids)).order_by(Product.id).with_for_update()
                ).all()
            }
            if product_ids
            else {}
        )
        reorder_ids = sorted({line["reorder_id"] for line in items if line.get("reorder_id")})
        reorders_by_id = (
            {
                r.id: r
                for r in db.scalars(
                    select(ReorderBasketItem)
                    .where(ReorderBasketItem.id.in_(reorder_ids))
                    .order_by(ReorderBasketItem.id)
                    .with_for_update()
                ).all()
            }
            if reorder_ids
            else {}
        )
        for line in items:
            qty = int(validate_positive_quantity(line.get("received_quantity"), "Received quantity", require_whole=True))
            purchase_price = validate_non_negative_finite(line.get("purchase_price"), "Purchase price")
            product = products_by_id.get(line["product_id"])
            if not product:
                raise HTTPException(404, f"Product {line['product_id']} not found.")
            reorder_id = line.get("reorder_id")
            if reorder_id:
                reorder = reorders_by_id.get(reorder_id)
                if (
                    reorder is None
                    or reorder.product_id != product.id
                    or reorder.status not in ACTIVE_REORDER_STATUSES
                ):
                    raise HTTPException(422, "Reorder item does not match this product.")
                new_received, new_status = compute_receive_status(
                    int(reorder.selected_quantity or 0),
                    int(reorder.received_quantity or 0),
                    qty,
                    product_name=product.name,
                    reorder_id=reorder.id,
                )
                reorder.received_quantity = int(new_received)
                reorder.status = new_status
            before = int(product.current_stock or 0)
            product.current_stock = before + qty
            if line.get("barcode"):
                product.barcode = str(line["barcode"])[:100]
            if line.get("size"):
                product.size = str(line["size"])[:50]
            if line.get("color"):
                product.color = str(line["color"])[:50]
            expiry_date = line.get("expiry_date")
            if expiry_date and (product.expiry_date is None or expiry_date > product.expiry_date):
                product.expiry_date = expiry_date
            batch = (line.get("batch_number") or f"RCV-{uuid.uuid4().hex[:10].upper()}")[:80]
            db.add(
                InventoryBatch(
                    business_id=business_id,
                    product_id=product.id,
                    lot_number=batch,
                    quantity=qty,
                    received_date=business_today(),
                    expiry_date=expiry_date,
                )
            )
            receive_note = line.get("note") or general_note or "Stock received"
            if line.get("serial_number"):
                receive_note += f" Serial: {line['serial_number']}"
            db.add(
                InventoryTransaction(
                    business_id=business_id,
                    product_id=product.id,
                    quantity_delta=qty,
                    stock_before=before,
                    stock_after=before + qty,
                    transaction_type="purchase",
                    source="reorder",
                    reference_id=batch,
                    note=str(receive_note)[:500],
                    user_id=user_id,
                )
            )
            if purchase_price and purchase_price > 0:
                product.purchase_price = purchase_price
            total += qty
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "message": f"Received {len(items)} item line(s), {total} unit(s) total.",
        "received_count": len(items),
        "total_units": total,
    }


def create_po_from_shared_basket(
    db: Session,
    *,
    business_id: str,
    user_id: Any,
    supplier_id: str,
    reorder_item_ids: Sequence[int],
    expected_delivery: date | None = None,
) -> dict[str, Any]:
    fallback_supplier_id = parse_uuid_or_400(supplier_id, "supplier_id")
    if not fallback_supplier_id:
        raise HTTPException(400, "A valid supplier_id is required.")
    rows = (
        db.scalars(
            select(ReorderBasketItem)
            .options(joinedload(ReorderBasketItem.product))
            .where(
                ReorderBasketItem.id.in_(reorder_item_ids),
                ReorderBasketItem.status.in_(OPEN_BASKET_STATUSES),
            )
            .with_for_update()
        )
        .unique()
        .all()
    )
    if not rows:
        raise HTTPException(422, "No pending reorder items were selected.")

    grouped = group_items_by_supplier(
        rows,
        fallback_supplier_id=fallback_supplier_id,
        allow_unassigned_fallback=True,
    )
    po_numbers: list[str] = []
    total_amount = Decimal("0")
    for group_supplier_id, grouped_rows in grouped.items():
        supplier_uuid = parse_uuid_or_400(group_supplier_id, "supplier_id")
        supplier = db.get(Supplier, supplier_uuid)
        if not supplier:
            raise HTTPException(404, "A supplier for a selected reorder item is no longer available.")
        po = PurchaseOrder(
            business_id=business_id,
            supplier_id=supplier.id,
            status=REORDER_STATUS_DRAFT,
            expected_delivery=expected_delivery,
            created_by=user_id,
        )
        for row in grouped_rows:
            if not row.product_id:
                raise HTTPException(422, "Every purchase order line must reference a catalog product.")
            qty = max(row.selected_quantity - row.received_quantity, 0)
            if qty <= 0:
                continue
            unit_cost = Decimal(str(row.purchase_price or 0))
            po.items.append(
                PurchaseOrderItem(
                    business_id=business_id,
                    product_id=row.product_id,
                    quantity=qty,
                    received_quantity=0,
                    unit_price=unit_cost,
                )
            )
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
    return {
        "message": f"Created {len(po_numbers)} draft purchase order(s), grouped by supplier.",
        "po_number": ", ".join(po_numbers),
        "po_numbers": po_numbers,
        "total_amount": float(total_amount),
    }


def reorder_from_previous_purchase(
    db: Session,
    *,
    business_id: str,
    user_id: Any,
    purchase_id: int,
) -> dict[str, Any]:
    """Create a draft purchase order from a previous supplier purchase record."""
    purchase = db.scalar(
        select(Purchase)
        .options(selectinload(Purchase.items))
        .where(Purchase.id == purchase_id)
    )
    if purchase is None:
        raise HTTPException(404, "Previous purchase record not found.")
    if not purchase.items:
        raise HTTPException(400, "Purchase record has no items to reorder.")
    supplier = db.get(Supplier, purchase.supplier_id)
    if supplier is None:
        raise HTTPException(404, "Supplier for this purchase record is no longer available.")

    po = PurchaseOrder(
        business_id=business_id,
        supplier_id=supplier.id,
        status=REORDER_STATUS_DRAFT,
        expected_delivery=business_today() + timedelta(days=PREVIOUS_PO_DELIVERY_DAYS),
        created_by=user_id,
    )
    total_amount = Decimal("0")
    for line in purchase.items:
        qty = int(math.ceil(float(line.quantity or 0)))
        if qty <= 0:
            continue
        unit_cost = Decimal(str(line.unit_price or 0))
        po.items.append(
            PurchaseOrderItem(
                business_id=business_id,
                product_id=line.product_id,
                quantity=qty,
                received_quantity=0,
                unit_price=unit_cost,
            )
        )
        total_amount += unit_cost * qty
    if not po.items:
        raise HTTPException(400, "Purchase record has no valid item quantities to reorder.")
    db.add(po)
    db.flush()
    po_number = f"PO-{str(po.id)[:8].upper()}"
    db.commit()
    return {
        "message": f"Generated draft reorder PO {po_number} from previous purchase.",
        "purchase_order_id": str(po.id),
        "po_number": po_number,
        "total_amount": float(total_amount),
        "items_count": len(po.items),
    }


def export_shared_reorder_csv(
    db: Session,
    *,
    user: User,
    ids: str | None = None,
) -> tuple[str, str]:
    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    capability = _shared_capability(business_type)
    selected_ids = parse_positive_int_ids(ids)
    selected_set = set(selected_ids) if selected_ids is not None else None
    basket_rows = [
        r
        for r in list_active_shared_baskets(db)
        if r.status in OPEN_BASKET_STATUSES and (selected_set is None or r.id in selected_set)
    ]

    latest_batch_by_product: dict[int, str] = {}
    earliest_expiry_by_product: dict[int, str] = {}
    features = capability.get("features") or {}
    product_ids = [r.product_id for r in basket_rows if r.product_id is not None]
    if product_ids and (features.get("batch") or features.get("expiry")):
        batches = db.scalars(
            select(InventoryBatch)
            .where(InventoryBatch.product_id.in_(product_ids), InventoryBatch.quantity > 0)
            .order_by(InventoryBatch.received_date.desc(), InventoryBatch.created_at.desc())
        ).all()
        for batch in batches:
            if batch.product_id not in latest_batch_by_product and batch.lot_number:
                latest_batch_by_product[batch.product_id] = batch.lot_number
            if batch.expiry_date is not None:
                iso = batch.expiry_date.isoformat()
                prev = earliest_expiry_by_product.get(batch.product_id)
                if prev is None or iso < prev:
                    earliest_expiry_by_product[batch.product_id] = iso

    csv_rows: list[dict[str, Any]] = []
    for row in basket_rows:
        serialized = serialize_shared_basket_row(row)
        serialized["pack_size"] = row.product.pack_size if row.product else None
        serialized["batch_number"] = latest_batch_by_product.get(row.product_id or -1, "")
        serialized["expiry_date"] = earliest_expiry_by_product.get(row.product_id or -1, "")
        csv_rows.append(serialized)
    return format_reorder_csv_rows(csv_rows, capability=capability, business_type=business_type)


def process_shared_wholesaler_upload(
    db: Session,
    *,
    user: User,
    filename: str,
    ext: str,
    raw: bytes,
) -> dict[str, Any]:
    text_body = ""
    if ext in {".jpg", ".jpeg", ".png", ".webp"}:
        text_body = extract_text_from_image(raw)
    elif ext == ".pdf":
        text_body = extract_text_from_pdf_with_ocr(raw)
        if not text_body.strip():
            raise HTTPException(
                422,
                "No readable text was found in this PDF. Check scan quality or enter delivery details manually.",
            )
    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    parsed = parse_receipt_text_or_vision(text_body, filename, business_type, file_bytes=raw)
    parsed["file_hash"] = compute_file_hash(raw)
    matched = match_shared_products(
        parsed.get("items", []),
        db,
        master_db_factory=lambda: open_master_db_safe(business_type),
    )
    receipt_id = save_shared_receipt(
        db,
        filename=filename,
        uploaded_by=user.email,
        parsed=parsed,
        items=matched,
    )
    persisted_rows = db.scalars(
        select(ReceiptImportItem)
        .where(ReceiptImportItem.receipt_import_id == receipt_id)
        .order_by(ReceiptImportItem.id)
    ).all()
    items = normalize_wholesaler_upload_items(persisted_rows, matched)
    return {
        "status": "review_required",
        "import_id": receipt_id,
        "filename": filename,
        "format": ext.lstrip("."),
        "file_hash": parsed["file_hash"],
        "duplicate_delivery_warning": "This file was uploaded before." if parsed.get("duplicate_warning") else None,
        "supplier_name": parsed.get("supplier_name") or "",
        "invoice_number": parsed.get("invoice_number") or "",
        "invoice_date": str(parsed.get("invoice_date") or business_today().isoformat())[:10],
        "subtotal": parsed.get("subtotal") or 0,
        "total_amount": parsed.get("grand_total") or 0,
        "items_count": len(items),
        "items": items,
        "summary": summarize_wholesaler_items(items),
    }


def confirm_shared_wholesaler_upload(
    db: Session,
    *,
    user: User,
    payload: dict[str, Any],
) -> dict[str, Any]:
    import_id = payload.get("import_id")
    file_hash = payload.get("file_hash")
    if import_id is not None:
        receipt = db.get(ReceiptImport, import_id)
    elif file_hash:
        receipt_id = db.scalar(
            select(ReceiptImport.id)
            .where(ReceiptImport.file_hash == file_hash)
            .order_by(ReceiptImport.id.desc())
            .limit(1)
        )
        receipt = db.get(ReceiptImport, receipt_id) if receipt_id else None
    else:
        raise HTTPException(422, "Provide either import_id or file_hash from the uploaded delivery.")
    if not receipt:
        raise HTTPException(404, "Uploaded delivery document not found; upload it again.")
    if receipt.processing_status != "review_required":
        raise HTTPException(409, "This delivery has already been confirmed.")

    effective_hash = file_hash or receipt.file_hash
    existing_imported_id = None
    if effective_hash:
        existing_imported_id = db.scalar(
            select(ReceiptImport.id)
            .where(
                ReceiptImport.file_hash == effective_hash,
                ReceiptImport.processing_status == "imported",
                ReceiptImport.id != receipt.id,
            )
            .limit(1)
        )
    supplier_name = str(payload.get("supplier_name") or "").strip()
    invoice_number = str(payload.get("invoice_number") or "").strip()
    existing_invoice_id = None
    if supplier_name and invoice_number:
        supplier = db.scalar(select(Supplier).where(func.lower(Supplier.name) == supplier_name.lower()).limit(1))
        if supplier is not None:
            existing_invoice_id = db.scalar(
                select(Purchase.id)
                .where(
                    Purchase.supplier_id == supplier.id,
                    Purchase.invoice_number == invoice_number,
                )
                .limit(1)
            )
    check_wholesaler_duplicate_guard(
        existing_import_id=existing_imported_id,
        existing_invoice_id=existing_invoice_id,
        supplier_name=supplier_name,
        invoice_number=invoice_number,
    )

    staged_rows = db.scalars(
        select(ReceiptImportItem)
        .where(ReceiptImportItem.receipt_import_id == receipt.id)
        .order_by(ReceiptImportItem.id)
    ).all()
    raw_items = payload.get("items") or []
    candidate_pids: set[int] = set()
    for r in staged_rows:
        if r.matched_product_id is not None:
            candidate_pids.add(int(r.matched_product_id))
    for item in raw_items:
        pid_raw = item.get("product_id") if item.get("product_id") is not None else item.get("matched_product_id")
        if pid_raw is not None:
            try:
                candidate_pids.add(int(pid_raw))
            except (TypeError, ValueError):
                pass
    products_by_id = (
        {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(candidate_pids))).all()}
        if candidate_pids
        else {}
    )
    prepared_items = validate_wholesaler_confirm_rows(
        raw_items,
        staged_rows=staged_rows,
        import_id=receipt.id,
        lookup_product=products_by_id.get,
        require_whole_quantity=True,
        allow_mrp_as_selling=False,
    )

    business_type = getattr(user, "business_type_val", "grocery") or "grocery"
    needs_master = any(
        not item["matched_product_id"] and item.get("master_product_id")
        for item in prepared_items
    )
    master_db = open_master_db_safe(business_type) if needs_master else None
    try:
        invoice_date_val = payload.get("invoice_date") or receipt.invoice_date or business_today()
        result = confirm_shared_receipt(
            db,
            import_id=receipt.id,
            user_email=user.email,
            payload={
                "supplier_name": supplier_name,
                "invoice_number": invoice_number,
                "invoice_date": invoice_date_val.isoformat() if isinstance(invoice_date_val, date) else str(invoice_date_val),
                "items": prepared_items,
            },
            master_db=master_db,
            actor_user_id=user.id,
        )
    finally:
        if master_db is not None:
            master_db.close()
    total_units = sum(int(Decimal(str(i["quantity"]))) for i in prepared_items)
    return {
        "message": result["message"],
        "imported_count": result["items_imported"],
        "total_units": total_units,
    }
