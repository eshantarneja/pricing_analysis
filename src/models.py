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
    contract_gp: float  # positive = above target, negative = below target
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
    contract_gp: float  # sum of contract_gp for contract customers
    total_lora_gp: float
    total_contract_gp: float  # sum of contract_gp for all customers
    total_customers: int
