from models import MarginChange
from classify import classify_customer_transactions


def _make_txn(**overrides) -> dict:
    """Helper to build a transaction dict with sensible defaults."""
    base = dict(
        invoice_date="2026-03-01",
        unit_price=100.0,
        unit_cost=82.0,
        quantity_invoiced=10.0,
        gp_margin=180.0,
        gp_percent=0.18,
        salesperson_code="KZ",
        sales_unit="CS",
        customer_id="cust-1",
        customer_name="Test Customer",
        customer_tier="A_DIST",
    )
    base.update(overrides)
    return base


def _make_change(**overrides) -> MarginChange:
    base = dict(
        sku_id="sku-1",
        customer_tier="A_DIST",
        old_margin=0.15,
        new_margin=0.18,
        effective_date="2026-02-06",
    )
    base.update(overrides)
    return MarginChange(**base)


class TestClassifySystem:
    def test_all_at_target(self):
        txns = [_make_txn(gp_percent=0.18) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"
        assert result.txn_at_target == 10
        assert result.txn_count == 10
        assert result.status == "10/10 txns at target"

    def test_within_tolerance(self):
        txns = [_make_txn(gp_percent=0.176) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"

    def test_within_upper_tolerance(self):
        # 0.205 is within +3pp of 0.18 target -> at target
        txns = [_make_txn(gp_percent=0.205) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"
        assert result.txn_at_target == 10

    def test_90_percent_threshold(self):
        txns = [_make_txn(gp_percent=0.18) for _ in range(9)]
        txns.append(_make_txn(gp_percent=0.10))
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"
        assert result.txn_at_target == 9
        assert result.status == "9/10 txns at target"

    def test_above_upper_tolerance_is_contract_above(self):
        # 0.25 is +7pp above 0.18 target -> contract_above
        txns = [_make_txn(gp_percent=0.25) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_above"
        assert result.txn_at_target == 0

    def test_way_above_target_fixed_price(self):
        # Simulates the White Pudding case: fixed price, cost dropped, margin way above target
        txns = [_make_txn(unit_price=110.41, gp_percent=0.325) for _ in range(10)]
        change = _make_change(new_margin=0.12, old_margin=0.115)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_above"
        assert result.status == "Fixed $110.41"


class TestClassifyContract:
    def test_below_target_is_contract_below(self):
        # 8 at target, 2 well below -> avg margin pulled below target -> contract_below
        txns = [_make_txn(gp_percent=0.18) for _ in range(8)]
        txns.extend([_make_txn(gp_percent=0.10) for _ in range(2)])
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_below"

    def test_fixed_price_below(self):
        txns = [_make_txn(unit_price=85.10, gp_percent=0.10) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_below"
        assert result.status == "Fixed $85.10"

    def test_variable_price_below(self):
        txns = [
            _make_txn(unit_price=80.0, gp_percent=0.10),
            _make_txn(unit_price=85.0, gp_percent=0.12),
            _make_txn(unit_price=90.0, gp_percent=0.14),
            _make_txn(unit_price=75.0, gp_percent=0.08),
        ]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_below"
        assert result.status.startswith("Avg $")
        assert "below target" in result.status


class TestSampleExclusion:
    def test_sample_returns_none(self):
        txns = [_make_txn(unit_price=0.50, gp_percent=0.10) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result is None


class TestSkipBadTransactions:
    def test_skip_zero_cost(self):
        good_txns = [_make_txn(gp_percent=0.18) for _ in range(9)]
        bad_txn = _make_txn(unit_cost=0.0, gp_percent=0.18)
        txns = good_txns + [bad_txn]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.txn_count == 9

    def test_skip_margin_gte_1(self):
        good_txns = [_make_txn(gp_percent=0.18) for _ in range(9)]
        bad_txn = _make_txn(gp_percent=1.0)
        txns = good_txns + [bad_txn]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.txn_count == 9

    def test_all_skipped_returns_none(self):
        txns = [_make_txn(unit_cost=0.0) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result is None


class TestGPMath:
    def test_lora_incremental_gp(self):
        txns = [_make_txn(unit_price=100.0, unit_cost=82.0, quantity_invoiced=10.0, gp_percent=0.18) for _ in range(10)]
        change = _make_change(old_margin=0.15, new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        expected_counterfactual = 82.0 * 0.15 / (1 - 0.15)
        expected_lora_per_txn = (18.0 - expected_counterfactual) * 10.0
        assert abs(result.lora_incremental_gp - expected_lora_per_txn * 10) < 0.01

    def test_contract_gp_negative_when_below_target(self):
        # unit_price=90, unit_cost=82 -> actual_gp_per_unit=8
        # target_gp_per_unit = 82 * 0.18 / 0.82 = 18.0
        # contract_gp per txn = (8 - 18) * 10 = -100
        txns = [_make_txn(unit_price=90.0, unit_cost=82.0, quantity_invoiced=10.0, gp_percent=0.0889) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_below"
        target_gp = 82.0 * 0.18 / (1 - 0.18)
        expected_per_txn = (8.0 - target_gp) * 10.0
        assert abs(result.contract_gp - expected_per_txn * 5) < 0.01
        assert result.contract_gp < 0

    def test_contract_gp_positive_when_above_target(self):
        # unit_price=100, unit_cost=82 -> actual_gp_per_unit=18
        # target_gp_per_unit = 82 * 0.12 / 0.88 = 11.18
        # contract_gp per txn = (18 - 11.18) * 10 = +68.2
        txns = [_make_txn(unit_price=100.0, unit_cost=82.0, quantity_invoiced=10.0, gp_percent=0.18) for _ in range(5)]
        change = _make_change(new_margin=0.12)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract_above"
        target_gp = 82.0 * 0.12 / (1 - 0.12)
        expected_per_txn = (18.0 - target_gp) * 10.0
        assert abs(result.contract_gp - expected_per_txn * 5) < 0.01
        assert result.contract_gp > 0

    def test_lora_gp_zero_when_no_old_margin(self):
        # old_margin=0 means no prior target — lora GP should be 0, not inflated
        txns = [_make_txn(unit_price=100.0, unit_cost=82.0, gp_percent=0.18, quantity_invoiced=10.0) for _ in range(5)]
        change = _make_change(old_margin=0.0, new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.lora_incremental_gp == 0.0
        assert result.gp_at_old_margin == 0.0
        # contract_gp should be 0 for system customers
        assert result.contract_gp == 0.0

    def test_contract_gp_zero_for_system_customers(self):
        # system customers get contract_gp=0 even if margin differs slightly from target
        txns = [_make_txn(unit_price=100.0, unit_cost=82.0, gp_percent=0.18, quantity_invoiced=10.0) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"
        assert result.contract_gp == 0.0
