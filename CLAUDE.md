# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Pricing classification pipeline for a food distributor. For every customer × SKU × tier that has a margin target, determines whether the customer follows system pricing or has contract/custom pricing, and computes GP attribution metrics (Lora incremental GP, GP at risk).

## Commands

```bash
# Setup
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"

# Run all tests
pytest -v

# Run unit tests only (no Supabase needed)
pytest tests/test_classify.py tests/test_summarize.py tests/test_types.py -v

# Run integration tests (requires .env with Supabase credentials)
pytest tests/test_integration.py -v -s

# Run the pipeline
PYTHONPATH=src python -m pipeline --triggered-by manual
```

## Architecture

Standalone Python pipeline that reads from Supabase, processes in-memory, writes results back.

**Flow:** `price_update_tracking` → fetch transactions per SKU×tier → classify each customer → roll up to SKU summary → atomic write to output tables.

**Source modules (all in `src/`):**
- `pipeline.py` — orchestrator: batches SKUs (5 at a time), coordinates fetch→classify→summarize→write
- `classify.py` — core business logic: classifies customer transactions as `system` or `contract`, computes GP math
- `summarize.py` — rolls up CustomerResults into one SkuSummaryResult per SKU
- `db.py` — all Supabase reads/writes (fetch_margin_changes, fetch_transactions, create_run, write_results)
- `models.py` — dataclasses: MarginChange, Transaction, CustomerResult, SkuSummaryResult

## Infrastructure

- **Database**: Supabase project "Siegel", dev branch (`capuyynbwijcavmurapz`)
- MCP tools available via `mcp__supabase__*` for direct DB operations
- `.env` file required with `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` (see `.env.example`)

**Input tables:** `core_transactions`, `core_customer`, `price_update_tracking`
**Output tables:** `pricing_run`, `pricing_customer_sku`, `pricing_sku_summary`

Frontend reads with `WHERE is_latest = true`. Each pipeline run marks previous rows as `is_latest = false` before inserting new ones.

## Key Business Rules

- **System**: ≥90% of transactions within 0.5% tolerance of target margin
- **Contract**: everything else
- **Sample**: avg_price < $1 → excluded entirely
- **Skip**: transactions where unit_cost ≤ 0 or gp_percent ≥ 1.0
- All margins are decimals (0.18 = 18%)
- `gp_percent = (unit_price - unit_cost) / unit_price`
- `lora_incremental_gp = Σ (actual_gp_per_unit - counterfactual_gp_per_unit) × qty`
- `counterfactual_gp_per_unit = unit_cost × old_margin / (1 - old_margin)`
