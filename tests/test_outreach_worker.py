"""Repeated real worker entrypoints on an isolated PostgreSQL database."""
import os
import subprocess
import sys

from . import test_migration_baseline as migration_tests

migration_database = migration_tests.migration_database


def run_worker_script(url, script):
    env = dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False),
        OUTREACH_ENABLED="false", APP_ENV="test",
        PYTHONPATH=os.pathsep.join((str(migration_tests.ROOT.parent), str(migration_tests.ROOT))))
    result = subprocess.run([sys.executable, "-P", "-c", script], cwd=migration_tests.ROOT,
        env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_repeated_tick_uses_fresh_event_loop_safe_connections(migration_database):
    url, _ = migration_database
    migration_tests.upgrade(url, "head")
    run_worker_script(url, """
from revenue_os.worker.tasks.outreach_tick import outreach_tick
for _ in range(3):
    result = outreach_tick()
    assert result == {"status": "disabled", "purged": 0}, result
""")


def test_tick_closes_its_database_pool_on_success_and_failure(migration_database):
    url, _ = migration_database
    migration_tests.upgrade(url, "head")
    run_worker_script(url, """
import importlib
import os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

worker = importlib.import_module("revenue_os.worker.tasks.outreach_tick")
observer = create_engine(make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg2"))
with observer.connect() as connection:
    baseline = connection.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
    connection.commit()
    worker.outreach_tick()
    assert connection.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")) == baseline
    connection.commit()
    original = worker.purge_retention
    async def failed_after_query(db):
        await original(db)
        raise RuntimeError("intentional worker failure")
    worker.purge_retention = failed_after_query
    try:
        worker.outreach_tick()
        raise AssertionError("failure was swallowed")
    except RuntimeError as error:
        assert str(error) == "intentional worker failure"
    assert connection.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")) == baseline
observer.dispose()
""")
