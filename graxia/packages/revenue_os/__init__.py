"""Re-export shim so `from graxia.packages.revenue_os.X import Y` resolves to local modules.

Identity pinning: models.py defines 44 SQLAlchemy tables on the shared
graxia.database Base. If that file executes under two module identities,
SQLAlchemy raises InvalidRequestError: Table already defined. Under pytest the
canonical identity is `revenue_os.<sub>` (pythonpath=[".."]), while shim consumers
use `graxia.packages.revenue_os.<sub>` / `graxia.pkgs.revenue_os.<sub>`. We pin ONE
module object under ALL names in sys.modules for stateful submodules and Celery
task modules, so each file executes exactly once per process regardless of which
name was requested first.

Deliberately NOT done here: attribute-chain binding on parent packages and eager
pinning of agents/* — both caused partial-initialization cycles (agents/__init__
eagerly imports siblings; worker/tasks/__init__ rebinds submodule names).
"""
import importlib
import sys
from pathlib import Path

# Ensure C:\revenue_os is on path
_root = Path(__file__).resolve().parents[3]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

_CANON = _root.name  # e.g. "revenue_os"
_ALIASES = (
    __name__,                          # graxia.packages.revenue_os
    "graxia.pkgs.revenue_os",          # legacy alias shim
)
_STATEFUL_SUBMODULES = ("models", "enums", "db", "constants", "schemas")

# Fallback resolution: allow <alias>.<submodule> to resolve to C:\revenue_os\<sub>
# directly via this package's search path (used when canonical pkg not importable).
__path__.append(str(_root))

for _alias_pkg in _ALIASES:
    _p = _alias_pkg.rsplit(".", 1)[0]
    try:
        _parent = importlib.import_module(_p)
        if _root.as_posix() not in [Path(p).as_posix() for p in getattr(_parent, "__path__", [])]:
            _parent.__path__.append(str(_root))
    except Exception:
        pass


def _pin_module_identities(sub: str) -> None:
    """Ensure `<sub>` is one module object across canonical + alias names."""
    names = [f"{a}.{sub}" for a in (_CANON,) + _ALIASES]
    mod = next((sys.modules[n] for n in names if n in sys.modules), None)
    if mod is None:
        for n in names:
            try:
                mod = importlib.import_module(n)
                break
            except Exception:
                continue
    if mod is not None:
        for n in names:
            sys.modules[n] = mod


for _sub in _STATEFUL_SUBMODULES:
    _pin_module_identities(_sub)

# Celery task modules are imported under BOTH identities (some tests use the
# graxia namespace via importlib; source/other tests use the canonical package).
# Unpinned duplicates break monkeypatching (two distinct function objects).
_tasks_dir = _root / "worker" / "tasks"
if _tasks_dir.is_dir():
    for _f in sorted(_tasks_dir.glob("*.py")):
        if _f.stem != "__init__":
            _pin_module_identities("worker.tasks." + _f.stem)
