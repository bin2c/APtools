"""APtools automation engine (incremental package).

Layers:
- ``backends``   capture bus, input backends + KeyGuard, host IPC bridge
- ``perception`` read-only frame consumers (never import input backends)
- ``core``       HFSM, interrupt scheduling, navigation, config validation
- ``tasks``      auto route / auto boss / auto shiny task closures
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "0.1.0"
