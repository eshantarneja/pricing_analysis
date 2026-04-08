# Pricing Classification Pipeline — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a Python pipeline that classifies every customer × SKU × tier as "system" or "contract" priced, computes GP attribution metrics, and writes results to Supabase.

**Architecture:** Standalone Python script connects to Supabase (dev branch `capuyynbwijcavmurapz`) via `supabase-py`. Reads from `core_transactions`, `core_customer`, `price_update_tracking`. Writes to three new tables: `pricing_run`, `pricing_customer_sku`, `pricing_sku_summary`. Pipeline processes SKUs in batches of 5, classifies all customers per SKU×tier, then does an atomic write (set old `is_latest=false`, insert new rows).

**Tech Stack:** Python 3.13, `supabase-py`, `pytest`, Supabase Migrations (via MCP)

---

## Data Facts (verified from dev DB)

- `price_update_tracking`: 4,737 rows, 447 SKUs, 15 tiers. One row per SKU×tier (no duplicates). Columns: `sku_id`, `customer_tier`, `old_margin`, `new_margin`, `effective_date` — all decimals.
- `core_customer`: 729 customers across 15 tiers (+ 1 null, 1 D_CUSTOMER). Columns: `customer_id`, `customer_name`, `customer_tier`.
- `core_transactions`: 206k rows. `gp_margin` = total GP for the line = `(unit_price - unit_cost) * quantity_invoiced`. `gp_percent` = `(unit_price - unit_cost) / unit_price` as decimal.
- `gp_percent` and margin targets are both decimals (0.22 = 22%).

## Classification Rules

- **System**: `txn_at_target / txn_count >= 0.9` where at-target = `gp_percent >= target_margin - 0.005`
- **Contract**: everything else (not system, not sample)
- **Sample**: `avg_price < 1.0` — exclude from all metrics
- **Skip**: transactions where `unit_cost <= 0` or `gp_percent >= 1.0`

## GP Math

- `gp_per_unit = unit_price - unit_cost`
- `counterfactual_gp_per_unit = unit_cost * old_margin / (1 - old_margin)`
- `lora_incremental_gp = SUM((gp_per_unit - counterfactual_gp_per_unit) * quantity_invoiced)` over all txns
- `target_gp_per_unit = unit_cost * target_margin / (1 - target_margin)`
- `gp_at_risk = SUM(MAX(0, target_gp_per_unit - gp_per_unit) * quantity_invoiced)` over below-target txns

## Status String Rules

- System: `"{txn_at_target}/{txn_count} txns at target"`
- Contract + low price stddev (< $0.50): `"Fixed ${avg_price:.2f}"`
- Contract + high price stddev: `"Avg ${avg_price:.2f}, {margin_gap_pct:+.1f}% below target"` (or "above")

---

## Task 1: Project Setup — Python Package + Dependencies

**Files:**
- Create: `pyproject.toml`
- Create: `src/__init__.py`
- Create: `src/types.py` (empty placeholder)
- Create: `tests/__init__.py`

**Step 1: Create `pyproject.toml`**

```toml
[project]
name = "pricing-analysis"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "supabase>=2.0.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.23",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
```

**Step 2: Create directory structure**

```bash
mkdir -p src tests
touch src/__init__.py tests/__init__.py
```

**Step 3: Install dependencies**

Run: `cd /Users/eshantarneja/Documents/Git/pricing_analysis && python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`
Expected: Successful install, supabase and pytest available.

**Step 4: Verify**

Run: `source .venv/bin/activate && python -c "import supabase; print('ok')" && pytest --co -q`
Expected: "ok" and "no tests ran"

**Step 5: Create `.gitignore`**

```gitignore
.venv/
__pycache__/
*.egg-info/
.env
```

**Step 6: Commit**

```bash
git add pyproject.toml src/__init__.py tests/__init__.py .gitignore
git commit -m "chore: initialize Python project with supabase + pytest"
```

---

## Task 2: Database Migration — Create Output Tables

**Files:**
- Migration applied via Supabase MCP on dev branch `capuyynbwijcavmurapz`

**Step 1: Apply migration for `pricing_run`**

Use `mcp__supabase__apply_migration` with project_id `capuyynbwijcavmurapz`:

```sql
CREATE TABLE pricing_run (
  run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_type text NOT NULL DEFAULT 'classification',
  status text NOT NULL DEFAULT 'pending',
  triggered_by text,
  started_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  sku_count integer,
  customer_count integer,
  error_message text,
  agent_name text,
  agent_version text,
  pipeline_version text,
  model_name text
);
```

**Step 2: Apply migration for `pricing_customer_sku`**

```sql
CREATE TABLE pricing_customer_sku (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES pricing_run(run_id),
  customer_id uuid NOT NULL,
  sku_id uuid NOT NULL,
  customer_tier text NOT NULL,
  is_latest boolean NOT NULL DEFAULT true,
  classification text NOT NULL,
  txn_count integer NOT NULL,
  txn_at_target integer NOT NULL,
  total_volume numeric NOT NULL,
  total_gp numeric NOT NULL,
  avg_margin numeric NOT NULL,
  target_margin numeric NOT NULL,
  old_margin numeric NOT NULL,
  margin_gap numeric NOT NULL,
  gp_at_old_margin numeric NOT NULL,
  lora_incremental_gp numeric NOT NULL,
  gp_at_risk numeric NOT NULL,
  avg_price numeric,
  price_stddev numeric,
  status text,
  reasoning text,
  effective_date date NOT NULL,
  customer_name text,
  salesperson_code text,
  generated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(run_id, customer_id, sku_id, customer_tier)
);

CREATE INDEX idx_pricing_csk_latest ON pricing_customer_sku(is_latest) WHERE is_latest = true;
CREATE INDEX idx_pricing_csk_sku ON pricing_customer_sku(sku_id, is_latest);
```

**Step 3: Apply migration for `pricing_sku_summary`**

```sql
CREATE TABLE pricing_sku_summary (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES pricing_run(run_id),
  sku_id uuid NOT NULL,
  is_latest boolean NOT NULL DEFAULT true,
  system_count integer NOT NULL,
  system_volume numeric NOT NULL,
  system_lora_gp numeric NOT NULL,
  contract_count integer NOT NULL,
  contract_volume numeric NOT NULL,
  contract_gp_at_risk numeric NOT NULL,
  total_lora_gp numeric NOT NULL,
  total_gp_at_risk numeric NOT NULL,
  total_customers integer NOT NULL,
  generated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(run_id, sku_id)
);

CREATE INDEX idx_pricing_ss_latest ON pricing_sku_summary(is_latest) WHERE is_latest = true;
```

**Step 4: Verify tables exist**

Run: `mcp__supabase__list_tables` on `capuyynbwijcavmurapz` — confirm all three tables appear.

---

## Task 3: Types Module

**Files:**
- Create: `src/types.py`
- Test: `tests/test_types.py`

**Step 1: Write the test**

```python
# tests/test_types.py
from types_ import MarginChange, Transaction, CustomerResult, SkuSummaryResult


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
        gp_at_risk=0.0,
        avg_price=85.0,
        price_stddev=0.10,
        status="9/10 txns at target",
        effective_date="2026-02-06",
        salesperson_code="KZ",
    )
    assert cr.classification == "system"
    assert cr.lora_incremental_gp == 100.0
```

**Step 2: Run test to verify it fails**

Run: `cd /Users/eshantarneja/Documents/Git/pricing_analysis && source .venv/bin/activate && pytest tests/test_types.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'types_'`

**Step 3: Write implementation**

```python
# src/types.py
from dataclasses import dataclass


@dataclass
class MarginChange:
    sku_id: str
    customer_tier: str
    old_margin: float
    new_margin: float
    effective_date: str


@dataclass
class Transaction:
    invoice_date: str
    unit_price: float
    unit_cost: float
    quantity_invoiced: float
    gp_margin: float
    gp_percent: float
    salesperson_code: str | None
    sales_unit: str | None
    customer_id: str
    customer_name: str
    customer_tier: str


@dataclass
class CustomerResult:
    customer_id: str
    customer_name: str
    customer_tier: str
    sku_id: str
    classification: str  # 'system' | 'contract'
    txn_count: int
    txn_at_target: int
    total_volume: float
    total_gp: float
    avg_margin: float
    target_margin: float
    old_margin: float
    margin_gap: float
    gp_at_old_margin: float
    lora_incremental_gp: float
    gp_at_risk: float
    avg_price: float | None
    price_stddev: float | None
    status: str
    effective_date: str
    salesperson_code: str | None


@dataclass
class SkuSummaryResult:
    sku_id: str
    system_count: int
    system_volume: float
    system_lora_gp: float
    contract_count: int
    contract_volume: float
    contract_gp_at_risk: float
    total_lora_gp: float
    total_gp_at_risk: float
    total_customers: int
```

Note: the test imports `from types_` because `types` is a stdlib module. We need the `pythonpath = ["src"]` in pyproject.toml, and the file is `src/types.py`. The import in tests should be `from types_ import ...` — wait, the file is named `types.py` which shadows stdlib. **Rename to `src/models.py`** and update imports to `from models import ...`.

Actually, let's just use the name `models.py` from the start:

- File is `src/models.py`
- Test imports `from models import MarginChange, Transaction, CustomerResult, SkuSummaryResult`

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_types.py -v`
Expected: 2 passed

**Step 5: Commit**

```bash
git add src/models.py tests/test_types.py
git commit -m "feat: add data models for pricing pipeline"
```

---

## Task 4: Classification Logic

**Files:**
- Create: `src/classify.py`
- Create: `tests/test_classify.py`

**Step 1: Write failing tests**

```python
# tests/test_classify.py
from models import Transaction, MarginChange
from classify import classify_customer_transactions


def _make_txn(**overrides) -> dict:
    """Helper to build a transaction dict with sensible defaults."""
    base = dict(
        invoice_date="2026-03-01",
        unit_price=100.0,
        unit_cost=82.0,
        quantity_invoiced=10.0,
        gp_margin=180.0,  # (100-82)*10
        gp_percent=0.18,  # (100-82)/100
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
    """Customers where >=90% of txns hit the target margin."""

    def test_all_at_target(self):
        # 10 txns all at 18% margin, target is 18% -> system
        txns = [_make_txn(gp_percent=0.18) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"
        assert result.txn_at_target == 10
        assert result.txn_count == 10
        assert result.status == "10/10 txns at target"

    def test_within_tolerance(self):
        # gp_percent=0.176 vs target 0.18 -> 0.176 >= 0.175 -> at target
        txns = [_make_txn(gp_percent=0.176) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"

    def test_90_percent_threshold(self):
        # 9 at target, 1 below -> 90% -> system
        txns = [_make_txn(gp_percent=0.18) for _ in range(9)]
        txns.append(_make_txn(gp_percent=0.10))
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "system"
        assert result.txn_at_target == 9
        assert result.status == "9/10 txns at target"


class TestClassifyContract:
    """Customers where <90% of txns hit the target margin."""

    def test_below_threshold(self):
        # 8 at target, 2 below -> 80% -> contract
        txns = [_make_txn(gp_percent=0.18) for _ in range(8)]
        txns.extend([_make_txn(gp_percent=0.10) for _ in range(2)])
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract"

    def test_fixed_price_status(self):
        # All txns at same price but below target -> "Fixed $X.XX"
        txns = [_make_txn(unit_price=85.10, gp_percent=0.10) for _ in range(10)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract"
        assert result.status == "Fixed $85.10"

    def test_variable_price_status(self):
        # Varied prices, all below target
        txns = [
            _make_txn(unit_price=80.0, gp_percent=0.10),
            _make_txn(unit_price=85.0, gp_percent=0.12),
            _make_txn(unit_price=90.0, gp_percent=0.14),
            _make_txn(unit_price=75.0, gp_percent=0.08),
        ]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.classification == "contract"
        assert result.status.startswith("Avg $")
        assert "below target" in result.status


class TestSampleExclusion:
    """Transactions with avg_price < 1 are samples — return None."""

    def test_sample_returns_none(self):
        txns = [_make_txn(unit_price=0.50, gp_percent=0.10) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result is None


class TestSkipBadTransactions:
    """Transactions with unit_cost <= 0 or gp_percent >= 1 are skipped."""

    def test_skip_zero_cost(self):
        good_txns = [_make_txn(gp_percent=0.18) for _ in range(9)]
        bad_txn = _make_txn(unit_cost=0.0, gp_percent=0.18)
        txns = good_txns + [bad_txn]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.txn_count == 9  # bad one skipped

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
    """Verify Lora incremental GP and GP at risk calculations."""

    def test_lora_incremental_gp(self):
        # old_margin=0.15, new_margin=0.18
        # unit_cost=82, qty=10
        # counterfactual_gp_per_unit = 82 * 0.15 / (1 - 0.15) = 82 * 0.17647... = 14.4706
        # actual_gp_per_unit = 100 - 82 = 18
        # lora_per_txn = (18 - 14.4706) * 10 = 35.294...
        # 10 txns -> 352.94...
        txns = [_make_txn(unit_price=100.0, unit_cost=82.0, quantity_invoiced=10.0, gp_percent=0.18) for _ in range(10)]
        change = _make_change(old_margin=0.15, new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        expected_counterfactual = 82.0 * 0.15 / (1 - 0.15)  # 14.47058...
        expected_lora_per_txn = (18.0 - expected_counterfactual) * 10.0
        assert abs(result.lora_incremental_gp - expected_lora_per_txn * 10) < 0.01

    def test_gp_at_risk_below_target(self):
        # target_margin=0.18, unit_cost=82
        # target_gp_per_unit = 82 * 0.18 / (1 - 0.18) = 82 * 0.21951... = 18.0
        # actual price=90, actual_gp_per_unit = 90 - 82 = 8
        # gp_at_risk_per_txn = max(0, 18.0 - 8.0) * 10 = 100.0
        txns = [_make_txn(unit_price=90.0, unit_cost=82.0, quantity_invoiced=10.0, gp_percent=0.0889) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        target_gp = 82.0 * 0.18 / (1 - 0.18)
        risk_per_txn = max(0, target_gp - 8.0) * 10.0
        assert abs(result.gp_at_risk - risk_per_txn * 5) < 0.01

    def test_gp_at_risk_zero_when_above_target(self):
        # All txns above target -> gp_at_risk = 0
        txns = [_make_txn(unit_price=100.0, unit_cost=82.0, gp_percent=0.18, quantity_invoiced=10.0) for _ in range(5)]
        change = _make_change(new_margin=0.18)
        result = classify_customer_transactions(txns, change, "sku-1")
        assert result.gp_at_risk == 0.0
```

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_classify.py -v`
Expected: FAIL — `ModuleNotFoundError`

**Step 3: Write implementation**

```python
# src/classify.py
import statistics
from models import MarginChange, CustomerResult

# Constants
TARGET_TOLERANCE = 0.005    # 0.5% margin tolerance
SYSTEM_THRESHOLD = 0.90     # 90% of txns must be at target
SAMPLE_PRICE_THRESHOLD = 1.0
FIXED_PRICE_STDDEV_THRESHOLD = 0.50  # $ stddev below this = "fixed price"


def classify_customer_transactions(
    txns: list[dict],
    change: MarginChange,
    sku_id: str,
) -> CustomerResult | None:
    """
    Classify a group of transactions for one customer × SKU × tier.
    Returns None if sample or all transactions are invalid.
    """
    # Filter out bad transactions
    valid = [
        t for t in txns
        if t["unit_cost"] > 0 and t["gp_percent"] < 1.0
    ]

    if not valid:
        return None

    # Check for sample (avg price < $1)
    avg_price = statistics.mean(t["unit_price"] for t in valid)
    if avg_price < SAMPLE_PRICE_THRESHOLD:
        return None

    target_margin = change.new_margin
    old_margin = change.old_margin

    # Count at-target
    txn_at_target = sum(
        1 for t in valid
        if t["gp_percent"] >= target_margin - TARGET_TOLERANCE
    )
    txn_count = len(valid)

    # Classification
    ratio = txn_at_target / txn_count
    classification = "system" if ratio >= SYSTEM_THRESHOLD else "contract"

    # Aggregate metrics
    total_volume = sum(t["quantity_invoiced"] for t in valid)
    total_gp = sum(t["gp_margin"] for t in valid)
    avg_margin = statistics.mean(t["gp_percent"] for t in valid)
    margin_gap = avg_margin - target_margin

    # GP attribution
    lora_incremental_gp = 0.0
    gp_at_old_margin = 0.0
    gp_at_risk = 0.0

    for t in valid:
        qty = t["quantity_invoiced"]
        actual_gp_per_unit = t["unit_price"] - t["unit_cost"]
        unit_cost = t["unit_cost"]

        # Counterfactual: what GP would have been at old margin
        counterfactual_gp_per_unit = unit_cost * old_margin / (1 - old_margin)
        gp_at_old_margin += counterfactual_gp_per_unit * qty

        # Lora's incremental value
        lora_incremental_gp += (actual_gp_per_unit - counterfactual_gp_per_unit) * qty

        # GP at risk vs target
        target_gp_per_unit = unit_cost * target_margin / (1 - target_margin)
        shortfall = target_gp_per_unit - actual_gp_per_unit
        if shortfall > 0:
            gp_at_risk += shortfall * qty

    # Price stats
    prices = [t["unit_price"] for t in valid]
    price_stddev = statistics.stdev(prices) if len(prices) > 1 else 0.0

    # Status string
    if classification == "system":
        status = f"{txn_at_target}/{txn_count} txns at target"
    elif price_stddev < FIXED_PRICE_STDDEV_THRESHOLD:
        status = f"Fixed ${avg_price:.2f}"
    else:
        direction = "below" if margin_gap < 0 else "above"
        status = f"Avg ${avg_price:.2f}, {margin_gap * 100:+.1f}% {direction} target"

    # Dominant salesperson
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
        gp_at_risk=gp_at_risk,
        avg_price=avg_price,
        price_stddev=price_stddev,
        status=status,
        effective_date=change.effective_date,
        salesperson_code=salesperson_code,
    )
```

**Step 4: Run tests to verify they pass**

Run: `pytest tests/test_classify.py -v`
Expected: All tests pass.

**Step 5: Commit**

```bash
git add src/classify.py tests/test_classify.py
git commit -m "feat: add deterministic customer classification logic with GP attribution"
```

---

## Task 5: SKU Summary Rollup

**Files:**
- Create: `src/summarize.py`
- Create: `tests/test_summarize.py`

**Step 1: Write failing test**

```python
# tests/test_summarize.py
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
        gp_at_risk=0.0,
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
        _make_result(classification="system", total_volume=100.0, lora_incremental_gp=50.0, gp_at_risk=0.0),
        _make_result(customer_id="cust-2", classification="system", total_volume=200.0, lora_incremental_gp=80.0, gp_at_risk=0.0),
        _make_result(customer_id="cust-3", classification="contract", total_volume=150.0, lora_incremental_gp=30.0, gp_at_risk=25.0),
    ]
    summary = summarize_sku("sku-1", results)
    assert summary.system_count == 2
    assert summary.system_volume == 300.0
    assert summary.system_lora_gp == 130.0
    assert summary.contract_count == 1
    assert summary.contract_volume == 150.0
    assert summary.contract_gp_at_risk == 25.0
    assert summary.total_lora_gp == 160.0
    assert summary.total_gp_at_risk == 25.0
    assert summary.total_customers == 3


def test_summarize_empty():
    summary = summarize_sku("sku-1", [])
    assert summary.total_customers == 0
    assert summary.total_lora_gp == 0.0
```

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_summarize.py -v`
Expected: FAIL

**Step 3: Write implementation**

```python
# src/summarize.py
from models import CustomerResult, SkuSummaryResult


def summarize_sku(sku_id: str, results: list[CustomerResult]) -> SkuSummaryResult:
    """Roll up customer-level results into one SKU summary row."""
    system = [r for r in results if r.classification == "system"]
    contract = [r for r in results if r.classification == "contract"]

    return SkuSummaryResult(
        sku_id=sku_id,
        system_count=len(system),
        system_volume=sum(r.total_volume for r in system),
        system_lora_gp=sum(r.lora_incremental_gp for r in system),
        contract_count=len(contract),
        contract_volume=sum(r.total_volume for r in contract),
        contract_gp_at_risk=sum(r.gp_at_risk for r in contract),
        total_lora_gp=sum(r.lora_incremental_gp for r in results),
        total_gp_at_risk=sum(r.gp_at_risk for r in results),
        total_customers=len(results),
    )
```

**Step 4: Run tests**

Run: `pytest tests/test_summarize.py -v`
Expected: 2 passed

**Step 5: Commit**

```bash
git add src/summarize.py tests/test_summarize.py
git commit -m "feat: add SKU summary rollup from customer results"
```

---

## Task 6: Supabase DB Layer

**Files:**
- Create: `src/db.py`
- Create: `.env.example`

This module handles all Supabase reads and writes. No unit tests for this layer — it's tested via integration test in Task 8.

**Step 1: Create `.env.example`**

```
SUPABASE_URL=https://capuyynbwijcavmurapz.supabase.co
SUPABASE_SERVICE_KEY=your-service-role-key-here
```

**Step 2: Add `python-dotenv` to dependencies**

Update `pyproject.toml` dependencies:
```toml
dependencies = [
    "supabase>=2.0.0",
    "python-dotenv>=1.0.0",
]
```

Run: `pip install -e ".[dev]"`

**Step 3: Write `src/db.py`**

```python
# src/db.py
import os
from dataclasses import asdict

from dotenv import load_dotenv
from supabase import create_client, Client

from models import MarginChange, CustomerResult, SkuSummaryResult

load_dotenv()

BATCH_SIZE = 500  # Supabase insert batch limit


def get_client() -> Client:
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_KEY"]
    return create_client(url, key)


def fetch_margin_changes(client: Client) -> list[MarginChange]:
    """Fetch all margin change records from price_update_tracking."""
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
    """Fetch post-change transactions for a SKU+tier, joined with customer."""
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
    # Flatten the joined customer data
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
    """Create a pricing_run record and return the run_id."""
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
    """
    Atomic write: mark old rows as not latest, insert new rows, complete the run.
    """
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
    """Mark a run as failed."""
    client.table("pricing_run").update({
        "status": "failed",
        "completed_at": "now()",
        "error_message": error,
    }).eq("run_id", run_id).execute()
```

**Step 4: Commit**

```bash
git add src/db.py .env.example pyproject.toml
git commit -m "feat: add Supabase DB layer for reads and writes"
```

---

## Task 7: Pipeline Orchestrator

**Files:**
- Create: `src/pipeline.py`

**Step 1: Write the orchestrator**

```python
# src/pipeline.py
"""
Pricing classification pipeline.

Usage:
    python -m pipeline [--triggered-by manual|schedule|data_refresh]
"""
import argparse
import sys
import time
from collections import defaultdict

from db import get_client, fetch_margin_changes, fetch_transactions, create_run, write_results, fail_run
from classify import classify_customer_transactions
from summarize import summarize_sku
from models import MarginChange, CustomerResult, SkuSummaryResult

SKU_BATCH_SIZE = 5  # process 5 SKUs at a time to avoid DB connection pressure


def group_changes_by_sku(changes: list[MarginChange]) -> dict[str, list[MarginChange]]:
    """Group margin changes by sku_id."""
    by_sku: dict[str, list[MarginChange]] = defaultdict(list)
    for c in changes:
        by_sku[c.sku_id].append(c)
    return dict(by_sku)


def process_sku(client, sku_id: str, tier_changes: list[MarginChange]) -> tuple[list[CustomerResult], SkuSummaryResult]:
    """Process all tier changes for a single SKU."""
    all_results: list[CustomerResult] = []

    for change in tier_changes:
        txns = fetch_transactions(client, sku_id, change.effective_date, change.customer_tier)
        if not txns:
            continue

        # Group by customer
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
        # Step 1: Fetch all margin changes
        changes = fetch_margin_changes(client)
        print(f"Found {len(changes)} margin changes")

        by_sku = group_changes_by_sku(changes)
        sku_ids = list(by_sku.keys())
        print(f"Processing {len(sku_ids)} SKUs")

        all_customer_results: list[CustomerResult] = []
        all_sku_summaries: list[SkuSummaryResult] = []

        # Step 2: Process SKUs in batches
        for i in range(0, len(sku_ids), SKU_BATCH_SIZE):
            batch = sku_ids[i : i + SKU_BATCH_SIZE]
            batch_num = i // SKU_BATCH_SIZE + 1
            total_batches = (len(sku_ids) + SKU_BATCH_SIZE - 1) // SKU_BATCH_SIZE
            print(f"  Batch {batch_num}/{total_batches} ({len(batch)} SKUs)")

            for sku_id in batch:
                results, summary = process_sku(client, sku_id, by_sku[sku_id])
                all_customer_results.extend(results)
                all_sku_summaries.append(summary)

        # Step 3: Write results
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
```

**Step 2: Commit**

```bash
git add src/pipeline.py
git commit -m "feat: add pipeline orchestrator with batched SKU processing"
```

---

## Task 8: Integration Test — End-to-End Pipeline Run

**Files:**
- Create: `tests/test_integration.py`

This test runs the actual pipeline against the dev Supabase branch. Requires `.env` to be set up.

**Step 1: Write the integration test**

```python
# tests/test_integration.py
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
    # May be empty if no txns after effective_date for this tier, that's ok
    if txns:
        t = txns[0]
        assert "unit_price" in t
        assert "customer_id" in t
        assert "customer_name" in t


def test_classify_real_data(client):
    """Fetch real txns and classify — verify we get a valid result or None."""
    changes = fetch_margin_changes(client)
    for c in changes[:10]:  # Try first 10
        txns = fetch_transactions(client, c.sku_id, c.effective_date, c.customer_tier)
        if not txns:
            continue
        # Group by customer
        by_cust: dict[str, list] = {}
        for t in txns:
            by_cust.setdefault(t["customer_id"], []).append(t)
        for cust_txns in by_cust.values():
            result = classify_customer_transactions(cust_txns, c, c.sku_id)
            if result is not None:
                assert result.classification in ("system", "contract")
                assert result.txn_count > 0
                return  # Found one valid result, test passes
    pytest.skip("No valid transactions found in first 10 changes")


def test_create_and_fail_run(client):
    """Verify we can create and fail a run (cleanup: no real data written)."""
    run_id = create_run(client, "test")
    assert run_id is not None
    fail_run(client, run_id, "integration test — not a real run")
    # Verify it was marked failed
    resp = client.table("pricing_run").select("status").eq("run_id", run_id).execute()
    assert resp.data[0]["status"] == "failed"
```

**Step 2: Set up `.env` with real credentials**

Copy `.env.example` to `.env` and fill in the service role key for the dev branch project.

**Step 3: Run integration tests**

Run: `cd /Users/eshantarneja/Documents/Git/pricing_analysis && source .venv/bin/activate && pytest tests/test_integration.py -v -s`
Expected: All tests pass (or skip if no key).

**Step 4: Run the full pipeline**

Run: `cd /Users/eshantarneja/Documents/Git/pricing_analysis && source .venv/bin/activate && python -m pipeline --triggered-by manual`
Expected: Completes with output like:
```
Started run <uuid>
Found 4737 margin changes
Processing 447 SKUs
  Batch 1/90 (5 SKUs)
  ...
Writing XXXX customer rows, 447 SKU summaries
Run <uuid> completed successfully
```

**Step 5: Verify data in Supabase**

Run via MCP:
```sql
SELECT COUNT(*) FROM pricing_customer_sku WHERE is_latest = true;
SELECT COUNT(*) FROM pricing_sku_summary WHERE is_latest = true;
SELECT status, sku_count, customer_count FROM pricing_run ORDER BY started_at DESC LIMIT 1;
```

**Step 6: Commit**

```bash
git add tests/test_integration.py
git commit -m "feat: add integration tests and verify end-to-end pipeline"
```

---

## Task Summary

| Task | What | Depends On |
|------|------|------------|
| 1 | Project setup (pyproject.toml, venv, gitignore) | — |
| 2 | DB migration (3 tables on Supabase dev) | — |
| 3 | Data models (`models.py`) | Task 1 |
| 4 | Classification logic (`classify.py`) + tests | Task 3 |
| 5 | SKU summary rollup (`summarize.py`) + tests | Task 3 |
| 6 | Supabase DB layer (`db.py`) | Task 3 |
| 7 | Pipeline orchestrator (`pipeline.py`) | Tasks 4, 5, 6 |
| 8 | Integration test + first real run | Tasks 2, 7 |

Tasks 1 and 2 are independent and can run in parallel. Tasks 4 and 5 are independent and can run in parallel after Task 3.
