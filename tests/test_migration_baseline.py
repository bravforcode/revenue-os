"""Migration checks use generated databases, never the shared application/test DB.

Set TEST_DATABASE_URL to choose a PostgreSQL server with CREATE DATABASE rights.
Only connection settings are reused; the supplied database is never modified.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg2
import pytest
import sqlalchemy as sa
from psycopg2 import sql
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "alembic/versions/003_add_oauth2_tables.py"
REVISION = "008_user_accounts"


@pytest.fixture
def migration_database():
    source = make_url(
        os.getenv("TEST_DATABASE_URL", "postgresql://graxia:graxia@localhost:5432/postgres")
    )
    if source.get_backend_name() != "postgresql":
        pytest.fail("Migration tests require a PostgreSQL TEST_DATABASE_URL")
    admin_url = source.set(drivername="postgresql", database="postgres")
    try:
        admin = psycopg2.connect(admin_url.render_as_string(hide_password=False), connect_timeout=5)
    except psycopg2.OperationalError:
        pytest.skip(
            "PostgreSQL unavailable; set TEST_DATABASE_URL to a server with CREATE DATABASE"
        )
    admin.autocommit = True
    name = "revenue_os_migration_test_" + uuid.uuid4().hex
    with admin.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    target = source.set(drivername="postgresql+asyncpg", database=name)
    engine = sa.create_engine(target.set(drivername="postgresql+psycopg2"))
    try:
        yield target, engine
    finally:
        engine.dispose()
        assert name.startswith("revenue_os_migration_test_")
        assert len(name.removeprefix("revenue_os_migration_test_")) == 32
        assert target.database == name
        with admin.cursor() as cursor:
            cursor.execute("SELECT datname FROM pg_database WHERE datname = %s", (name,))
            assert cursor.fetchone() == (name,)
            cursor.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


def upgrade(url, revision=REVISION):
    env = dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False))
    result = subprocess.run(
        [sys.executable, "-P", "-m", "alembic", "upgrade", revision],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_empty_upgrade_and_repeat_preserve_core_row(migration_database):
    url, engine = migration_database
    upgrade(url)
    inspector = sa.inspect(engine)
    tables = inspector.get_table_names()
    assert len(tables) == 58  # 57 historical application tables plus Alembic.
    assert {"revenue_os_orders", "revenue_os_users", "revenue_os_tenant_memberships"} <= set(tables)
    assert {"prev_hash", "event_hash"} <= {
        c["name"] for c in inspector.get_columns("revenue_os_audit_logs")
    }
    assert any(
        f["referred_table"] == "revenue_os_ai_drafts"
        for f in inspector.get_foreign_keys("revenue_os_approvals")
    )
    assert any(
        f["referred_table"] == "revenue_os_approvals"
        for f in inspector.get_foreign_keys("revenue_os_ai_drafts")
    )
    assert any(
        c["column_names"] == ["platform", "platform_order_id"]
        for c in inspector.get_unique_constraints("revenue_os_orders")
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO revenue_os_customers (id, email, total_spent_cents) VALUES (:id, :email, 0)"
            ),
            {"id": uuid.uuid4(), "email": "migration-sentinel@example.test"},
        )
    upgrade(url)
    with engine.connect() as conn:
        assert (
            conn.scalar(sa.text("SELECT email FROM revenue_os_customers"))
            == "migration-sentinel@example.test"
        )
        assert conn.scalar(sa.text("SELECT version_num FROM alembic_version")) == REVISION


def test_existing_008_database_is_not_rebuilt(migration_database):
    url, engine = migration_database
    # Stop at the historical revision to represent an already deployed database.
    # Future model additions must not leak into this 008 installation.
    upgrade(url, REVISION)
    before = set(sa.inspect(engine).get_table_names())
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE historical_sentinel (value text NOT NULL)"))
        conn.execute(sa.text("INSERT INTO historical_sentinel VALUES ('keep me')"))
        conn.execute(
            sa.text(
                "INSERT INTO revenue_os_customers (id, email, total_spent_cents) VALUES (:id, :email, 0)"
            ),
            {"id": uuid.uuid4(), "email": "existing-008@example.test"},
        )
    upgrade(url, "head")
    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT value FROM historical_sentinel")) == "keep me"
        assert (
            conn.scalar(sa.text("SELECT email FROM revenue_os_customers"))
            == "existing-008@example.test"
        )
    assert before | {"historical_sentinel"} <= set(sa.inspect(engine).get_table_names())


def test_baseline_does_not_follow_runtime_model_changes(migration_database):
    assert BASELINE.exists(), "Standalone core baseline 003 must be frozen and committed"
    url, _ = migration_database
    # Other tests mutate sys.path and can cache the local alembic directory as
    # a namespace package. Load the dependency in a fresh safe-path interpreter.
    script = """
import importlib.util
import os
import sys
from pathlib import Path
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
sys.path.insert(0, str(Path.cwd()))
from graxia.database import Base
future = sa.Table("future_runtime_table", Base.metadata, sa.Column("id", sa.Integer))
spec = importlib.util.spec_from_file_location("frozen_baseline", "alembic/versions/003_add_oauth2_tables.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
engine = sa.create_engine(os.environ["BASELINE_TEST_DATABASE_URL"])
try:
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
    assert len(sa.inspect(engine).get_table_names()) == 47
    assert "future_runtime_table" not in sa.inspect(engine).get_table_names()
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module.downgrade()
    assert sa.inspect(engine).get_table_names() == []
finally:
    engine.dispose()
"""
    result = subprocess.run([sys.executable, "-P", "-c", script], cwd=ROOT,
        env=dict(os.environ, BASELINE_TEST_DATABASE_URL=url.set(
            drivername="postgresql+psycopg2").render_as_string(hide_password=False)),
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_metadata_import_errors_are_not_silenced():
    script = """
import importlib
import runpy
from alembic import context
from alembic.config import Config
context.config = Config("alembic.ini")
context.is_offline_mode = lambda: True
original = importlib.import_module
def failing_import(name, *args, **kwargs):
    if name == "graxia.packages.revenue_os.models":
        raise ImportError("metadata import sentinel")
    return original(name, *args, **kwargs)
importlib.import_module = failing_import
runpy.run_path("alembic/env.py")
"""
    result = subprocess.run(
        [sys.executable, "-P", "-c", script], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "metadata import sentinel" in result.stderr
