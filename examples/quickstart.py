"""
This module is a runnable tour of cso-client (calls the live CSO PxStat API).

Run with ``uv run python examples/quickstart.py``. The CSO throttles data
requests, so the client spaces them 20 seconds apart: this takes a minute.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from cso import CSOClient  # For the client the tour drives

with CSOClient() as client:
    # Which tables are about consumer prices?
    print(client.search_frame("consumer price index").head())

    # What the CPI table holds: dimensions, codes, last release.
    info = client.metadata("CPM01")
    print(info.label, info.frequency, info.updated, info.periods[-1])

    # Annual CPI inflation, all items and food, since 2024, in the tidy shape.
    print(
        client.data(
            "CPM01",
            {"statistic": "CPM01C07", "commodity_group": ["-", "01"]},
            start="2024",
        ).tail()
    )

    # The same as a wide table, one column per series.
    print(client.data("CPM01", {"statistic": "CPM01C07"}, last=6, wide=True))
