"""Pytest configuration: make the llm-service ``app`` package importable.

In a combined pytest run another service may have cached its own top-level
``app`` package in sys.modules; evict it here (this conftest loads before the
test modules) so llm-service's own ``app`` package is the one the tests get.
"""

import sys
from pathlib import Path

_LLM_ROOT = Path(__file__).resolve().parents[1]
if str(_LLM_ROOT) not in sys.path:
    sys.path.insert(0, str(_LLM_ROOT))
for _stale in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
    del sys.modules[_stale]
