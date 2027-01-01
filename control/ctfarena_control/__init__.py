"""CTF Arena control plane.

The control plane owns round state, per-team flags, submissions and scoring.
It is deliberately small and dependency-light so it can run on the management
host next to the judge and never inside a solver VM.
"""

__version__ = "0.1.0"
SCHEMA_VERSION = "ctfarena.control.v1"

__all__ = ["__version__", "SCHEMA_VERSION"]

