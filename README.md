# Pricing Analysis Pipeline

Deterministic pricing classification pipeline for Siegel Distributing. Classifies every customer × SKU × tier as system-priced or contract-priced, and computes GP attribution metrics.

## What it does

For each SKU with a margin target in `price_update_tracking`:
1. Fetches all post-change transactions per customer
2. Classifies each customer as `system`, `contract_above`, or `contract_below`
3. Computes Lora incremental GP (value created by the margin change) and contract GP (deviation from target)
4. Writes results to `pricing_customer_sku` and `pricing_sku_summary`

## Classifications

| Classification | Meaning |
|---|---|
| `system` | ≥90% of transactions within tolerance of target margin |
| `contract_above` | Custom pricing, margin above target (making extra GP) |
| `contract_below` | Custom pricing, margin below target (leaving GP on the table) |

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# Edit .env with Supabase credentials
```

## Run

```bash
# Run the pipeline
PYTHONPATH=src python -m pipeline --triggered-by manual

# Run tests
pytest -v
```

## Output Tables

All tables use `is_latest = true` for the current run's data.

**`pricing_run`** — one row per pipeline execution (status, timing, counts).

**`pricing_customer_sku`** — one row per customer × SKU × tier. Key fields:
- `classification` — `system`, `contract_above`, or `contract_below`
- `lora_incremental_gp` — GP impact vs. old margin (price effect of the change)
- `contract_gp` — GP vs. target: positive = above, negative = below (0 for system)
- `status` — human-readable summary (e.g. "9/10 txns at target", "Fixed $85.10")

**`pricing_sku_summary`** — one row per SKU, rolled up from customer rows.
