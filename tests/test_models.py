"""This module tests the typed models."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For expected timestamps

import pytest  # For parametrized cases and raises checks

from cso.models import (
    RecentTable,  # For the collection model under test
    SearchResult,  # For the search model under test
    TableInfo,  # For the metadata model under test
    api_datetime,  # For the timestamp reader under test
    dimensions_of,  # For the dimension reader under test
)
from tests.conftest import load  # For loading recorded answers


def test_table_info_from_metadata():
    """This function checks that the CPI metadata gives the dimensions, units and release details."""
    info = TableInfo.from_dict(load("metadata_cpm01")["result"])

    assert info.code == "CPM01"
    assert info.label == "Consumer Price Index"
    assert info.updated == dt.datetime(2026, 1, 15, 11, tzinfo=dt.UTC)
    assert info.frequency == "monthly"
    assert info.periods[0] == "202401"
    assert info.periods[-1] == "202512"
    assert info.copyright == "Central Statistics Office, Ireland"
    assert info.subject == "Prices"
    assert info.archived is True
    assert info.links["text/csv"].endswith("ReadDataset/CPM01/CSV/1.0/en")
    assert [d.column for d in info.dimensions] == [
        "statistic",
        "period",
        "commodity_group",
    ]
    stat = info.statistic
    assert stat is not None
    assert stat.units["CPM01C07"] == "%"
    assert stat.decimals["CPM01C07"] == 1
    assert info.classifications[0].label_of("-") == "All items"
    assert info.classifications[0].label_of("ZZ") == "ZZ"
    assert len(info.notes) == 2


@pytest.mark.parametrize(
    "key",
    [
        "STATISTIC",
        "statistic",
        "Statistic",
        "C01779V03424",
        "Commodity Group",
        "commodity_group",
        "time",
        "TLIST(M1)",
        "Month",
    ],
)
def test_dimension_lookup(key):
    """This function checks that a dimension is found by id, label or column, ignoring case."""
    info = TableInfo.from_dict(load("metadata_cpm01")["result"])
    assert info.dimension(key).id in {"STATISTIC", "C01779V03424", "TLIST(M1)"}


def test_unknown_dimension():
    """This function checks that an unknown dimension names the ones the table has."""
    info = TableInfo.from_dict(load("metadata_cpm01")["result"])
    with pytest.raises(KeyError, match="Commodity Group"):
        info.dimension("Sex")


def test_columns_avoid_clashes():
    """This function checks that a classification whose label clashes takes its id instead."""
    dataset = {
        "id": ["A", "B", "C"],
        "dimension": {
            "A": {"label": "Period", "category": {"index": {"x": 0}}},
            "B": {"label": "Region", "category": {"label": {"r1": "One"}}},
            "C": {"label": "Region", "category": {"index": ["r2"]}},
        },
    }
    dims = dimensions_of(dataset)
    assert [d.column for d in dims] == ["a", "region", "c"]
    assert [d.role for d in dims] == ["classification"] * 3
    assert dims[0].codes == ("x",)
    assert dims[1].codes == ("r1",)


def test_table_without_time_or_statistic():
    """This function checks that a table may lack time or a statistic."""
    info = TableInfo.from_dict(
        {"id": ["X"], "dimension": {"X": {"category": {"index": ["1"]}}}}
    )
    assert info.time is None
    assert info.statistic is None
    assert not info.frequency
    assert info.periods == ()
    assert info.updated is None


def test_api_datetime():
    """This function checks that timestamps with and without a zone are read and junk is None."""
    assert api_datetime("2026-12-10T11:00:00.000Z") == dt.datetime(
        2026, 12, 10, 11, tzinfo=dt.UTC
    )
    naive = api_datetime("2026-12-10T11:00:00")
    assert naive is not None
    assert naive.tzinfo is None
    assert naive.isoformat() == "2026-12-10T11:00:00"
    assert api_datetime("soon") is None
    assert api_datetime(None) is None


def test_search_result():
    """This function checks that a search hit keeps the code, title and covered periods."""
    hit = SearchResult.from_dict(load("search_cpi")["result"][0])
    assert hit.code == "CPM23"
    assert hit.title == "EU Harmonised Index of Consumer Prices"
    assert hit.frequency == "Month"
    assert hit.first_period == "1996 November"
    assert hit.n_periods == 4
    assert hit.released is not None
    assert hit.released.isoformat() == "2026-12-10T11:00:00"
    assert hit.classifications == ("Commodity Group",)
    empty = SearchResult.from_dict({})
    assert not empty.first_period


def test_recent_table():
    """This function checks that a collection item keeps the time dimension and its periods."""
    item = RecentTable.from_dict(load("collection_recent")["result"]["link"]["item"][0])
    assert item.code == "VSA111"
    assert item.time_dimension == "TLIST(A1)"
    assert item.periods[0] == "2007"
    assert item.dimensions["STATISTIC"] == "STATISTIC"
    assert item.copyright == "Central Statistics Office, Ireland"
    assert item.updated is not None
    assert item.updated.tzinfo is not None
