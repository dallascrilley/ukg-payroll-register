"""Synthetic UKG <-> Toast POS HR and labor reconciliation bridge.

Keeps top-level imports dependency-free so legacy stdlib callers of `load_register`
work without requiring optional database or web dependencies.
"""

from register_bridge.bridge import RegisterError, load_register

__all__ = ["RegisterError", "load_register"]
