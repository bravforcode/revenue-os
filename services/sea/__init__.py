"""
services/sea/ — service layer for the Graxia SEA Proof-to-Profit feature.

Each module here is the DB-bound version of a pure-Python policy in core/sea/.
The pattern:
  core/sea/foo.py     →  pure-Python rules + dataclasses
  services/sea/foo.py →  SQLAlchemy CRUD + 5-layer enforcement
"""
