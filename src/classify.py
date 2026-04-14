import statistics
from models import MarginChange, CustomerResult

TARGET_TOLERANCE_LOWER = 0.005   # 0.5pp below target
TARGET_TOLERANCE_UPPER = 0.03    # 3pp above target
SYSTEM_THRESHOLD = 0.90
SAMPLE_PRICE_THRESHOLD = 1.0
FIXED_PRICE_STDDEV_THRESHOLD = 0.50


def classify_customer_transactions(
    txns: list[dict],
    change: MarginChange,
    sku_id: str,
) -> CustomerResult | None:
    valid = [
        t for t in txns
        if t["unit_cost"] > 0 and t["gp_percent"] < 1.0
    ]

    if not valid:
        return None

    avg_price = statistics.mean(t["unit_price"] for t in valid)
    if avg_price < SAMPLE_PRICE_THRESHOLD:
        return None

    target_margin = change.new_margin
    old_margin = change.old_margin

    txn_at_target = sum(
        1 for t in valid
        if target_margin - TARGET_TOLERANCE_LOWER <= t["gp_percent"] <= target_margin + TARGET_TOLERANCE_UPPER
    )
    txn_count = len(valid)

    ratio = txn_at_target / txn_count
    avg_margin = statistics.mean(t["gp_percent"] for t in valid)
    if ratio >= SYSTEM_THRESHOLD:
        classification = "system"
    elif avg_margin >= target_margin:
        classification = "contract_above"
    else:
        classification = "contract_below"

    total_volume = sum(t["quantity_invoiced"] for t in valid)
    total_gp = sum(t["gp_margin"] for t in valid)
    margin_gap = avg_margin - target_margin

    has_old_margin = old_margin > 0
    lora_incremental_gp = 0.0
    gp_at_old_margin = 0.0
    contract_gp = 0.0

    for t in valid:
        qty = t["quantity_invoiced"]
        actual_gp_per_unit = t["unit_price"] - t["unit_cost"]
        unit_cost = t["unit_cost"]

        if has_old_margin:
            counterfactual_gp_per_unit = unit_cost * old_margin / (1 - old_margin)
            gp_at_old_margin += counterfactual_gp_per_unit * qty
            lora_incremental_gp += (actual_gp_per_unit - counterfactual_gp_per_unit) * qty

        if classification != "system":
            target_gp_per_unit = unit_cost * target_margin / (1 - target_margin)
            contract_gp += (actual_gp_per_unit - target_gp_per_unit) * qty

    prices = [t["unit_price"] for t in valid]
    price_stddev = statistics.stdev(prices) if len(prices) > 1 else 0.0

    if classification == "system":
        status = f"{txn_at_target}/{txn_count} txns at target"
    elif price_stddev < FIXED_PRICE_STDDEV_THRESHOLD:
        status = f"Fixed ${avg_price:.2f}"
    else:
        direction = "below" if classification == "contract_below" else "above"
        status = f"Avg ${avg_price:.2f}, {margin_gap * 100:+.1f}% {direction} target"

    rep_counts: dict[str, int] = {}
    for t in valid:
        rep = t.get("salesperson_code")
        if rep:
            rep_counts[rep] = rep_counts.get(rep, 0) + 1
    salesperson_code = max(rep_counts, key=rep_counts.get) if rep_counts else None

    return CustomerResult(
        customer_id=valid[0]["customer_id"],
        customer_name=valid[0]["customer_name"],
        customer_tier=change.customer_tier,
        sku_id=sku_id,
        classification=classification,
        txn_count=txn_count,
        txn_at_target=txn_at_target,
        total_volume=total_volume,
        total_gp=total_gp,
        avg_margin=avg_margin,
        target_margin=target_margin,
        old_margin=old_margin,
        margin_gap=margin_gap,
        gp_at_old_margin=gp_at_old_margin,
        lora_incremental_gp=lora_incremental_gp,
        contract_gp=contract_gp,
        avg_price=avg_price,
        price_stddev=price_stddev,
        status=status,
        effective_date=change.effective_date,
        salesperson_code=salesperson_code,
    )
