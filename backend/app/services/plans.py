"""Plan / limit / model configuration (configurable, never hard-coded in the client)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from ..config import get_settings

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "plans.default.json"

FREE = "free"
PRO = "pro"
ENTITLEMENT_FREE = "ENTITLEMENT_FREE"
ENTITLEMENT_PRO = "ENTITLEMENT_PRO"


@lru_cache
def plan_config() -> dict:
    path = get_settings().plan_config_path or DEFAULT_PATH
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for tier in (FREE, PRO):
        assert tier in cfg["tiers"], f"plan config missing tier {tier}"
    return cfg


def tier_for(entitlement: str) -> str:
    return PRO if entitlement == ENTITLEMENT_PRO else FREE


def limits(tier: str) -> dict:
    return plan_config()["tiers"][tier]["limits"]


def features(tier: str) -> dict:
    return plan_config()["tiers"][tier]["features"]


def model_for(tier: str, purpose: str) -> str:
    from ..config import get_settings
    if get_settings().ai_model:
        return get_settings().ai_model
    models = plan_config()["tiers"][tier]["models"]
    return models.get(purpose) or models["chat"]


def accepted_products() -> set[str]:
    return set(plan_config()["accepted_product_ids"])


def price_micro_usd(model: str, tokens_in: int, tokens_out: int) -> int:
    p = plan_config().get("model_prices_usd_per_million_tokens", {}).get(model)
    if not p:
        return 0
    return int(tokens_in * p["input"] + tokens_out * p["output"])  # USD per 1M tokens == micro-USD per token
