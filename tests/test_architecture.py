"""Architecture guard (standard section 9, rules 10, 11, 14, 17; section 10 layering).

Rule 17 (async): no blocking database, Redis, HTTP or sleep call in the service code.

Static, no DB, no Redis. Existing violations are listed once in
`tests/architecture_baseline.txt` (`<rule> <file>`). The test fails on a new violation and on
a baseline line that is fixed, so the list only gets shorter. In the skeleton it is empty.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PACKAGE = "app_base"  # the only line a repo changes
APP = REPO / PACKAGE
BASELINE = REPO / "tests" / "architecture_baseline.txt"

MAX_LINES = 800
SETTINGS_MODULE = f"{PACKAGE}.core.settings"
TECHNOLOGY = {
    "fastapi",
    "starlette",
    "sqlalchemy",
    "redis",
    "httpx",
    "requests",
    "pydantic_settings",
}
OBSERVABILITY = ("opentelemetry", "contextvars", f"{PACKAGE}.core.observability")
# Where the settings object may be read (standard 9.3): composition root and infrastructure.
SETTINGS_ALLOWED_PREFIXES = ("core/", "main.py", "workers/", "shared_kernel/infra/")
SETTINGS_ALLOWED_LAYERS = {"infra"}

# Standard 9.17: async wherever the code waits. Set to False only in a repo the human kept
# sync (today: diddi-pay-backend, diddi-rewards).
ASYNC_SERVICE = True
BLOCKING_IMPORTS = {
    "sqlalchemy.create_engine",
    "sqlalchemy.engine.create_engine",
    "sqlalchemy.orm.Session",
    "sqlalchemy.orm.sessionmaker",
    "requests",
    "psycopg2",
}
BLOCKING_CALLS = {
    "time.sleep",
    "httpx.Client",
    "redis.Redis",
    "redis.StrictRedis",
    "jwt.PyJWKClient",
    "requests.get",
    "requests.post",
}
# P4 patches both httpx clients so that a sync client left in a repo still sends the id.
BLOCKING_ALLOWED_FILES = {"core/observability/http_client.py"}

pytestmark = pytest.mark.unit


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _blocking_uses(path: Path, imported: set[str]) -> set[str]:
    found = {name for name in imported if name in BLOCKING_IMPORTS}
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _dotted(node) in BLOCKING_CALLS:
            found.add(_dotted(node) or "")
    return found


def _layer(path: Path) -> str | None:
    """`<pkg>/modules/<m>/<layer>/...` -> layer."""
    parts = path.relative_to(APP).parts
    return parts[2] if len(parts) >= 4 and parts[0] == "modules" else None


def _is_pure_shared_kernel(path: Path) -> bool:
    parts = path.relative_to(APP).parts
    return parts[0] == "shared_kernel" and "infra" not in parts


def collect_violations() -> set[str]:
    violations: set[str] = set()
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        app_rel = path.relative_to(APP).as_posix()
        layer = _layer(path)
        imported = _imports(path)
        roots = {name.split(".")[0] for name in imported}

        if layer in {"domain", "application"} or _is_pure_shared_kernel(path):
            if roots & TECHNOLOGY:
                violations.add(f"business-imports-technology {rel}")
            if any(name.startswith(OBSERVABILITY) for name in imported):
                violations.add(f"business-reads-correlation {rel}")
        if layer == "domain" and any(
            ".application" in name or ".infra" in name for name in imported
        ):
            violations.add(f"domain-imports-outer-layer {rel}")
        if layer == "application" and any(
            name.startswith(PACKAGE) and (".infra" in name or ".presentation" in name)
            for name in imported
        ):
            violations.add(f"application-imports-infra {rel}")
        if layer == "presentation" and any(
            name.startswith(PACKAGE) and ".infra" in name for name in imported
        ):
            violations.add(f"presentation-imports-infra {rel}")

        reads_settings = any(name.startswith(SETTINGS_MODULE) for name in imported)
        allowed = app_rel.startswith(SETTINGS_ALLOWED_PREFIXES) or layer in SETTINGS_ALLOWED_LAYERS
        if reads_settings and not allowed:
            violations.add(f"settings-read-outside-allowed-layers {rel}")

        if (
            ASYNC_SERVICE
            and app_rel not in BLOCKING_ALLOWED_FILES
            and _blocking_uses(path, imported)
        ):
            violations.add(f"blocking-io-in-async-service {rel}")

        if len(path.read_text(encoding="utf-8").splitlines()) > MAX_LINES:
            violations.add(f"file-over-{MAX_LINES}-lines {rel}")
    return violations


def read_baseline() -> set[str]:
    if not BASELINE.exists():
        return set()
    lines = BASELINE.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_no_new_violation() -> None:
    new = sorted(collect_violations() - read_baseline())
    assert not new, (
        "New architecture violations (fix them, do not add them to the baseline):\n"
        + "\n".join(new)
    )


def test_baseline_only_shrinks() -> None:
    fixed = sorted(read_baseline() - collect_violations())
    assert not fixed, "Fixed violations still in the baseline, remove these lines:\n" + "\n".join(
        fixed
    )


def test_standard_tree_exists() -> None:
    """Rule 17: the fixed files of the skeleton are present."""
    # The skeleton also expects shared_kernel/infra/events/{outbox,publisher}.py. DiddiShop keeps
    # the pure outbox types in shared_kernel/events/outbox.py (application code imports them, so
    # they cannot live in infra) and the SQL outbox in core/durable_stores.py: clean-up later.
    expected = [
        "main.py",
        "core/settings.py",
        "core/deps.py",
        "core/lifespan.py",
        "core/errors.py",
        "core/observability/__init__.py",
        "shared_kernel/events/contracts.py",
    ]
    missing = [name for name in expected if not (APP / name).exists()]
    assert not missing, missing


def test_blocking_io_is_detected(tmp_path: Path) -> None:
    """The rule-17 check really catches a sync session, sync Redis and time.sleep."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import time\nimport redis\nfrom sqlalchemy.orm import Session\n"
        "def f(s: Session) -> None:\n    time.sleep(1)\n    redis.Redis()\n",
        encoding="utf-8",
    )
    found = _blocking_uses(sample, _imports(sample))
    assert found == {"sqlalchemy.orm.Session", "time.sleep", "redis.Redis"}
