"""The wallet/loop variables docker-compose.yml passes to the container must stay true: real settings, same defaults."""
import re
from pathlib import Path

from app_base.core.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "DIDDI_SHOP_"
WALLET_AND_LOOPS = {
    "SELLER_FUNDS_HOLD_HOURS", "SELLER_MIN_WITHDRAWAL_XOF", "SELLER_WITHDRAWAL_FEE_XOF",
    "SELLER_WITHDRAWAL_QUOTE_TTL_SECONDS", "WITHDRAWAL_RECONCILIATION_INTERVAL_SECONDS",
    "WALLET_FUNDS_RELEASE_INTERVAL_SECONDS", "REWARDS_FACTS_INTERVAL_SECONDS", "REWARDS_FACTS_RETENTION_DAYS",
    "REWARDS_ACTIONS_INTERVAL_SECONDS", "UNPAID_ORDER_EXPIRY_MINUTES", "EXPIRY_SWEEP_INTERVAL_SECONDS",
    "REFUND_RECONCILIATION_INTERVAL_SECONDS",
}
LINE = re.compile(r"^\s+(DIDDI_SHOP_\w+): \$\{\1:-([^}]*)\}\s*$", re.M)


def _compose_defaults() -> dict[str, str]:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    api = compose[compose.index("\n  api:"):]
    found = dict(LINE.findall(api))
    return {key: value for key, value in found.items() if key.removeprefix(PREFIX) in WALLET_AND_LOOPS}


def test_the_compose_passes_the_wallet_and_loop_variables():
    keys = _compose_defaults()
    assert {key.removeprefix(PREFIX) for key in keys} == WALLET_AND_LOOPS
    for key in ("DIDDI_SHOP_SELLER_FUNDS_HOLD_HOURS", "DIDDI_SHOP_SELLER_MIN_WITHDRAWAL_XOF",
                "DIDDI_SHOP_WALLET_FUNDS_RELEASE_INTERVAL_SECONDS", "DIDDI_SHOP_REWARDS_ACTIONS_INTERVAL_SECONDS",
                "DIDDI_SHOP_UNPAID_ORDER_EXPIRY_MINUTES", "DIDDI_SHOP_REFUND_RECONCILIATION_INTERVAL_SECONDS"):
        assert key in keys, f"{key} is not passed to the container by docker-compose.yml"


def test_every_compose_variable_is_a_real_setting_with_the_same_default():
    defaults = Settings()
    for key, value in _compose_defaults().items():
        field = key.removeprefix(PREFIX).lower()
        assert field in Settings.model_fields, f"{key} is not a DiddiShop setting"
        if re.fullmatch(r"\d+|false|true", value):
            assert str(getattr(defaults, field)).lower() == value, f"{key}: compose says {value}"


def test_settings_read_the_environment(monkeypatch):
    for key in _compose_defaults():
        if re.fullmatch(r"\d+", _compose_defaults()[key]):
            monkeypatch.setenv(key, "70")
    changed = Settings()
    assert changed.seller_min_withdrawal_xof == 70 and changed.unpaid_order_expiry_minutes == 70
