"""Tests for the exception classes."""

from __future__ import annotations

from cso.exceptions import (
    BlockedError,
    CSOError,
    CSOHTTPError,
    CSORPCError,
    CSOThrottledError,
    TableNotFoundError,
)


def test_hierarchy():
    """Every package error derives from CSOError; a 429 is an HTTP error."""
    for error in (CSOHTTPError, CSORPCError, TableNotFoundError, BlockedError):
        assert issubclass(error, CSOError)
    assert issubclass(CSOThrottledError, CSOHTTPError)


def test_http_error_message_and_attributes():
    """The status, URL and detail are kept; an empty detail adds no colon."""
    error = CSOHTTPError(500, "https://example.org/x", "boom")
    assert (error.status_code, error.url, error.detail) == (
        500,
        "https://example.org/x",
        "boom",
    )
    assert str(error) == "CSO request to https://example.org/x failed [500]: boom"
    assert str(CSOHTTPError(502, "https://example.org/x")).endswith("[502]")


def test_rpc_error_with_and_without_code():
    """The JSON-RPC code is shown only when the service gave one."""
    error = CSORPCError("PxStat.Data.Cube_API.ReadDataset", -32602, "bad")
    assert (error.method, error.code, error.message) == (
        "PxStat.Data.Cube_API.ReadDataset",
        -32602,
        "bad",
    )
    assert str(error) == "CSO PxStat.Data.Cube_API.ReadDataset failed (-32602): bad"
    assert str(CSORPCError("m", None, "bad")) == "CSO m failed: bad"


def test_table_not_found():
    """The missing table code is kept and named."""
    error = TableNotFoundError("NOPE99")
    assert error.table == "NOPE99"
    assert str(error) == "Unknown CSO table: NOPE99"
