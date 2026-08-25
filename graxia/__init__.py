"""Local shim for graxia package — standalone fallback when monorepo not on PYTHONPATH.

Module-identity pinning for stateful submodules lives in
graxia/packages/revenue_os/__init__.py (see its docstring for the SQLAlchemy
table-redefinition rationale).
"""
