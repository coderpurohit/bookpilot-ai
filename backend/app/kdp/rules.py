"""KDP rules: bundled verified values, optionally overridden by the user."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..database import session_scope
from ..models import AppSetting

RULES_PATH = Path(__file__).with_name("kdp_rules.json")
OVERRIDE_KEY = "kdp_rules_override"


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_rules() -> dict:
    rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    with session_scope() as db:
        s = db.get(AppSetting, OVERRIDE_KEY)
        if s and isinstance(s.value, dict):
            rules = _merge(copy.deepcopy(rules), s.value)
            rules["_overridden"] = True
    return rules


def week_start(now: datetime | None = None) -> datetime:
    """Most recent Sunday 00:00 UTC (KDP's weekly reset)."""
    now = now or datetime.now(timezone.utc)
    days_since_sunday = (now.weekday() + 1) % 7  # Monday=0 → 1 … Sunday=6 → 0
    start = (now - timedelta(days=days_since_sunday)).replace(hour=0, minute=0, second=0, microsecond=0)
    return start


def min_price_35(rules: dict, size_bytes: int) -> float:
    mb = size_bytes / (1024 * 1024)
    for limit, price in rules["pricing_usd"]["royalty_35"]["min_by_file_size_mb"]:
        if limit is None or mb < limit:
            return price
    return 2.99


def delivery_cost(rules: dict, size_bytes: int) -> float:
    return round(max(0.01, size_bytes / (1024 * 1024) * rules["pricing_usd"]["delivery_cost_per_mb"]), 2)


def estimate_royalty(rules: dict, price: float, plan: str, size_bytes: int) -> float:
    if plan == "70":
        return round(max(0.0, (price - delivery_cost(rules, size_bytes)) * 0.70), 2)
    return round(price * 0.35, 2)
