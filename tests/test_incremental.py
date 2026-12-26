"""This module tests the incremental helpers: update_csv and new_observations."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the current year
import hashlib  # For recording a file as an earlier run left it
import logging  # For the level of the log lines
import shutil  # For copying a stored file

import pandas as pd  # For reading the updated CSV
import pytest  # For raises checks
import responses  # For mocking the service's answers
from wrapkit.incremental import SchemaChangeError  # For the column-change error
from wrapkit.io import write_frame  # For writing a file as an earlier run left it
from wrapkit.provenance import (
    read_record,  # For the record a script of the user's wrote
    record_path,  # For the record next to a file
    write_record,  # For recording an earlier release
)

from cso import CSOClient  # For clients with and without a cache
from cso.jsonstat import to_tidy  # For the tidy frame of a recorded answer
from cso.models import TableInfo  # For the metadata of a recorded answer
from tests.conftest import (
    CPI_FILTERS,  # For the CPI slice's filters
    DATASET,  # For the data method name
    METADATA,  # For the metadata method name
    add_periods,  # For registering a made-up table over given time codes
    add_rpc,  # For registering recorded answers
    body_of,  # For reading the JSON-RPC body sent
    load,  # For loading recorded answers
)


def _slice_with(value: float):
    """This function returns the CPI slice with its last value changed (a revision)."""
    data = load("dataset_cpm01_slice")
    data["result"]["value"][-1] = value
    return data


def _released(data, updated):
    """This function returns a recorded answer as a release of another time."""
    data["result"]["updated"] = updated
    return data


def _only(data, statistic):
    """This function returns the CPI slice with one of its two statistics."""
    cube = data["result"]
    category = cube["dimension"]["STATISTIC"]["category"]
    at = category["index"].index(statistic)
    half = len(cube["value"]) // 2
    category["index"] = [statistic]
    cube["size"][0] = 1
    cube["value"] = cube["value"][at * half : (at + 1) * half]
    return data


def _methods():
    """This function returns the JSON-RPC methods called so far, by their last word."""
    return [
        body_of(c.request)["method"].rsplit(".", 1)[-1] for c in list(responses.calls)
    ]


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
    """This function checks that a file that holds the table's current release costs one request."""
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
    responses.reset()
    later = "2026-02-12T11:00:00Z"
    add_rpc(METADATA, _released(load("metadata_cpm01"), later))
    add_rpc(DATASET, _released(_slice_with(9.9), later))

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


QUARTERS = ["20224", "20251", "20252", "20253"]


@responses.activate
def test_new_observations_with_five_digit_quarters(client):
    """This function checks that only quarters after the stored ones are new."""
    add_periods("TLIST(Q1)", QUARTERS, [1.0, 2.0, 3.0, 4.0])
    stored = client.data("TST01")

    assert client.new_observations(stored).empty
    assert client.new_observations(stored[:3])["period"].tolist() == ["20253"]


@responses.activate
def test_new_observations_from_rows_without_dates(client):
    """This function checks that stored rows without a date are placed by their period."""
    add_periods("TLIST(Q1)", QUARTERS, [1.0, 2.0, 3.0, 4.0])
    stored = client.data("TST01")[:3].assign(date=pd.NaT)

    assert client.new_observations(stored)["period"].tolist() == ["20253"]


@responses.activate
def test_new_observations_without_a_period_column(client):
    """This function checks that stored rows need no ``period`` when they are dated."""
    add_periods("TLIST(Q1)", QUARTERS, [1.0, 2.0, 3.0, 4.0])
    stored = client.data("TST01")[:3].drop(columns="period")

    assert client.new_observations(stored)["period"].tolist() == ["20253"]


@responses.activate
def test_update_fills_in_missing_dates_once(client, tmp_path):
    """This function checks that a file written without dates gets them all in one update."""
    add_periods("TLIST(Q1)", QUARTERS, [1.0, 2.0, 3.0, 4.0])
    path = tmp_path / "quarters.csv"
    client.data("TST01").assign(date=pd.NaT).to_csv(path, index=False)

    changed = client.update_csv(path, force=True, lookback_days=0)

    assert changed["period"].tolist() == QUARTERS
    assert pd.read_csv(path)["date"].tolist() == [
        "2022-10-01",
        "2025-01-01",
        "2025-04-01",
        "2025-07-01",
    ]
    assert client.update_csv(path, force=True, lookback_days=0).empty


@responses.activate
def test_periods_without_a_date_are_not_lost(client, tmp_path):
    """This function checks that a new period without a date is found by both incremental helpers."""
    weeks = ["2022W51", "2022W52"]
    add_periods("TLIST(W1)", weeks, [1.0, 2.0])
    path = tmp_path / "weeks.csv"
    client.update_csv(path, "TST01")
    responses.reset()
    add_periods("TLIST(W1)", [*weeks, "2022W53"], [1.0, 2.0, 3.0])

    assert client.new_observations(path)["period"].tolist() == ["2022W53"]
    assert client.update_csv(path, force=True)["period"].tolist() == ["2022W53"]
    assert client.new_observations(path).empty
    assert client.update_csv(path, force=True).empty


# --------------------------------------------------------------------------- #
# Which release a file holds
# --------------------------------------------------------------------------- #

MONTHS = ["202510", "202511", "202512"]
# Two releases of the made-up table: the first ends in October.
FIRST, SECOND = "2025-11-13T11:00:00Z", "2026-01-15T11:00:00Z"


def _release_first():
    """This function serves the first release of the made-up table."""
    responses.reset()
    add_periods("TLIST(M1)", MONTHS[:1], [1.0], updated=FIRST)


def _release_second():
    """This function serves the second release, with two more months."""
    responses.reset()
    add_periods("TLIST(M1)", MONTHS, [1.0, 2.0, 3.0], updated=SECOND)


@responses.activate
def test_a_file_written_again_after_the_release_is_fetched(client, tmp_path):
    """This function checks that a checkout or copy (same bytes, today's file time) is not called current."""
    _release_first()
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01")
    copied = tmp_path / "copy.csv"
    shutil.copyfile(path, copied)
    _release_second()

    # The file with its record, and the file alone: both lack two months.
    assert client.update_csv(path)["period"].tolist() == MONTHS[1:]
    assert client.update_csv(copied)["period"].tolist() == MONTHS[1:]


@responses.activate
def test_a_copy_with_its_record_is_current(client, tmp_path):
    """This function checks that the record next to the file says which release it holds, wherever it is."""
    _release_second()
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01")
    clone = tmp_path / "clone"
    shutil.copytree(tmp_path, clone, ignore=shutil.ignore_patterns("clone"))
    responses.calls.reset()

    assert client.update_csv(clone / "months.csv").empty
    assert _methods() == ["ReadMetadata"]


@responses.activate
def test_a_file_without_a_record_is_fetched_once(client, tmp_path):
    """This function checks that a file of an earlier version, or an export, is fetched, then recorded."""
    _release_second()
    path = tmp_path / "months.csv"
    client.to_csv(path, "TST01", end="2025-10")
    assert client.update_csv(path)["period"].tolist() == MONTHS[1:]

    complete = tmp_path / "complete.csv"
    client.to_csv(complete, "TST01")
    before = complete.read_bytes()
    responses.calls.reset()
    assert client.update_csv(complete).empty
    assert client.update_csv(complete).empty
    assert _methods() == ["ReadMetadata", "ReadDataset", "ReadMetadata"]
    assert complete.read_bytes() == before


@responses.activate
def test_a_release_before_ten_is_recognised(client, tmp_path):
    """This function checks that a file is called current when the hour of the release has one digit."""
    add_periods("TLIST(M1)", MONTHS, [1.0, 2.0, 3.0], updated="2026-09-08T9:48:15.267Z")
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01")
    responses.calls.reset()

    assert client.update_csv(path).empty
    assert _methods() == ["ReadMetadata"]


@responses.activate
def test_an_edited_file_is_fetched(client, tmp_path):
    """This function checks that a file changed since it was recorded is not called current."""
    _release_second()
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01")
    lines = path.read_text("utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:-1]), "utf-8", newline="")

    assert client.update_csv(path)["period"].tolist() == ["202512"]


@responses.activate
def test_other_line_ends_are_the_same_file(client, tmp_path):
    """This function checks that a file whose line ends Git changed on a checkout is still current, its record too."""
    _release_second()
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01")
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    record = record_path(path).read_bytes()
    responses.calls.reset()

    assert client.update_csv(path).empty
    assert _methods() == ["ReadMetadata"]
    assert record_path(path).read_bytes() == record


@responses.activate
def test_a_record_of_something_else_is_kept(client, tmp_path):
    """This function checks that a provenance record a script wrote is not replaced, and vouches for nothing."""
    _release_second()
    path = tmp_path / "months.csv"
    client.to_csv(path, "TST01", end="2025-10")
    write_record(path, client.recorder.retrievals(), extra={"paper": "A"})
    record = read_record(path)

    assert client.update_csv(path)["period"].tolist() == MONTHS[1:]
    assert client.update_csv(path).empty
    assert _methods()[-2:] == ["ReadMetadata", "ReadDataset"]
    assert read_record(path) == record
    assert record.retrievals


@pytest.mark.parametrize("text", ["", "{}", "[1]", "not JSON"])
@responses.activate
def test_an_unreadable_record_is_no_record(client, tmp_path, text):
    """This function checks that a damaged record means a fetch, not an error."""
    _release_second()
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01")
    record_path(path).write_text(text, "utf-8")
    responses.calls.reset()

    assert client.update_csv(path).empty
    assert client.update_csv(path).empty
    assert _methods() == ["ReadMetadata", "ReadDataset", "ReadMetadata"]


@responses.activate
def test_one_series_does_not_make_the_whole_file_current(client, tmp_path):
    """This function checks that a call with filters after a release leaves the other series to be fetched."""
    index = {"statistic": "CPM01C08"}
    cube = load("dataset_cpm01_slice")["result"]
    frame = to_tidy(cube, TableInfo.from_dict(cube))
    # The file holds the rates of an earlier release, which ended in October.
    held = frame[(frame["statistic"] == "CPM01C07") & (frame["period"] <= "202510")]
    path = tmp_path / "cpi.csv"
    write_frame(held, path, "csv")
    entries = {"cso_release": "2025-11-13T11:00:00+00:00", "cso_language": "en"}
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    write_record(path, (), data_sha256=digest, extra=entries)
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, _only(load("dataset_cpm01_slice"), "CPM01C08"))
    client.update_csv(path, "CPM01", index)
    responses.reset()
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")

    changed = client.update_csv(path)

    assert set(changed["statistic"]) == {"CPM01C07"}
    assert set(changed["period"]) == {"202511", "202512"}
    # Now the whole file holds the release; a series added to it keeps it so.
    client.update_csv(path, "CPM01", index)
    responses.calls.reset()
    assert client.update_csv(path).empty
    assert _methods() == ["ReadMetadata"]


@responses.activate
def test_a_time_filter_does_not_make_the_file_current(client, tmp_path):
    """This function checks that a first run for some periods leaves the others to a later update."""
    _release_second()
    path = tmp_path / "months.csv"
    client.update_csv(path, "TST01", {"time": MONTHS[:1]})
    responses.calls.reset()

    client.update_csv(path)

    assert _methods() == ["ReadMetadata", "ReadDataset"]


@responses.activate
def test_a_cached_answer_keeps_its_own_release(tmp_path):
    """This function checks that data cached before a release are not recorded as the new release."""
    _release_first()
    CSOClient(cache_dir=tmp_path / "cache").data("TST01")
    _release_second()
    path = tmp_path / "months.csv"
    # The metadata are fresh, the data come from the cache.
    CSOClient(cache_dir=tmp_path / "cache").update_csv(path, "TST01")
    assert len(pd.read_csv(path)) == 1

    assert CSOClient().update_csv(path)["period"].tolist() == MONTHS[1:]


@responses.activate
def test_cached_metadata_do_not_make_the_file_current(tmp_path):
    """This function checks that periods asked for from metadata older than the data are not all there is."""
    _release_first()
    path = tmp_path / "months.csv"
    cached = CSOClient(cache_dir=tmp_path / "cache")
    cached.to_csv(path, "TST01")
    cached.metadata("TST01")
    _release_second()
    # The time codes come from the cached metadata, which end in October.
    cached.update_csv(path)
    asked = body_of(responses.calls[-1].request)["params"]["dimension"]
    assert asked["TLIST(M1)"]["category"]["index"] == MONTHS[:1]
    responses.calls.reset()

    CSOClient().update_csv(path)

    assert _methods() == ["ReadMetadata", "ReadDataset"]


# --------------------------------------------------------------------------- #
# The language of a file
# --------------------------------------------------------------------------- #


def _serve_msa03(language, label):
    """This function serves ``MSA03`` in a language, its statistics' label included."""
    responses.reset()
    data = load("dataset_msa03")
    cube = data["result"]
    cube["extension"]["language"]["code"] = language
    labels = cube["dimension"]["STATISTIC"]["category"]["label"]
    labels.update(dict.fromkeys(labels, label))
    add_rpc(METADATA, data)
    add_rpc(DATASET, data)


@pytest.mark.parametrize("filters", [None, {"time": "2025"}])
@responses.activate
def test_an_update_in_the_other_language_is_refused(client, tmp_path, filters):
    """This function checks that a file with English labels does not get Irish ones for its last years."""
    _serve_msa03("en", "Services")
    path = tmp_path / "services.csv"
    client.update_csv(path, "MSA03", filters)
    before = path.read_bytes()
    _serve_msa03("ga", "Seirbhísí")

    with pytest.raises(ValueError, match="two languages in one series"):
        CSOClient(lang="ga").update_csv(path, force=True)
    assert path.read_bytes() == before


@responses.activate
def test_a_table_without_irish_labels_is_updated(client, tmp_path):
    """This function checks that the language of the answer counts, not the one asked for."""
    _serve_msa03("en", "Services")
    path = tmp_path / "services.csv"
    client.update_csv(path, "MSA03")

    # The service answers in English when a table has no Irish metadata.
    assert CSOClient(lang="ga").update_csv(path, force=True).empty


@responses.activate
def test_a_reworded_label_leaves_the_file_in_date_order(client, tmp_path):
    """This function checks that rows with a new label stay in their place, and that a long look-back renews the rest."""
    _serve_msa03("en", "Services")
    path = tmp_path / "services.csv"
    client.update_csv(path, "MSA03")
    codes = ["statistic", "nace_rev_2_sector", "period"]
    order = pd.read_csv(path, dtype=str)[codes]
    _serve_msa03("en", "A better name")
    record_path(path).unlink()  # as version 0.3.0 left it

    client.update_csv(path)

    stored = pd.read_csv(path, dtype=str)
    assert set(stored["statistic_label"]) == {"Services", "A better name"}
    assert stored[codes].equals(order)
    client.update_csv(path, force=True, lookback_days=40000)
    assert set(pd.read_csv(path)["statistic_label"]) == {"A better name"}


# --------------------------------------------------------------------------- #
# Files with several slices
# --------------------------------------------------------------------------- #


def _two_slices(client):
    """This function returns the index for all items and the rate for food: two of four combinations."""
    frame = client.data("CPM01", CPI_FILTERS)
    pair = frame["statistic"] + " " + frame["commodity_group"]
    return frame[pair.isin(["CPM01C08 -", "CPM01C07 01"])]


@responses.activate
def test_only_stored_combinations_are_updated(client, tmp_path, caplog):
    """This function checks that a file with two slices does not gain the other combinations of their codes."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    held = _two_slices(client)
    path = tmp_path / "cpi.csv"
    held[held["period"] < "202512"].to_csv(path, index=False)

    assert len(client.new_observations(path)) == 2
    with caplog.at_level(logging.INFO, logger="cso"):
        changed = client.update_csv(path, lookback_days=31)

    assert changed["period"].tolist() == ["202512", "202512"]
    stored = pd.read_csv(path, dtype={"commodity_group": str})
    series = stored.groupby(["statistic", "commodity_group"]).size()
    assert series.to_dict() == {("CPM01C07", "01"): 6, ("CPM01C08", "-"): 6}
    # The table has 8 statistics for each commodity group.
    groups = len(client.metadata("CPM01").dimension("commodity_group").codes)
    assert f"hold 2 of the {8 * groups} series of table CPM01" in caplog.text


@responses.activate
def test_a_combination_named_in_filters_is_added_in_full(client, tmp_path):
    """This function checks that a series missing from the file comes with its whole history when asked for."""
    add_rpc(METADATA, "metadata_cpm01")
    add_rpc(DATASET, "dataset_cpm01_slice")
    path = tmp_path / "cpi.csv"
    _two_slices(client).to_csv(path, index=False)

    changed = client.update_csv(path, "CPM01", CPI_FILTERS, lookback_days=31)

    assert len(changed) == 12
    assert set(changed["period"]) == {f"2025{month:02d}" for month in range(7, 13)}


@responses.activate
def test_a_projection_is_checked_from_today(client, tmp_path):
    """This function checks that the look-back of a table with future periods starts from today, not from the last one."""
    years = [str(year) for year in range(2020, 2101)]
    add_periods("TLIST(A1)", years, [1.0] * len(years), updated=FIRST)
    path = tmp_path / "projection.csv"
    client.update_csv(path, "TST01")
    responses.reset()
    add_periods("TLIST(A1)", years, [2.0] * len(years), updated=SECOND)

    changed = client.update_csv(path)

    # The whole projection is new, not only its last two years.
    this_year = dt.datetime.now(dt.UTC).year
    assert {str(year) for year in range(this_year, 2101)} <= set(changed["period"])
    assert "2020" not in set(changed["period"])
