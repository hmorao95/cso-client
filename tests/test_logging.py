"""Tests for the library's logging."""

from __future__ import annotations

import logging

import responses

from tests.conftest import DATASET, add_rpc


def test_library_is_silent_by_default():
    """Importing the package only attaches a NullHandler to its logger."""
    log = logging.getLogger("cso")
    assert any(isinstance(h, logging.NullHandler) for h in log.handlers)


@responses.activate
def test_requests_and_summaries_are_logged(client, caplog):
    """Each call logs its method at DEBUG; each fetch a summary at INFO."""
    add_rpc(DATASET, "dataset_msa03")
    with caplog.at_level(logging.DEBUG, logger="cso"):
        client.data("MSA03")

    assert "GET PxStat.Data.Cube_API.ReadDataset" in caplog.text
    assert "HTTP 200 for ReadDataset" in caplog.text
    info = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert info == ["Fetched 240 observations of table MSA03"]


@responses.activate
def test_cache_hits_are_logged(tmp_path, caplog):
    """A cache hit is logged at DEBUG."""
    from cso import CSOClient

    add_rpc(DATASET, "dataset_msa03")
    client = CSOClient(cache_dir=tmp_path)
    with caplog.at_level(logging.DEBUG, logger="cso"):
        client.data("MSA03")
        client.data("MSA03")
    assert "Cache hit" in caplog.text
