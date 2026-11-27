"""Shared fixtures. Database tests use a throw-away ``<db>_test`` database on the server
pointed to by ``TEST_DATABASE_URL`` (or ``DATABASE_URL``) and are skipped if it is down."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from core.settings import get_settings

if TYPE_CHECKING:
    from core.extraction.parsing import ParsedDocument
    from worker.pipeline import PipelineDeps


def alembic_config(url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    base = make_url(os.environ.get("TEST_DATABASE_URL") or get_settings().database_url)
    test_name = f"{base.database}_test"
    admin = create_engine(base, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 2})
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{test_name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{test_name}"'))
    except OperationalError:
        admin.dispose()
        pytest.skip("PostgreSQL not reachable")
    url = base.set(database=test_name).render_as_string(hide_password=False)
    yield url
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{test_name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="session")
def migrated_engine(pg_url: str) -> Iterator[Engine]:
    command.upgrade(alembic_config(pg_url), "head")
    engine = create_engine(pg_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(migrated_engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back at the end of each test."""
    connection = migrated_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(scope="session")
def synthetic_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small deterministic synthetic dataset shared by generator/pipeline/eval tests."""
    from core.vat import get_vat_table
    from eval.generator.dataset import generate_dataset

    out = tmp_path_factory.mktemp("synthetic")
    generate_dataset(30, out, get_vat_table(), seed=7, error_rate=0.35, scan_rate=0.4)
    return out


class StubParser:
    """Fast stand-in for Docling in pipeline/API tests. The fake extractor ignores the
    text; it only carries the printed total (from the ground truth, matched by hash) so
    the grounding check sees what Docling would have read."""

    name = "stub"

    def __init__(self, ground_truth_dir: Path | None = None) -> None:
        import json

        self._totals: dict[str, str] = {}
        for path in ground_truth_dir.glob("*.json") if ground_truth_dir else []:
            doc = json.loads(path.read_text())
            if isinstance(doc, dict) and "sha256" in doc and "extraction" in doc:
                self._totals[doc["sha256"]] = str(doc["extraction"].get("gross_total"))

    def parse(self, data: bytes, filename: str = "document") -> ParsedDocument:
        from core.documents import sha256_hex
        from core.extraction.parsing import ParsedDocument, TextBox

        total = self._totals.get(sha256_hex(data))
        text = f"| Total | {total} |" if total else "stub text"
        return ParsedDocument(text, 1, "stub", [TextBox(1, "Total", 0.6, 0.5, 0.9, 0.53)])


def pipeline_deps(synthetic_dir: Path, storage_dir: Path, **policy: object) -> PipelineDeps:
    from datetime import date

    from core.extraction.llm import FakeExtractor
    from core.storage import Storage
    from core.validation.engine import AnomalyPolicy, ValidationPolicy
    from worker.pipeline import PipelineDeps

    return PipelineDeps(
        parser=StubParser(synthetic_dir),
        extractor=FakeExtractor(synthetic_dir),
        storage=Storage(storage_dir),
        # disable the statistical outlier check so expectations are deterministic
        policy=ValidationPolicy(
            anomalies=AnomalyPolicy(min_history=10_000),
            severity_overrides={"anomaly.unknown_supplier": "info"},
            **policy,
        ),
        today=date.today(),
    )
