"""Re-export shim so `from graxia.packages.revenue_os.X import Y` resolves to local modules."""
import sys
from pathlib import Path

# Ensure C:\revenue_os is on path
_root = Path(__file__).resolve().parents[3]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

# Allow graxia.packages.revenue_os.<submodule> to resolve to C:\revenue_os\<submodule>
# by extending this package's search path to the repo root.
__path__.append(str(_root))

# Also expose graxia.packages as namespace that can find revenue_os at local root
try:
    import graxia.packages as _pkg
    if str(_root) not in _pkg.__path__:
        _pkg.__path__.append(str(_root))
except ImportError:
    pass
