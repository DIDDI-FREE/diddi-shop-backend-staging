"""send again the Rewards facts refused because schema_version was a number"""

import json
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision = "0006_requeue_refused_rewards_facts"
down_revision = "0005_rewards_fact_outbox"
branch_labels = None
depends_on = None

outbox = sa.table(
    "rewards_fact_outbox",
    sa.column("id", sa.Integer()),
    sa.column("payload", sa.Text()),
    sa.column("status", sa.String()),
    sa.column("attempts", sa.Integer()),
    sa.column("available_at", sa.DateTime(timezone=True)),
    sa.column("last_error", sa.Text()),
)


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(outbox.c.id, outbox.c.payload, outbox.c.status, outbox.c.last_error)
        .where(outbox.c.status.in_(["pending", "failed"]))
    ).fetchall()
    for row in rows:
        payload = json.loads(row.payload)
        refused = row.status == "failed" and row.last_error == "HTTP 422"
        if payload.get("schema_version") != 1 or not (refused or row.status == "pending"):
            continue
        payload["schema_version"] = "1"
        values = {"payload": json.dumps(payload, separators=(",", ":"))}
        if refused:
            values |= {"status": "pending", "attempts": 0, "available_at": datetime.now(UTC), "last_error": None}
        connection.execute(sa.update(outbox).where(outbox.c.id == row.id).values(**values))


def downgrade() -> None:
    """Nothing to undo: the old value was never accepted."""
