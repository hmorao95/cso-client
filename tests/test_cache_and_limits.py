"""This module tests the on-disk cache and the request limits."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the home cache folder

import pytest  # For raises checks and approximate numbers
import responses  # For mocking the service's answers
from wrapkit.cache import DEFAULT_CACHE_DIR  # For opting in to the default cache
from wrapkit.http import RateLimitError, Throttle  # For the limit error and throttles

from cso import CSOClient, CSORPCError  # For the client and its RPC error
from cso.cli import main  # For driving the CLI
from cso.client import (
    CUBE_RATE_LIMIT,  # For the data endpoint's limit
    DEFAULT_CACHE_TTL,  # For the cache lifetime
    RATE_LIMIT,  # For the general request limit
)
from tests.conftest import (
    BASE,  # For the service URL
    DATASET,  # For the data method name
    METADATA,  # For the metadata method name
    SEARCH,  # For the search method name
    add_rpc,  # For registering recorded answers
)

# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #


@responses.activate
def test_no_cache_by_default():
    """This function checks that by default nothing is cached: every call asks the service."""
    add_rpc(SEARCH, "search_cpi")
    client = CSOClient()
    client.search("cpi")
    client.search("cpi")
    assert len(responses.calls) == 2
    assert not (Path.home() / ".cache" / "cso").exists()


@responses.activate
def test_cache_serves_repeat_requests(tmp_path, sleeps):
    """This function checks that a repeated request is answered from disk, without waiting or a call."""
    add_rpc(SEARCH, "search_cpi")
    client = CSOClient(cache_dir=tmp_path / "cache")
    assert client.search("cpi") == client.search("cpi")
    assert len(responses.calls) == 1
    assert sleeps == []
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1


@responses.activate
def test_default_cache_dir_is_under_home():
    """This function checks that ``DEFAULT_CACHE_DIR`` opts in to ``~/.cache/cso``."""
    add_rpc(SEARCH, "search_cpi")
    CSOClient(cache_dir=DEFAULT_CACHE_DIR).search("cpi")
    assert list((Path.home() / ".cache" / "cso").glob("*.json"))


@responses.activate
def test_not_found_is_not_cached(tmp_path):
    """This function checks that a null result (unknown table) is not stored."""
    add_rpc(METADATA, "result_null")
    client = CSOClient(cache_dir=tmp_path)
    for _ in range(2):
        with pytest.raises(Exception, match="NOPE99"):
            client.metadata("NOPE99")
    assert len(responses.calls) == 2
    assert not list(tmp_path.glob("*.json"))


@responses.activate
def test_failed_answers_are_not_cached(tmp_path):
    """This function checks that an RPC error or a body that is not JSON is not stored."""
    add_rpc(SEARCH, "error_method")
    responses.get(BASE, status=200, body="oops", content_type="application/json")
    client = CSOClient(cache_dir=tmp_path)
    with pytest.raises(CSORPCError):
        client.search("cpi")
    with pytest.raises(ValueError, match="not JSON"):
        client.search("cpi")
    assert not list(tmp_path.glob("*.json"))


@responses.activate
def test_language_is_part_of_the_cache_key(tmp_path):
    """This function checks that English and Irish answers are cached apart."""
    add_rpc(SEARCH, "search_cpi")
    CSOClient(cache_dir=tmp_path).search("cpi")
    CSOClient(cache_dir=tmp_path, lang="ga").search("cpi")
    assert len(responses.calls) == 2


def test_default_ttl_is_six_hours():
    """This function checks that answers stay fresh for six hours by default."""
    assert DEFAULT_CACHE_TTL == 6 * 3600


# --------------------------------------------------------------------------- #
# Request limits
# --------------------------------------------------------------------------- #


def test_limits():
    """This function checks that data calls come every 20 s (PxStat's throttle) and others one per second."""
    assert CUBE_RATE_LIMIT.interval == pytest.approx(20.0)
    assert "10 anonymous" in CUBE_RATE_LIMIT.source
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert RATE_LIMIT.source.startswith("no published limit")


@pytest.mark.parametrize("rate", [None, 0])
def test_default_rate_is_the_limit(rate):
    """This function checks that ``None`` and ``0`` mean the limits' rates."""
    client = CSOClient(requests_per_second=rate)
    assert client._throttle.interval == pytest.approx(1.0)
    assert client._endpoint_throttle("cube").interval == pytest.approx(20.0)


def test_slower_rate_is_allowed():
    """This function checks that a rate slower than one per 20 s slows the data calls too."""
    client = CSOClient(requests_per_second=0.5)
    assert client._throttle.interval == pytest.approx(2.0)
    assert client._endpoint_throttle("cube").interval == pytest.approx(20.0)
    slow = CSOClient(requests_per_second=0.02)
    assert slow._endpoint_throttle("cube").interval == pytest.approx(50.0)
    assert slow._throttle.interval == pytest.approx(50.0)


def test_cube_budget_keeps_its_key():
    """This function checks that data calls share ``ws.cso.ie/cube``, apart from ``ws.cso.ie``."""
    client = CSOClient()
    cube = client._endpoint_throttle("cube")
    assert cube is client._endpoint_throttle("cube")  # built once
    assert cube._state is Throttle(key="ws.cso.ie/cube")._state
    assert client._throttle._state is Throttle(key="ws.cso.ie")._state
    assert cube.limit is CUBE_RATE_LIMIT
    assert cube.within is None  # data calls do not count against the rest
    # Chosen by name only: no URL picks it, the endpoint's included.
    assert client._throttle_for(client.base_url) is client._throttle
    # Another client, even on another base URL, shares the budget.
    other = CSOClient(base_url="https://example.org/api.jsonrpc")
    assert other._endpoint_throttle("cube")._state is cube._state


@responses.activate
def test_data_calls_wait_on_the_cube_budget_across_clients(sleeps):
    """This function checks that a second client's data call waits out the first client's 20 s gap."""
    add_rpc(METADATA, "metadata_cpm01")
    CSOClient().metadata("CPM01")
    CSOClient().metadata("CPM01")
    assert len(sleeps) == 1
    assert 19.0 < sleeps[0] <= 20.0


def test_faster_rate_raises():
    """This function checks that asking for more than the limit fails at construction."""
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        CSOClient(requests_per_second=2)


@responses.activate
def test_data_calls_are_spaced_20_seconds(sleeps):
    """This function checks that after a metadata call, the data call waits out the 20 s gap."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    CSOClient().data("CPM01", {"statistic": "CPM01C07"})
    assert len(sleeps) == 1
    assert 19.0 < sleeps[0] <= 20.0


@responses.activate
def test_search_is_not_held_by_data_calls(sleeps):
    """This function checks that a search right after a data call does not wait 20 s."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(SEARCH, "search_cpi")
    client = CSOClient()
    client.metadata("CPM01")
    client.search("cpi")
    assert sleeps == []


@responses.activate
def test_retry_after_is_honoured(sleeps):
    """This function checks that a 429's numeric Retry-After is waited out in full before retrying."""
    responses.get(BASE, status=429, headers={"Retry-After": "45"})
    add_rpc(SEARCH, "search_cpi")
    CSOClient().search("cpi")
    assert 45.0 in sleeps


def test_cli_rejects_a_faster_rate(capsys):
    """This function checks that ``--requests-per-second`` above the limit is a clean CLI error."""
    with pytest.raises(SystemExit) as info:
        main(["--requests-per-second", "5", "search", "cpi"])
    assert info.value.code == 1
    assert "exceeds the provider's limit" in capsys.readouterr().err
