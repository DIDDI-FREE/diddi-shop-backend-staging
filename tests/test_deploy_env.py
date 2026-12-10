"""`shop-wallet.env` (imported in Portainer) must stay true: real settings, passed to the container, defaults."""
import re
from pathlib import Path

from app_base.core.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "DIDDI_SHOP_"


def _env_file() -> dict[str, str]:
    values = {}
    for line in (ROOT / "shop-wallet.env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def test_the_file_has_no_secret_and_only_whole_numbers_or_the_false_switch():
    for key, value in _env_file().items():
        assert key.startswith(PREFIX)
        assert re.fullmatch(r"\d+|false", value), f"{key}={value!r}"


def test_every_variable_is_a_real_setting_with_the_value_it_documents_as_default():
    defaults = Settings()
    for key, value in _env_file().items():
        field = key.removeprefix(PREFIX).lower()
        assert field in Settings.model_fields, f"{key} is not a DiddiShop setting"
        expected = getattr(defaults, field)
        assert str(expected).lower() == value, f"{key}: file says {value}, the default is {expected}"


def test_the_file_is_read_by_the_settings(monkeypatch):
    for key in _env_file():
        monkeypatch.setenv(key, "70")
    monkeypatch.setenv("DIDDI_SHOP_SELLER_RELEASE_ENABLED", "true")
    changed = Settings()
    assert changed.seller_min_withdrawal_xof == 70 and changed.unpaid_order_expiry_minutes == 70
    assert changed.seller_release_enabled is True


def test_docker_compose_passes_every_variable_to_the_api_container():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    api = compose[compose.index("\n  api:"):]
    for key in _env_file():
        assert re.search(rf"^\s+{key}: \$\{{{key}[:-]", api, re.M), f"{key} is not passed to the container by docker-compose.yml"
