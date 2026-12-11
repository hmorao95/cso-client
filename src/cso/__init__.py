"""A typed Python wrapper for the Central Statistics Office (CSO) Ireland PxStat API."""

from __future__ import annotations

# Re-export the public surface so callers can do `from cso import CSOClient`
# without reaching into the private submodules.
from cso.client import CSOClient
from cso.exceptions import (
    BlockedError,
    CSOError,
    CSOHTTPError,
    CSORPCError,
    CSOThrottledError,
    TableNotFoundError,
)
from cso.models import Dimension, RecentTable, SearchResult, TableInfo
from cso.periods import period_date

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff. The
# client reads it (when a client is built) for its User-Agent.
__version__ = "0.1.0"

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
