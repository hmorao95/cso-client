"""This module tests the incremental helpers: update_csv and new_observations."""

from __future__ import annotations  # For postponed evaluation of annotations

import os  # For backdating a file's modified time

import pandas as pd  # For reading the updated CSV
import pytest  # For raises checks
import responses  # For mocking the service's answers
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from tests.conftest import (
    CPI_FILTERS,  # For the CPI slice's filters
    DATASET,  # For the data method name
    METADATA,  # For the metadata method name
    add_rpc,  # For registering recorded answers
    body_of,  # For reading the JSON-RPC body sent
    load,  # For loading recorded answers
)


def _slice_with(value: float):
    """This function returns the CPI slice with its last value changed (a revision)."""
    data = load("dataset_cpm01_slice")
    data["result"]["value"][-1] = value
    return data


def _age(path, seconds=10 * 365 * 86400):
    """This function makes a file look written long ago (before the table's release)."""
    stamp = path.stat().st_mtime - seconds
    os.utime(path, (stamp, stamp))


@responses.activate
def test_first_run_writes_the_slice(client, tmp_path):
    """This function checks that a missing file is created with the whole slice."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"

    changed = client.update_csv(path, "CPM01", CPI_FILTERS)

    assert len(changed) == 24
    stored = pd.read_csv(path, dtype=str)
    assert len(stored) == 24
    assert stored.columns.tolist()[:3] == ["date", "table", "statistic"]
    assert set(stored["commodity_group"]) == {"-", "01"}


@responses.activate
def test_unchanged_table_is_not_fetched(client, tmp_path):
    """This function checks that a table not released since the file was written costs one request."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    client.update_csv(path, "CPM01", CPI_FILTERS)
    before = path.read_bytes()
    calls = len(responses.calls)

    changed = client.update_csv(path)

    assert changed.empty
    assert len(responses.calls) == calls + 1
    assert path.read_bytes() == before


@responses.activate
def test_revisions_are_picked_up(client, tmp_path):
    """This function checks that after a release, revised values overwrite the stored ones."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    client.update_csv(path, "CPM01", CPI_FILTERS)
    _age(path)
    responses.reset()
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, _slice_with(9.9))

    changed = client.update_csv(path, lookback_days=61)

    assert changed[["statistic", "commodity_group", "period"]].to_numpy().tolist() == [
        ["CPM01C07", "01", "202512"]
    ]
    assert changed["value"].tolist() == [9.9]
    stored = pd.read_csv(path, dtype={"commodity_group": str, "period": str})
    assert len(stored) == 24
    row = stored[
        (stored["statistic"] == "CPM01C07")
        & (stored["commodity_group"] == "01")
        & (stored["period"] == "202512")
    ]
    assert row["value"].tolist() == [9.9]
    # The stored codes become the filters; the start is the look-back date.
    params = body_of(responses.calls[-1].request)["params"]
    assert params["dimension"]["STATISTIC"]["category"]["index"] == [
        "CPM01C08",
        "CPM01C07",
    ]
    assert params["dimension"]["C01779V03424"]["category"]["index"] == ["-", "01"]
    assert params["dimension"]["TLIST(M1)"]["category"]["index"][0] == "202510"


@responses.activate
def test_force_without_changes_leaves_file(client, tmp_path):
    """This function checks that ``force=True`` fetches; with nothing new the file is untouched."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    client.update_csv(path, "CPM01", CPI_FILTERS)
    before = path.read_bytes()

    changed = client.update_csv(path, force=True, lookback_days=0)

    assert changed.empty
    assert path.read_bytes() == before


@responses.activate
def test_other_columns_are_refused(client, tmp_path):
    """This function checks that a stored file with other columns raises and is left as it is."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    client.update_csv(path, "CPM01", CPI_FILTERS)
    stored = pd.read_csv(path, dtype=str)
    stored["note"] = "x"
    stored.to_csv(path, index=False)
    before = path.read_bytes()

    with pytest.raises(SchemaChangeError, match="note"):
        client.update_csv(path, force=True)
    assert path.read_bytes() == before


@responses.activate
def test_new_observations(client, tmp_path):
    """This function checks that only periods after each series' last stored one are returned."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    frame = client.data("CPM01", CPI_FILTERS)
    older = frame[frame["period"] < "202511"]

    new = client.new_observations(older)

    assert sorted(set(new["period"])) == ["202511", "202512"]
    assert len(new) == 8


@responses.activate
def test_new_observations_from_csv_with_filters(client, tmp_path):
    """This function checks that explicit filters fetch that slice; unseen series come in full."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    frame = client.data("CPM01", CPI_FILTERS)
    frame[frame["statistic"] == "CPM01C07"].to_csv(path, index=False)

    new = client.new_observations(path, "CPM01", CPI_FILTERS)

    assert set(new["statistic"]) == {"CPM01C08"}
    assert len(new) == 12


def test_negative_lookback(client, tmp_path):
    """This function checks that a negative look-back is refused."""
    with pytest.raises(ValueError, match="lookback_days"):
        client.update_csv(tmp_path / "x.csv", "CPM01", lookback_days=-1)


def test_first_run_needs_a_table(client, tmp_path):
    """This function checks that without a file, the table must be named."""
    with pytest.raises(ValueError, match="Name the table"):
        client.update_csv(tmp_path / "x.csv")


def test_one_table_per_file(client):
    """This function checks that stored rows of several tables are refused."""
    mixed = pd.DataFrame(
        {"table": ["A1", "B2"], "period": ["2024", "2024"], "value": [1.0, 2.0]}
    )
    with pytest.raises(ValueError, match="several tables"):
        client.new_observations(mixed)


def test_table_must_match_the_file(client):
    """This function checks that a table other than the stored one is refused."""
    stored = pd.DataFrame({"table": ["A1"], "period": ["2024"], "value": [1.0]})
    with pytest.raises(ValueError, match="is table A1, not B2"):
        client.new_observations(stored, "B2")


def test_foreign_file(client):
    """This function checks that a file without a table column was not written by this library."""
    with pytest.raises(ValueError, match="no 'table' column"):
        client.new_observations(pd.DataFrame({"x": [1]}))


@responses.activate
def test_missing_columns(client, tmp_path):
    """This function checks that a stored file without this table's columns is refused."""
    add_rpc(METADATA, "metadata_cpm01")
    path = tmp_path / "cpi.csv"
    pd.DataFrame(
        {
            "date": ["2025-01-01"],
            "table": ["CPM01"],
            "period": ["202501"],
            "value": [1.0],
        }
    ).to_csv(path, index=False)
    _age(path)
    with pytest.raises(ValueError, match="missing column"):
        client.update_csv(path)


@responses.activate
def test_metadata_without_release_time_fetches(client, tmp_path):
    """This function checks that without an ``updated`` time the table is always fetched."""
    meta = load("metadata_cpm01")
    del meta["result"]["updated"]
    add_rpc(METADATA, meta)
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    client.update_csv(path, "CPM01", CPI_FILTERS)
    calls = len(responses.calls)
    client.update_csv(path)
    assert len(responses.calls) == calls + 2


@responses.activate
def test_naive_release_time(client, tmp_path):
    """This function checks that a release time without a zone is read as UTC."""
    meta = load("metadata_cpm01")
    meta["result"]["updated"] = "2026-01-15T11:00:00"
    add_rpc(METADATA, meta)
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    client.update_csv(path, "CPM01", CPI_FILTERS)
    calls = len(responses.calls)
    client.update_csv(path)
    assert len(responses.calls) == calls + 1
