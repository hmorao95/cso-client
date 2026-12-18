"""This module provides the exception types raised by the :mod:`cso` package."""

from __future__ import annotations  # For postponed evaluation of annotations


class CSOError(Exception):
    """This class is the base class for all errors raised by this package."""


class CSOHTTPError(CSOError):
    """This class is raised when the CSO API answers with a non-success HTTP status."""

    def __init__(self, status_code: int, url: str, message: str = "") -> None:
        """
        This method stores request context alongside the human-readable message.

        Args:
            status_code: HTTP status code returned by the service.
            url: URL that produced the error (without its query: the
                JSON-RPC request travels in it).
            message: Optional detail extracted from the response body.
        """
        # Kept as attributes so callers can branch on them programmatically
        # instead of parsing the formatted message.
        self.status_code = status_code
        self.url = url
        self.detail = message
        # Only append the body detail when there is one, to avoid a dangling ": ".
        detail = f": {message}" if message else ""
        super().__init__(f"CSO request to {url} failed [{status_code}]{detail}")


class CSOThrottledError(CSOHTTPError):
    """
    This class is raised when the CSO keeps refusing requests as too frequent (HTTP 429).

    PxStat counts anonymous data and metadata requests per IP address and
    User-Agent over a rolling window; wait a few minutes before trying again.
    """


class CSORPCError(CSOError):
    """This class is raised when the JSON-RPC endpoint answers with an ``error`` member."""

    def __init__(self, method: str, code: int | None, message: str) -> None:
        """
        This method records the failed method and the service's error.

        Args:
            method: The JSON-RPC method that was called.
            code: The JSON-RPC error code (``-32601`` "Method not found",
                ``-32602`` invalid parameters, ...), if any.
            message: The service's message.
        """
        self.method = method
        self.code = code
        self.message = message
        suffix = f" ({code})" if code is not None else ""
        super().__init__(f"CSO {method} failed{suffix}: {message}")


class TableNotFoundError(CSOError):
    """This class is raised when a table (matrix) code is unknown to the CSO."""

    def __init__(self, table: str) -> None:
        """
        This method records the missing table code.

        Args:
            table: The table code the service did not find.
        """
        self.table = table
        super().__init__(f"Unknown CSO table: {table}")


class BlockedError(CSOError):
    """
    This class is raised when the service answers with a web page instead of data.

    That is what a bot challenge, a maintenance page or a firewall block looks
    like. The client does not try to get past it.
    """
