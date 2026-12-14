"""PostgreSQL stores the revision in `alembic_version.version_num VARCHAR(32)`; SQLite does not check the length."""

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_every_revision_id_fits_the_alembic_version_column():
    revisions = ScriptDirectory.from_config(Config("alembic.ini")).walk_revisions()
    too_long = [r.revision for r in revisions if len(r.revision) > 32]
    assert too_long == []
