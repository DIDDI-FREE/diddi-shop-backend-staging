"""Migration 0006: facts Rewards refused because `schema_version` was a number are sent again."""

import json

import sqlalchemy as sa
from alembic.config import Config

from alembic import command


def test_refused_facts_get_the_text_version_and_are_queued_again(tmp_path, monkeypatch):
    database_url = f"sqlite+aiosqlite:///{(tmp_path / 'diddishop.db').as_posix()}"
    monkeypatch.setenv("DIDDI_SHOP_DATABASE_URL", database_url)
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "0005_rewards_fact_outbox")

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    rows = [
        ("refused", "failed", 1, "HTTP 422"),
        ("waiting", "pending", 1, "HTTP 503"),
        ("other-refusal", "failed", 1, "HTTP 409"),
        ("sent", "delivered", 1, None),
    ]
    insert = sa.text(
        "insert into rewards_fact_outbox (fact_id, payload, status, attempts, available_at, last_error)"
        " values (:fact_id, :payload, :status, 7, '2026-01-01 00:00:00', :error)"
    )
    try:
        with engine.begin() as connection:
            for fact_id, status, version, error in rows:
                payload = json.dumps({"schema_version": version, "fact_id": fact_id})
                connection.execute(insert, {"fact_id": fact_id, "payload": payload, "status": status, "error": error})

        command.upgrade(config, "head")

        with engine.connect() as connection:
            result = connection.execute(sa.text("select fact_id, payload, status, attempts from rewards_fact_outbox"))
            after = {r.fact_id: (json.loads(r.payload)["schema_version"], r.status, r.attempts) for r in result}
    finally:
        engine.dispose()

    assert after == {
        "refused": ("1", "pending", 0),
        "waiting": ("1", "pending", 7),
        "other-refusal": (1, "failed", 7),
        "sent": (1, "delivered", 7),
    }
