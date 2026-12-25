"""
This module provides shared pytest fixtures for the cso test-suite.

The JSON files in ``tests/fixtures`` are real answers of the CSO's PxStat
JSON-RPC API, recorded on 2026-12-11, trimmed and stored compactly (see
``tests/fixtures/NOTICE.md``). The mocked route serves them for the JSON-RPC
method (and table) named in the request's ``data`` parameter.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import copy  # For fresh copies of recorded answers
import json  # For the fixtures and JSON-RPC bodies
from pathlib import Path  # For the fixtures folder and home directory
from typing import TYPE_CHECKING, Any  # For type-only imports and untyped JSON
from urllib.parse import parse_qs, urlsplit  # For reading a request's query string

import pytest  # For fixtures
import responses  # For registering recorded answers
from wrapkit.testing import cli_logger_fixture  # For resetting the CLI logger

from cso import CSOClient  # For the client fixture
from cso.cli import _CLI_HANDLER_FLAG  # For marking the CLI's log handlers

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator  # For the matcher and fixture hints

# wrapkit's fixtures: fake sleeps, fresh throttles, an isolated home folder.
pytest_plugins = ["wrapkit.testing"]

# The endpoint every mocked route is registered against.
BASE = "https://ws.cso.ie/public/api.jsonrpc"

# Where the recorded answers live.
FIXTURES = Path(__file__).parent / "fixtures"

SEARCH = "PxStat.System.Navigation.Navigation_API.Search"
COLLECTION = "PxStat.Data.Cube_API.ReadCollection"
METADATA = "PxStat.Data.Cube_API.ReadMetadata"
DATASET = "PxStat.Data.Cube_API.ReadDataset"

# The CPI slice the fixtures hold: two statistics, two commodity groups.
CPI_FILTERS = {"statistic": ["CPM01C08", "CPM01C07"], "commodity_group": ["-", "01"]}

_CACHE: dict[str, Any] = {}


def load(name: str) -> Any:
    """
    This function returns a fresh copy of a recorded answer.

    Args:
        name: The fixture's file name without ``.json``.

    Returns:
        The decoded JSON.
    """
    if name not in _CACHE:
        _CACHE[name] = json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
    return copy.deepcopy(_CACHE[name])


def body_of(request: Any) -> dict[str, Any]:
    """
    This function decodes the JSON-RPC body of a request: the ``data`` parameter, or what was posted.

    Args:
        request: A prepared request (``responses.calls[i].request``).

    Returns:
        The JSON-RPC object.
    """
    query = parse_qs(urlsplit(request.url).query)
    text = request.body if request.method == "POST" else query["data"][0]
    body: dict[str, Any] = json.loads(text)
    return body


def _matcher(method: str, matrix: str | None) -> Callable[[Any], tuple[bool, str]]:
    """
    This function matches a JSON-RPC request by its method (and table).

    Args:
        method: The JSON-RPC method.
        matrix: The table code, or ``None`` for any.

    Returns:
        A ``responses`` matcher.
    """

    def match(request: Any) -> tuple[bool, str]:
        try:
            body = body_of(request)
        except (KeyError, ValueError):
            return False, "no JSON-RPC data parameter"
        params = body.get("params") or {}
        found = params.get("matrix") or (params.get("extension") or {}).get("matrix")
        if body.get("method") != method:
            return False, f"method {body.get('method')} != {method}"
        if matrix is not None and found != matrix:
            return False, f"matrix {found} != {matrix}"
        return True, ""

    return match


def add_rpc(
    method: str,
    payload: Any,
    *,
    matrix: str | None = None,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> None:
    """
    This function registers a JSON-RPC answer, to a GET or a POST, as the real service sends it.

    Args:
        method: The JSON-RPC method the route answers.
        payload: The JSON to serve (or a fixture name as ``str``).
        matrix: When given, only requests for this table match.
        status: The HTTP status.
        headers: Extra response headers.
    """
    data = load(payload) if isinstance(payload, str) else payload
    for verb in (responses.GET, responses.POST):
        responses.add(
            verb,
            BASE,
            body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            status=status,
            content_type="application/json",
            headers=headers or {},
            match=[_matcher(method, matrix)],
        )


def add_cpi() -> None:
    """This function registers the CPI metadata and slice (``CPM01``)."""
    add_rpc(METADATA, "metadata_cpm01", matrix="CPM01")
    add_rpc(DATASET, "dataset_cpm01_slice", matrix="CPM01")


def add_periods(
    time_id: str,
    codes: list[str],
    values: list[float],
    *,
    updated: str = "2026-01-15T11:00:00Z",
) -> None:
    """
    This function registers a made-up table ``TST01`` with one series over given time codes.

    Args:
        time_id: The id of its time dimension, such as ``TLIST(Q1)``.
        codes: The time codes, oldest first.
        values: One value per time code.
        updated: When the table was released.
    """

    def dimension(label: str, index: list[str], **extra: Any) -> dict[str, Any]:
        labels = {code: code for code in index}
        return {"label": label, "category": {"index": index, "label": labels, **extra}}

    unit = {"TST01C01": {"label": "Thousand", "decimals": 1}}
    cube = {
        "class": "dataset",
        "version": "2.0",
        "id": ["STATISTIC", time_id],
        "size": [1, len(codes)],
        "role": {"metric": ["STATISTIC"], "time": [time_id]},
        "extension": {"matrix": "TST01"},
        "updated": updated,
        "label": "Made-up table",
        "dimension": {
            "STATISTIC": dimension("Statistic", ["TST01C01"], unit=unit),
            time_id: dimension("Period", codes),
        },
    }
    answer = {"jsonrpc": "2.0", "id": "1"}
    add_rpc(METADATA, {**answer, "result": {**cube, "value": []}}, matrix="TST01")
    add_rpc(DATASET, {**answer, "result": {**cube, "value": values}}, matrix="TST01")


@pytest.fixture
def client() -> Iterator[CSOClient]:
    """This function returns a client without an on-disk cache."""
    with CSOClient(cache_dir=None) as instance:
        yield instance


@pytest.fixture(autouse=True)
def _home(isolated_home: Path) -> None:
    """
    This function points the home directory at a temporary folder.

    ``DEFAULT_CACHE_DIR`` means ``~/.cache/cso``; a test that opts in to it
    must not touch the real home directory.
    """


# Undo any CLI logging setup a test made, so tests stay independent.
_reset_package_logger = cli_logger_fixture("cso", _CLI_HANDLER_FLAG)


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """
    This function records wrapkit's throttle and retry sleeps instead of sleeping.

    The throttle's request history is shared per key across clients, so it
    is also cleared, letting each test start with a fresh budget.

    Returns:
        The seconds each sleep asked for, in order.
    """
    return wrapkit_sleeps
