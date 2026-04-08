# src/db.py
import os
from dotenv import load_dotenv
from supabase import create_client, Client
from models import MarginChange, CustomerResult, SkuSummaryResult

load_dotenv()

BATCH_SIZE = 500


def get_client() -> Client:
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_KEY"]
    return create_client(url, key)


def fetch_margin_changes(client: Client) -> list[MarginChange]:
    resp = client.table("price_update_tracking").select(
        "sku_id, customer_tier, old_margin, new_margin, effective_date"
    ).execute()
    return [
        MarginChange(
            sku_id=r["sku_id"],
            customer_tier=r["customer_tier"],
            old_margin=float(r["old_margin"]),
            new_margin=float(r["new_margin"]),
            effective_date=r["effective_date"],
        )
        for r in resp.data
    ]


def fetch_transactions(
    client: Client, sku_id: str, effective_date: str, customer_tier: str
) -> list[dict]:
    resp = (
        client.table("core_transactions")
        .select(
            "invoice_date, unit_price, unit_cost, quantity_invoiced, "
            "gp_margin, gp_percent, salesperson_code, sales_unit, "
            "customer_id, core_customer!inner(customer_id, customer_name, customer_tier)"
        )
        .eq("sku_id", sku_id)
        .gte("invoice_date", effective_date)
        .eq("core_customer.customer_tier", customer_tier)
        .execute()
    )
    txns = []
    for r in resp.data:
        cust = r["core_customer"]
        txns.append({
            "invoice_date": r["invoice_date"],
            "unit_price": float(r["unit_price"]) if r["unit_price"] else 0,
            "unit_cost": float(r["unit_cost"]) if r["unit_cost"] else 0,
            "quantity_invoiced": float(r["quantity_invoiced"]) if r["quantity_invoiced"] else 0,
            "gp_margin": float(r["gp_margin"]) if r["gp_margin"] else 0,
            "gp_percent": float(r["gp_percent"]) if r["gp_percent"] else 0,
            "salesperson_code": r["salesperson_code"],
            "sales_unit": r["sales_unit"],
            "customer_id": cust["customer_id"],
            "customer_name": cust["customer_name"],
            "customer_tier": cust["customer_tier"],
        })
    return txns


def create_run(client: Client, triggered_by: str = "manual") -> str:
    resp = (
        client.table("pricing_run")
        .insert({
            "status": "running",
            "triggered_by": triggered_by,
            "agent_name": "pricing-classifier",
            "agent_version": "0.1.0",
            "pipeline_version": "1",
        })
        .execute()
    )
    return resp.data[0]["run_id"]


def write_results(
    client: Client,
    run_id: str,
    customer_results: list[CustomerResult],
    sku_summaries: list[SkuSummaryResult],
) -> None:
    # Mark old rows as not latest
    client.table("pricing_customer_sku").update(
        {"is_latest": False}
    ).eq("is_latest", True).execute()

    client.table("pricing_sku_summary").update(
        {"is_latest": False}
    ).eq("is_latest", True).execute()

    # Insert customer results in batches
    for i in range(0, len(customer_results), BATCH_SIZE):
        batch = customer_results[i : i + BATCH_SIZE]
        rows = [
            {
                "run_id": run_id,
                "customer_id": r.customer_id,
                "sku_id": r.sku_id,
                "customer_tier": r.customer_tier,
                "is_latest": True,
                "classification": r.classification,
                "txn_count": r.txn_count,
                "txn_at_target": r.txn_at_target,
                "total_volume": float(r.total_volume),
                "total_gp": float(r.total_gp),
                "avg_margin": float(r.avg_margin),
                "target_margin": float(r.target_margin),
                "old_margin": float(r.old_margin),
                "margin_gap": float(r.margin_gap),
                "gp_at_old_margin": float(r.gp_at_old_margin),
                "lora_incremental_gp": float(r.lora_incremental_gp),
                "gp_at_risk": float(r.gp_at_risk),
                "avg_price": float(r.avg_price) if r.avg_price is not None else None,
                "price_stddev": float(r.price_stddev) if r.price_stddev is not None else None,
                "status": r.status,
                "reasoning": None,
                "effective_date": r.effective_date,
                "customer_name": r.customer_name,
                "salesperson_code": r.salesperson_code,
            }
            for r in batch
        ]
        client.table("pricing_customer_sku").insert(rows).execute()

    # Insert SKU summaries
    summary_rows = [
        {
            "run_id": run_id,
            "sku_id": s.sku_id,
            "is_latest": True,
            "system_count": s.system_count,
            "system_volume": float(s.system_volume),
            "system_lora_gp": float(s.system_lora_gp),
            "contract_count": s.contract_count,
            "contract_volume": float(s.contract_volume),
            "contract_gp_at_risk": float(s.contract_gp_at_risk),
            "total_lora_gp": float(s.total_lora_gp),
            "total_gp_at_risk": float(s.total_gp_at_risk),
            "total_customers": s.total_customers,
        }
        for s in sku_summaries
    ]
    for i in range(0, len(summary_rows), BATCH_SIZE):
        batch = summary_rows[i : i + BATCH_SIZE]
        client.table("pricing_sku_summary").insert(batch).execute()

    # Complete the run
    client.table("pricing_run").update({
        "status": "completed",
        "completed_at": "now()",
        "sku_count": len(sku_summaries),
        "customer_count": len(customer_results),
    }).eq("run_id", run_id).execute()


def fail_run(client: Client, run_id: str, error: str) -> None:
    client.table("pricing_run").update({
        "status": "failed",
        "completed_at": "now()",
        "error_message": error,
    }).eq("run_id", run_id).execute()
