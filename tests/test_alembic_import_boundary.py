"""The migration directory must not shadow the installed Alembic package."""
import subprocess
import sys
from pathlib import Path


def test_alembic_api_imports_from_repository_working_directory():
    result = subprocess.run([sys.executable, "-c", "from alembic.config import Config; from alembic.runtime.migration import MigrationContext"],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
