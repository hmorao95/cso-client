"""
This module holds one optional smoke test against the live CSO API.

Deselected by default; run it with ``uv run pytest -m live --no-cov``. It
sends three requests (search, metadata, a small slice), spaced by the client's
throttle, so it takes about 20 seconds.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For test fixtures and checks

from cso import CSOClient  # For the client under test


@pytest.mark.live
def test_live_cpi_slice():
    """This function checks that search, metadata and a 12-month slice of the CPI come back sensibly."""
    # wrapkit's sleep fixture leaves tests marked ``live`` alone: the throttle
    # really sleeps here.
    with CSOClient() as client:
        assert any(
            hit.code.startswith("CPM") for hit in client.search("consumer price index")
        )
        frame = client.data(
            "CPM01", {"statistic": "CPM01C07", "commodity_group": "-"}, last=12
        )
    assert len(frame) == 12
    assert frame["unit"].eq("%").all()
