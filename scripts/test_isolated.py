"""Run pytest in a generated database; never clean or migrate a shared database."""
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg2
from psycopg2 import sql
from sqlalchemy.engine import make_url


def main():
    source = make_url(os.getenv("DATABASE_URL", "postgresql://graxia:graxia@localhost:5432/postgres"))
    admin = psycopg2.connect(source.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False))
    admin.autocommit = True
    name = "revenue_os_suite_test_" + uuid4().hex
    with admin.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    target = source.set(drivername="postgresql+asyncpg", database=name).render_as_string(hide_password=False)
    try:
        env = dict(os.environ, TEST_DATABASE_URL=target, DATABASE_URL=target,
                   OUTREACH_ENABLED="false")
        migration = subprocess.run([sys.executable, "-P", "-m", "alembic", "upgrade", "head"],
                                   cwd=Path(__file__).resolve().parents[1], env=env)
        if migration.returncode:
            return migration.returncode
        result = subprocess.run([sys.executable, "-m", "pytest", *(sys.argv[1:] or ["tests", "-q", "--tb=short"])],
                                cwd=Path(__file__).resolve().parents[1], env=env)
        return result.returncode
    finally:
        assert name.startswith("revenue_os_suite_test_") and len(name.removeprefix("revenue_os_suite_test_")) == 32
        with admin.cursor() as cursor:
            cursor.execute("SELECT datname FROM pg_database WHERE datname = %s", (name,))
            assert cursor.fetchone() == (name,)
            cursor.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


if __name__ == "__main__":
    raise SystemExit(main())
