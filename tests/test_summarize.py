from models import CustomerResult, SkuSummaryResult
from summarize import summarize_sku


def _make_result(**overrides) -> CustomerResult:
    base = dict(
        customer_id="cust-1",
        customer_name="Test",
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
    base.update(overrides)
    return CustomerResult(**base)


def test_summarize_mixed():
    results = [
        _make_result(classification="system", total_volume=100.0, lora_incremental_gp=50.0, contract_gp=0.0),
        _make_result(customer_id="cust-2", classification="system", total_volume=200.0, lora_incremental_gp=80.0, contract_gp=0.0),
        _make_result(customer_id="cust-3", classification="contract_below", total_volume=150.0, lora_incremental_gp=30.0, contract_gp=-25.0),
        _make_result(customer_id="cust-4", classification="contract_above", total_volume=50.0, lora_incremental_gp=10.0, contract_gp=15.0),
    ]
    summary = summarize_sku("sku-1", results)
    assert summary.system_count == 2
    assert summary.system_volume == 300.0
    assert summary.system_lora_gp == 130.0
    assert summary.contract_count == 2
    assert summary.contract_volume == 200.0
    assert summary.contract_gp == -10.0  # -25 + 15
    assert summary.total_lora_gp == 170.0
    assert summary.total_contract_gp == -10.0
    assert summary.total_customers == 4


def test_summarize_empty():
    summary = summarize_sku("sku-1", [])
    assert summary.total_customers == 0
    assert summary.total_lora_gp == 0.0
