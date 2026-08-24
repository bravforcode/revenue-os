"""
Standalone shim for graxia.database — provides Base when monorepo backend not available.

Original monorepo defines Base via app.database (SQLAlchemy declarative_base).
This shim creates an equivalent Base so models.py and tests/conftest.py can import
without requiring the full graxia monorepo on PYTHONPATH.

Evidence: models.py:20 `from graxia.database import Base` and tests/conftest.py:18 same
both fail with ModuleNotFoundError in standalone (proven via `uv run pytest -q`).
"""
from sqlalchemy.orm import declarative_base

Base = declarative_base()
