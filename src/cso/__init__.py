"""This module provides a typed Python wrapper for the Central Statistics Office (CSO) Ireland PxStat API."""

from __future__ import annotations  # For postponed evaluation of annotations

# Re-export the public surface so callers can do `from cso import CSOClient`
# without reaching into the private submodules.
from cso.client import CSOClient  # For the public API
from cso.exceptions import (
    BlockedError,  # For the public API
    CSOError,  # For the public API
    CSOHTTPError,  # For the public API
    CSORPCError,  # For the public API
    CSOThrottledError,  # For the public API
    TableNotFoundError,  # For the public API
)
from cso.models import (
    Dimension,  # For the public API
    RecentTable,  # For the public API
    SearchResult,  # For the public API
    TableInfo,  # For the public API
)
from cso.periods import period_date  # For the public API

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.4.0"

# __all__ defines the supported API and what `from cso import *` exposes.
__all__ = [
    "BlockedError",
    "CSOClient",
    "CSOError",
    "CSOHTTPError",
    "CSORPCError",
    "CSOThrottledError",
    "Dimension",
    "RecentTable",
    "SearchResult",
    "TableInfo",
    "TableNotFoundError",
    "__version__",
    "period_date",
]
