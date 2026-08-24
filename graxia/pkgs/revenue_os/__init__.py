r"""Alias shim: graxia.pkgs.revenue_os → same modules as graxia.packages.revenue_os.

test_bridge_receives_webhook.py imports `graxia.pkgs.revenue_os.db/models/enums`.
Extends __path__ to repo root so submodules resolve to C:\revenue_os files.
"""
import sys
from pathlib import Path

_root = Path(__file__).resolve().parents[3]
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

__path__.append(str(_root))
