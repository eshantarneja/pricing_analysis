"""
Integration test — runs pipeline against Supabase dev branch.
Requires SUPABASE_URL and SUPABASE_SERVICE_KEY in .env.

Run with: pytest tests/test_integration.py -v -s
"""
import os
import pytest
from db import get_client, fetch_margin_changes, fetch_transactions, create_run, fail_run
from classify import classify_customer_transactions
from summarize import summarize_sku

pytestmark = pytest.mark.skipif(
    not os.environ.get("SUPABASE_SERVICE_KEY"),
    reason="SUPABASE_SERVICE_KEY not set — skipping integration tests",
)


@pytest.fixture
def client():
    return get_client()


def test_fetch_margin_changes(client):
    changes = fetch_margin_changes(client)
    assert len(changes) > 0
    c = changes[0]
    assert c.sku_id is not None
    assert 0 < c.new_margin < 1


def test_fetch_transactions_for_first_change(client):
    changes = fetch_margin_changes(client)
    c = changes[0]
    txns = fetch_transactions(client, c.sku_id, c.effective_date, c.customer_tier)
    if txns:
        t = txns[0]
        assert "unit_price" in t
        assert "customer_id" in t
        assert "customer_name" in t


def test_classify_real_data(client):
    changes = fetch_margin_changes(client)
    for c in changes[:10]:
        txns = fetch_transactions(client, c.sku_id, c.effective_date, c.customer_tier)
        if not txns:
            continue
        by_cust: dict[str, list] = {}
        for t in txns:
            by_cust.setdefault(t["customer_id"], []).append(t)
        for cust_txns in by_cust.values():
            result = classify_customer_transactions(cust_txns, c, c.sku_id)
            if result is not None:
                assert result.classification in ("system", "contract_above", "contract_below")
                assert result.txn_count > 0
                return
    pytest.skip("No valid transactions found in first 10 changes")


def test_create_and_fail_run(client):
    run_id = create_run(client, "test")
    assert run_id is not None
    fail_run(client, run_id, "integration test — not a real run")
    resp = client.table("pricing_run").select("status").eq("run_id", run_id).execute()
    assert resp.data[0]["status"] == "failed"
