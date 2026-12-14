"""Helpers for recording auditable stock changes alongside inventory balances."""
from sqlalchemy.orm import Session

from ..models import InventoryTransaction, Product, User


def record_inventory_movement(
    db: Session,
    product: Product,
    *,
    transaction_type: str,
    user: User | None = None,
    quantity_before: int | None = None,
    quantity_after: int | None = None,
    weight_before_g: int | None = None,
    weight_after_g: int | None = None,
    source: str = "api",
    reference_id: str | int | None = None,
    note: str = "",
) -> InventoryTransaction:
    quantity_delta = (quantity_after - quantity_before) if quantity_before is not None and quantity_after is not None else 0
    weight_delta_g = (weight_after_g - weight_before_g) if weight_before_g is not None and weight_after_g is not None else None
    if (quantity_before is None) != (quantity_after is None):
        raise ValueError("Stock snapshots must be provided as a pair")
    if quantity_before is not None and (quantity_before < 0 or quantity_after < 0):
        raise ValueError("Stock snapshots must be non-negative and provided as a pair")
    if (weight_before_g is None) != (weight_after_g is None):
        raise ValueError("Weight stock snapshots must be provided as a pair")
    if weight_before_g is not None and (weight_before_g < 0 or weight_after_g < 0):
        raise ValueError("Weight stock snapshots must be non-negative and provided as a pair")
    movement = InventoryTransaction(
        business_id=product.business_id,
        product_id=product.id,
        quantity_delta=quantity_delta,
        stock_before=quantity_before,
        stock_after=quantity_after,
        weight_delta_g=weight_delta_g,
        weight_before_g=weight_before_g,
        weight_after_g=weight_after_g,
        transaction_type=transaction_type,
        source=source,
        reference_id=str(reference_id) if reference_id is not None else None,
        note=note,
        user_id=user.id if user else None,
    )
    db.add(movement)
    return movement
