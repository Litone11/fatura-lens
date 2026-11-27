import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect

from db.models import Base
from tests.conftest import alembic_config

pytestmark = pytest.mark.db

TABLES = {
    "suppliers",
    "invoices",
    "invoice_lines",
    "vat_breakdown",
    "validation_results",
    "review_tasks",
}


def test_upgrade_creates_all_tables(migrated_engine: Engine) -> None:
    assert set(inspect(migrated_engine).get_table_names()) >= TABLES


def test_models_match_migrations(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        diff = compare_metadata(
            MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata
        )
    assert diff == []


def test_downgrade_and_upgrade_again(migrated_engine: Engine, pg_url: str) -> None:
    cfg = alembic_config(pg_url)
    command.downgrade(cfg, "base")
    engine = create_engine(pg_url)
    try:
        assert not TABLES & set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
    assert set(inspect(migrated_engine).get_table_names()) >= TABLES
