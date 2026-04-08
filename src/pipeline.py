# src/pipeline.py
"""
Pricing classification pipeline.

Usage:
    python -m pipeline [--triggered-by manual|schedule|data_refresh]
"""
import argparse
import sys
from collections import defaultdict

from db import get_client, fetch_margin_changes, fetch_transactions, create_run, write_results, fail_run
from classify import classify_customer_transactions
from summarize import summarize_sku
from models import MarginChange, CustomerResult, SkuSummaryResult

SKU_BATCH_SIZE = 5


def group_changes_by_sku(changes: list[MarginChange]) -> dict[str, list[MarginChange]]:
    by_sku: dict[str, list[MarginChange]] = defaultdict(list)
    for c in changes:
        by_sku[c.sku_id].append(c)
    return dict(by_sku)


def process_sku(client, sku_id: str, tier_changes: list[MarginChange]) -> tuple[list[CustomerResult], SkuSummaryResult]:
    all_results: list[CustomerResult] = []

    for change in tier_changes:
        txns = fetch_transactions(client, sku_id, change.effective_date, change.customer_tier)
        if not txns:
            continue

        by_customer: dict[str, list[dict]] = defaultdict(list)
        for t in txns:
            by_customer[t["customer_id"]].append(t)

        for customer_id, customer_txns in by_customer.items():
            result = classify_customer_transactions(customer_txns, change, sku_id)
            if result is not None:
                all_results.append(result)

    summary = summarize_sku(sku_id, all_results)
    return all_results, summary


def run_pipeline(triggered_by: str = "manual") -> None:
    client = get_client()
    run_id = create_run(client, triggered_by)
    print(f"Started run {run_id}")

    try:
        changes = fetch_margin_changes(client)
        print(f"Found {len(changes)} margin changes")

        by_sku = group_changes_by_sku(changes)
        sku_ids = list(by_sku.keys())
        print(f"Processing {len(sku_ids)} SKUs")

        all_customer_results: list[CustomerResult] = []
        all_sku_summaries: list[SkuSummaryResult] = []

        for i in range(0, len(sku_ids), SKU_BATCH_SIZE):
            batch = sku_ids[i : i + SKU_BATCH_SIZE]
            batch_num = i // SKU_BATCH_SIZE + 1
            total_batches = (len(sku_ids) + SKU_BATCH_SIZE - 1) // SKU_BATCH_SIZE
            print(f"  Batch {batch_num}/{total_batches} ({len(batch)} SKUs)")

            for sku_id in batch:
                results, summary = process_sku(client, sku_id, by_sku[sku_id])
                all_customer_results.extend(results)
                all_sku_summaries.append(summary)

        print(f"Writing {len(all_customer_results)} customer rows, {len(all_sku_summaries)} SKU summaries")
        write_results(client, run_id, all_customer_results, all_sku_summaries)
        print(f"Run {run_id} completed successfully")

    except Exception as e:
        print(f"Run {run_id} failed: {e}", file=sys.stderr)
        fail_run(client, run_id, str(e))
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run pricing classification pipeline")
    parser.add_argument("--triggered-by", default="manual", choices=["manual", "schedule", "data_refresh"])
    args = parser.parse_args()
    run_pipeline(args.triggered_by)
