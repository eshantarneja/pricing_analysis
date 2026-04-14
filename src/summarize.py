from models import CustomerResult, SkuSummaryResult


def summarize_sku(sku_id: str, results: list[CustomerResult]) -> SkuSummaryResult:
    system = [r for r in results if r.classification == "system"]
    contract = [r for r in results if r.classification in ("contract_above", "contract_below")]

    return SkuSummaryResult(
        sku_id=sku_id,
        system_count=len(system),
        system_volume=sum(r.total_volume for r in system),
        system_lora_gp=sum(r.lora_incremental_gp for r in system),
        contract_count=len(contract),
        contract_volume=sum(r.total_volume for r in contract),
        contract_gp=sum(r.contract_gp for r in contract),
        total_lora_gp=sum(r.lora_incremental_gp for r in results),
        total_contract_gp=sum(r.contract_gp for r in results),
        total_customers=len(results),
    )
