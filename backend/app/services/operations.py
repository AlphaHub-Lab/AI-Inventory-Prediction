from datetime import date, timedelta
from math import ceil, sqrt
from statistics import NormalDist, stdev
from sqlalchemy.orm import Session
from sqlalchemy import case, func
from .forecasting import average_daily_sales, forecast_sum
from .store_config import is_low_stock
from ..models import (ExpiryAlert, Product, PurchaseOrder,
                      PurchaseOrderItem, ReorderRecommendation, Sale, Supplier,
                      WastePrediction)


def evaluate_expiry(db: Session, product: Product) -> ExpiryAlert | None:
    if not product.expiry_date:
        return None
    remaining = (product.expiry_date - date.today()).days
    if remaining < 0:
        severity, action = "expired", "Remove from sale and record compliant disposal or donation."
    elif remaining <= 1:
        severity, action = "within_1_day", "Prioritize selling immediately or donate if eligible."
    elif remaining <= 3:
        severity, action = "within_3_days", "Apply targeted discount and prioritize selling."
    elif remaining <= 7:
        severity, action = "within_7_days", "Monitor closely and consider a promotion."
    else:
        return None
    alert = db.query(ExpiryAlert).filter_by(product_id=product.id, expiry_date=product.expiry_date, status="open").first()
    if not alert:
        alert = ExpiryAlert(business_id=product.business_id, product_id=product.id, severity=severity, expiry_date=product.expiry_date, recommendation=action)
        db.add(alert)
    return alert


def evaluate_waste(db: Session, product: Product) -> WastePrediction | None:
    if not product.expiry_date:
        return None
    shelf_days = max(0, (product.expiry_date - date.today()).days)
    demand = int(round(average_daily_sales(db, product.id) * shelf_days))
    stock_val = float(product.current_stock or 0)
    at_risk = max(0.0, stock_val - demand)
    if at_risk <= 0:
        risk = "LOW"
    elif stock_val and at_risk / stock_val >= .5:
        risk = "HIGH"
    else:
        risk = "MEDIUM"
    action = {"LOW": "Continue monitoring sell-through.", "MEDIUM": "Promote or transfer stock to improve sell-through.", "HIGH": "Stop ordering; discount, prioritize selling, transfer, or donate if eligible."}[risk]
    estimated_val = round(float(at_risk) * float(product.price or 0), 2)
    existing = db.query(WastePrediction).filter_by(product_id=product.id, calculated_for=date.today()).first()
    if existing:
        existing.risk_level, existing.units_at_risk, existing.estimated_value, existing.recommendation = risk, int(at_risk), estimated_val, action
        return existing
    prediction = WastePrediction(business_id=product.business_id, product_id=product.id, risk_level=risk, units_at_risk=int(at_risk), estimated_value=estimated_val, recommendation=action)
    db.add(prediction)
    return prediction


def _incoming_po_quantity(db: Session, product_id: int) -> int:
    remaining = case(
        (
            PurchaseOrderItem.quantity - func.coalesce(PurchaseOrderItem.received_quantity, 0) > 0,
            PurchaseOrderItem.quantity - func.coalesce(PurchaseOrderItem.received_quantity, 0),
        ),
        else_=0,
    )
    return int(
        db.query(func.coalesce(func.sum(remaining), 0))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .filter(
            PurchaseOrderItem.product_id == product_id,
            PurchaseOrder.status.in_(["approved", "ordered", "partially_received"]),
        )
        .scalar()
        or 0
    )


def build_reorder(db: Session, product: Product, *, commit: bool = True) -> ReorderRecommendation:
    lead_time = max(1, int(product.lead_time_days or 0))
    lead_demand = forecast_sum(db, product, lead_time, persist=True, commit=commit)
    on_hand = max(0, int(product.current_stock or 0))
    incoming = _incoming_po_quantity(db, product.id)
    inventory_position = on_hand + incoming

    # Estimate demand variation only when every calendar day is represented.
    # A missing row is unknown data, not an inferred zero-sale day.
    history_days = 90
    start_day = date.today() - timedelta(days=history_days - 1)
    rows = db.query(Sale.date, func.sum(Sale.quantity_sold)).filter(
        Sale.product_id == product.id,
        Sale.date >= start_day,
        Sale.date <= date.today(),
    ).group_by(Sale.date).all()
    daily_sales = {day: float(quantity or 0) for day, quantity in rows}
    observed_dates = [start_day + timedelta(days=i) for i in range(history_days)
                      if start_day + timedelta(days=i) in daily_sales]
    if len(observed_dates) == history_days:
        daily_values = [daily_sales[start_day + timedelta(days=i)] for i in range(history_days)]
        demand_sd = stdev(daily_values)
        service_level = min(0.999, max(0.5, float(product.target_service_level or 0.95)))
        z_value = NormalDist().inv_cdf(service_level)
        calculated_safety = max(0, int(ceil(z_value * demand_sd * sqrt(lead_time))))
        safety_stock = calculated_safety
        safety_method = f"computed from {history_days} complete dated sales days, including explicit zero-sale records, and {service_level:.1%} target service level"
    else:
        safety_stock = max(0, int(product.safety_stock or 0))
        safety_method = f"configured safety-stock fallback ({safety_stock}); daily coverage has {len(observed_dates)} of {history_days} dates, so missing days are not treated as zero demand"

    desired_position = lead_demand + safety_stock
    calculated = max(0, desired_position - inventory_position)
    supplier = db.get(Supplier, product.supplier_id) if product.supplier_id else None
    moq = max(1, int(supplier.minimum_order_quantity or 1)) if supplier else 1
    warnings = []
    if calculated > 0 and calculated < moq:
        calculated = moq
        warnings.append(f"supplier minimum order quantity is {moq}")

    quantity = calculated
    if product.maximum_stock:
        capacity = max(0, int(product.maximum_stock) - inventory_position)
        if quantity > capacity:
            if calculated > 0 and capacity < moq:
                warnings.append(f"minimum order quantity {moq} exceeds remaining capacity to maximum stock ({capacity})")
            else:
                warnings.append(f"quantity capped at remaining capacity to maximum stock ({capacity})")
                quantity = capacity

    # Lead-time variability and forecast residual uncertainty are not available
    # in the current operational schema and are reported rather than invented.
    warning_text = (" Warnings: " + "; ".join(warnings) + ".") if warnings else ""
    explanation = (
        f"Recommended {int(quantity)} {product.unit}(s): lead-time forecast demand is {lead_demand} over {lead_time} day(s); "
        f"safety stock is {safety_stock} ({safety_method}); on-hand is {on_hand}, incoming approved/ordered/partially-received quantity is {incoming}, "
        f"and inventory position is {inventory_position}. Lead-time variability and forecast residual uncertainty are unavailable.{warning_text}"
    )
    row = db.query(ReorderRecommendation).filter_by(product_id=product.id, status="draft").first()
    if row:
        row.forecast_demand, row.recommended_quantity, row.explanation = lead_demand, int(quantity), explanation
        return row
    row = ReorderRecommendation(business_id=product.business_id, product_id=product.id, forecast_demand=lead_demand, recommended_quantity=int(quantity), explanation=explanation)
    db.add(row)
    return row


def refresh_operational_insights(db: Session) -> None:
    for product in db.query(Product).filter(Product.status == "active").all():
        evaluate_expiry(db, product)
        evaluate_waste(db, product)
        if not product.is_weight_based and (product.reorder_point or 0) > 0:
            incoming = _incoming_po_quantity(db, product.id)
            if is_low_stock(int(product.current_stock or 0) + incoming, product.reorder_point, bool(product.is_weight_based)) or (
                int(product.current_stock or 0) + incoming <= int(product.reorder_point)
            ):
                build_reorder(db, product, commit=False)
    db.commit()
