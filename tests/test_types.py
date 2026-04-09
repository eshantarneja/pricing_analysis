from models import MarginChange, Transaction, CustomerResult, SkuSummaryResult


def test_margin_change_fields():
    mc = MarginChange(
        sku_id="abc-123",
        customer_tier="A_DIST",
        old_margin=0.15,
        new_margin=0.18,
        effective_date="2026-02-06",
    )
    assert mc.sku_id == "abc-123"
    assert mc.new_margin == 0.18


def test_customer_result_fields():
    cr = CustomerResult(
        customer_id="cust-1",
        customer_name="Test Customer",
        customer_tier="A_DIST",
        sku_id="sku-1",
        classification="system",
        txn_count=10,
        txn_at_target=9,
        total_volume=100.0,
        total_gp=500.0,
        avg_margin=0.18,
        target_margin=0.18,
        old_margin=0.15,
        margin_gap=0.0,
        gp_at_old_margin=400.0,
        lora_incremental_gp=100.0,
        contract_gp=0.0,
        avg_price=85.0,
        price_stddev=0.10,
        status="9/10 txns at target",
        effective_date="2026-02-06",
        salesperson_code="KZ",
    )
    assert cr.classification == "system"
    assert cr.lora_incremental_gp == 100.0
