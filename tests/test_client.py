"""This module tests :class:`cso.CSOClient` against recorded answers."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For dates and timestamps
import logging  # For the level of the request lines

import pandas as pd  # For expected timestamps
import pytest  # For raises checks and parametrized cases
import responses  # For mocking the service's answers

from cso import (
    BlockedError,  # For the web-page error
    CSOClient,  # For the client under test
    CSOHTTPError,  # For the HTTP error
    CSORPCError,  # For the JSON-RPC error
    CSOThrottledError,  # For the throttling error
    TableNotFoundError,  # For the unknown-table error
)
from cso.client import (  # The helpers under test
    _bounds,  # For the start and end bounds
    _day,  # For dates
    _values,  # For filter values
)
from tests.conftest import (
    BASE,  # For the service URL
    COLLECTION,  # For the collection method name
    CPI_FILTERS,  # For the CPI slice's filters
    DATASET,  # For the data method name
    METADATA,  # For the metadata method name
    SEARCH,  # For the search method name
    add_cpi,  # For registering the CPI answers
    add_periods,  # For registering a made-up table over given time codes
    add_rpc,  # For registering recorded answers
    body_of,  # For reading the JSON-RPC body sent
    load,  # For loading recorded answers
)

# --------------------------------------------------------------------------- #
# Construction
# --------------------------------------------------------------------------- #


def test_bad_language():
    """This function checks that only English and Irish are offered."""
    with pytest.raises(ValueError, match="lang must be one of en, ga"):
        CSOClient(lang="fr")


def test_irish_is_accepted():
    """This function checks that ``lang="GA"`` is normalised to ``ga``."""
    assert CSOClient(lang="GA").lang == "ga"


def test_session_is_reused_and_left_open():
    """This function checks that a caller's session is used and not closed by the client."""
    import requests  # For a caller's own session

    session = requests.Session()
    with CSOClient(session=session) as client:
        assert client._session is session
    assert session.adapters  # still usable


def test_repr_shows_the_timeout_and_language():
    """This function checks that the client describes itself by its class, timeout and language."""
    assert repr(CSOClient(timeout=30, lang="ga")) == "CSOClient(timeout=30, lang='ga')"


@responses.activate
def test_own_user_agent_through_a_callers_session():
    """This function checks that the client's User-Agent is sent even when the caller's session has one."""
    import requests  # For a caller's own session

    add_rpc(SEARCH, "search_cpi")
    session = requests.Session()
    session.headers["User-Agent"] = "my-app/1.0"
    CSOClient(session=session).search("cpi")
    assert "cso-client/" in responses.calls[0].request.headers["User-Agent"]


# --------------------------------------------------------------------------- #
# Search and collection
# --------------------------------------------------------------------------- #


@responses.activate
def test_search(client):
    """This function checks that the search sends the words and language, and parses the hits."""
    add_rpc(SEARCH, "search_cpi")
    hits = client.search("  consumer price index ")

    assert [h.code for h in hits] == ["CPM23", "CPA01", "CPM01"]
    body = body_of(responses.calls[0].request)
    assert body["jsonrpc"] == "2.0"
    assert body["params"] == {"Search": "consumer price index", "LngIsoCode": "en"}
    assert "cso-client/" in responses.calls[0].request.headers["User-Agent"]


@responses.activate
def test_search_frame(client):
    """This function checks that the hits come back as a DataFrame."""
    add_rpc(SEARCH, "search_cpi")
    frame = client.search_frame("consumer price index")
    assert frame.columns.tolist()[:3] == ["table", "title", "subject"]
    assert frame.loc[2, "table"] == "CPM01"
    assert frame.loc[2, "archived"]
    assert frame.loc[0, "released"] == pd.Timestamp("2026-12-10 11:00")


@responses.activate
def test_search_without_hits(client):
    """This function checks that a null result is no hits; the frame keeps its columns."""
    add_rpc(SEARCH, {"jsonrpc": "2.0", "result": None, "id": "1"})
    frame = client.search_frame("zzzz")
    assert frame.empty
    assert "table" in frame.columns


def test_blank_search(client):
    """This function checks that a blank query is refused before any request."""
    with pytest.raises(ValueError, match="words to search"):
        client.search("  ")


@responses.activate
def test_recent_tables(client):
    """This function checks that the collection since a date comes back newest first."""
    add_rpc(COLLECTION, "collection_recent")
    tables = client.recent_tables("2026-12-11")

    assert body_of(responses.calls[0].request)["params"] == {
        "language": "en",
        "datefrom": "2026-12-11",
    }
    assert {t.code for t in tables} == {"VSA111", "VSM01", "HTQ21"}
    stamps = [t.updated for t in tables]
    assert stamps == sorted(stamps, reverse=True)


@responses.activate
def test_a_release_before_ten_is_listed_in_its_place(client):
    """This function checks that an hour without a leading zero is read, so the list stays newest first."""
    data = load("collection_recent")
    items = data["result"]["link"]["item"]
    stamps = [
        "2026-12-09T11:00:00.000Z",
        "2026-12-11T9:48:15.267Z",
        "2026-12-10T11:00:00Z",
    ]
    for item, stamp in zip(items, stamps, strict=True):
        item["updated"] = stamp
    add_rpc(COLLECTION, data)

    tables = client.recent_tables("2026-12-09")

    assert tables[0].code == items[1]["extension"]["matrix"]
    assert tables[0].updated == dt.datetime(2026, 12, 11, 9, 48, 15, 267000, dt.UTC)


@responses.activate
def test_recent_frame_default_week(client):
    """This function checks that by default the last seven days are asked for."""
    add_rpc(COLLECTION, "collection_recent")
    frame = client.recent_frame()
    sent = body_of(responses.calls[0].request)["params"]["datefrom"]
    expected = dt.datetime.now(dt.UTC).date() - dt.timedelta(days=7)
    assert sent == expected.isoformat()
    assert frame.columns.tolist() == [
        "table",
        "label",
        "updated",
        "time_dimension",
        "first_period",
        "last_period",
        "copyright",
    ]
    assert set(frame["time_dimension"]) == {"TLIST(A1)", "TLIST(M1)", "TLIST(Q1)"}


@responses.activate
def test_recent_tables_empty(client):
    """This function checks that a null result lists nothing."""
    add_rpc(COLLECTION, {"jsonrpc": "2.0", "result": None, "id": "1"})
    assert client.recent_tables(dt.date(2026, 12, 11)) == []


def test_day_argument():
    """This function checks that dates, datetimes and ISO text are accepted; other text is not."""
    assert _day(dt.datetime(2026, 12, 1, 9, tzinfo=dt.UTC)) == "2026-12-01"
    assert _day(dt.date(2026, 12, 1)) == "2026-12-01"
    assert _day(" 2026-12-01 ") == "2026-12-01"
    with pytest.raises(ValueError, match="since must be a date"):
        _day("last week")


# --------------------------------------------------------------------------- #
# Metadata
# --------------------------------------------------------------------------- #


@responses.activate
def test_metadata(client):
    """This function checks that ReadMetadata asks for JSON-stat 2.0 in the client's language."""
    add_rpc(METADATA, "metadata_cpm01")
    info = client.metadata(" CPM01 ")
    assert info.code == "CPM01"
    assert body_of(responses.calls[0].request)["params"] == {
        "matrix": "CPM01",
        "language": "en",
        "format": {"type": "JSON-stat", "version": "2.0"},
    }


@responses.activate
def test_unknown_table(client):
    """This function checks that a null result means the table does not exist."""
    add_rpc(METADATA, "result_null")
    add_rpc(DATASET, "result_null")
    with pytest.raises(TableNotFoundError, match="NOPE99"):
        client.metadata("NOPE99")
    with pytest.raises(TableNotFoundError) as info:
        client.data("NOPE99")
    assert info.value.table == "NOPE99"


def test_blank_table(client):
    """This function checks that a blank table code is refused."""
    with pytest.raises(ValueError, match="table code"):
        client.metadata(" ")


@responses.activate
def test_dimensions(client):
    """This function checks that every category of every dimension is listed, with units for statistics."""
    add_rpc(METADATA, "metadata_cpm01")
    frame = client.dimensions("CPM01")

    assert len(frame) == 8 + 24 + 13
    row = frame[frame["code"] == "CPM01C07"].iloc[0]
    assert row["role"] == "metric"
    assert row["unit"] == "%"
    assert row["column"] == "statistic"
    month = frame[frame["code"] == "202512"].iloc[0]
    assert month["label"] == "2025 December"
    assert month["role"] == "time"


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #


@responses.activate
def test_whole_table_is_one_request(client):
    """This function checks that without filters the whole table comes in one request."""
    add_rpc(DATASET, "dataset_msa03", matrix="MSA03")
    frame = client.data("MSA03")

    assert len(responses.calls) == 1
    params = body_of(responses.calls[0].request)["params"]
    assert params["id"] == []
    assert params["dimension"] == {}
    assert params["extension"]["matrix"] == "MSA03"
    assert params["extension"]["format"] == {"type": "JSON-stat", "version": "2.0"}
    assert len(frame) == 240


@responses.activate
def test_filters_go_to_the_server(client):
    """This function checks that filters are checked against the metadata, then sent as a query."""
    add_cpi()
    frame = client.data(
        "CPM01",
        {
            "STATISTIC": ["Consumer Price Index (Base Dec 2023=100)", "CPM01C07"],
            "Commodity Group": "All items,01",
        },
    )

    assert len(responses.calls) == 2
    params = body_of(responses.calls[1].request)["params"]
    assert params["class"] == "query"
    assert params["id"] == ["STATISTIC", "C01779V03424"]
    assert params["dimension"]["STATISTIC"] == {
        "category": {"index": ["CPM01C08", "CPM01C07"]}
    }
    assert params["dimension"]["C01779V03424"]["category"]["index"] == ["-", "01"]
    assert len(frame) == 24


@responses.activate
def test_label_with_commas_is_one_category(client):
    """This function checks that a label containing commas is not split when it is a label itself."""
    add_cpi()
    client.data(
        "CPM01", {"commodity_group": "Housing, water, electricity, gas and other fuels"}
    )
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["C01779V03424"]["category"]["index"] == ["04"]


@responses.activate
def test_start_end_and_last_select_periods(client):
    """This function checks that bounds and ``last`` become a list of time codes."""
    add_cpi()
    frame = client.data("CPM01", CPI_FILTERS, start="2025-03", end="2025", last=4)

    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["TLIST(M1)"]["category"]["index"] == [
        "202509",
        "202510",
        "202511",
        "202512",
    ]
    # The served slice holds Jul-Dec; the bounds also trim it client-side.
    assert frame["period"].min() == "202507"
    assert frame["date"].max() == pd.Timestamp("2025-12-01")


@responses.activate
@pytest.mark.parametrize("writer", ["to_csv", "to_excel", "to_parquet"])
def test_start_after_end_is_refused_before_any_request(client, tmp_path, writer):
    """This function checks that exchanged bounds raise, ask for nothing and leave an existing file as it was."""
    add_cpi()
    path = tmp_path / "cpi.xlsx"
    path.write_bytes(b"the earlier file")
    with pytest.raises(ValueError, match=r"start \(2025-06\) is after end \(2024\)"):
        getattr(client, writer)(path, "CPM01", CPI_FILTERS, start="2025-06", end="2024")
    assert path.read_bytes() == b"the earlier file"
    assert len(responses.calls) == 0


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026", "2025"),
        ("2025-Q3", "2025-06"),
        ("2025-07-01", "2025-Q2"),
        ("2025-06-16", "2025-06-15"),
    ],
)
def test_bounds_refuse_a_start_after_the_period_of_end(start, end):
    """This function checks that a start is refused from the first day after the end's period on."""
    with pytest.raises(ValueError, match="is after end"):
        _bounds(start, end)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2025", "2025"),
        ("2025-03", "2025"),
        ("2025-12-31", "2025"),
        ("2025-06-30", "2025-Q2"),
        ("2025-06-15", "2025-06-15"),
    ],
)
def test_bounds_accept_a_start_within_the_period_of_end(start, end):
    """This function checks that a start may lie anywhere in the period that ``end`` names."""
    low, _ = _bounds(start, end)
    assert low == pd.Timestamp(start)


@responses.activate
def test_start_and_end_in_the_same_period(client):
    """This function checks that the same month as start and end returns that month."""
    add_cpi()
    frame = client.data("CPM01", CPI_FILTERS, start="2025-09", end="2025-09")
    assert set(frame["period"]) == {"202509"}


@responses.activate
def test_inclusive_day_bound(client):
    """This function checks that a full-date ``end`` is inclusive."""
    add_cpi()
    frame = client.data("CPM01", CPI_FILTERS, end="2025-09-01")
    assert frame["period"].max() == "202509"


@responses.activate
def test_time_filter_and_bounds_intersect(client):
    """This function checks that a time filter and bounds both apply."""
    add_cpi()
    client.data("CPM01", {"time": ["202401", "202512"]}, start="2025")
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["TLIST(M1)"]["category"]["index"] == ["202512"]


@responses.activate
@pytest.mark.parametrize(
    ("time_id", "codes", "start", "end", "kept", "date"),
    [
        (
            "TLIST(Q1)",
            ["20244", "20251", "20252", "20253"],
            "2025",
            "2025-Q2",
            ["20251", "20252"],
            "2025-04-01",
        ),
        (
            "TLIST(D1)",
            ["2021M12D31", "2022M03D17", "2022M03D24"],
            "2022",
            "2022-03-20",
            ["2022M03D17"],
            "2022-03-17",
        ),
        (
            "TLIST(M1)",
            ["2022M1", "2022M2", "2022M3"],
            "2022-02",
            None,
            ["2022M2", "2022M3"],
            "2022-03-01",
        ),
    ],
)
def test_bounds_on_other_code_shapes(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one parameter per column of the table above
    client, time_id, codes, start, end, kept, date
):
    """This function checks that bounds select five-digit quarters, spelled-out days and short months."""
    add_periods(time_id, codes, [1.0] * len(codes))

    frame = client.data("TST01", start=start, end=end)

    assert frame["period"].tolist() == kept
    assert frame["date"].max() == pd.Timestamp(date)
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"][time_id]["category"]["index"] == kept


@responses.activate
def test_bounds_without_any_dated_period(client):
    """This function checks that bounds are refused when no period has a date to compare."""
    add_periods("TLIST(X1)", ["Census 1", "Census 2"], [1.0, 2.0])

    with pytest.raises(ValueError, match=r"table TST01.*Census 1, Census 2"):
        client.data("TST01", start="2020")

    assert len(responses.calls) == 1
    assert client.data("TST01", last=1)["date"].isna().all()


@responses.activate
def test_bounds_name_the_periods_without_a_date(client):
    """This function checks that a period without a date is left out of bounds with a warning."""
    codes = ["2022W51", "2022W52", "2022W53", "2023W01"]
    add_periods("TLIST(W1)", codes, [1.0, 2.0, 3.0, 4.0])

    with pytest.warns(UserWarning, match=r"1 of the 4 periods.*TST01.*2022W53"):
        frame = client.data("TST01", start="2022-12-26")

    assert frame["period"].tolist() == ["2022W52", "2023W01"]


@responses.activate
def test_nothing_selected_sends_no_data_request(client):
    """This function checks that when no period is left, the frame is empty and no data is asked for."""
    add_cpi()
    frame = client.data("CPM01", CPI_FILTERS, start="2030")
    assert frame.empty
    assert len(responses.calls) == 1
    assert "commodity_group_label" in frame.columns


def _days(count):
    """This function returns the time codes of ``count`` days from 1 January 2018, as daily tables spell them."""
    first = dt.date(2018, 1, 1)
    days = (first + dt.timedelta(days=n) for n in range(count))
    return [f"{day:%YM%mD%d}" for day in days]


@responses.activate
def test_a_long_selection_is_posted(tmp_path, caplog):
    """This function checks that a selection as long as one the CSO has refused is posted, cached and logged alike."""
    codes = _days(3000)
    add_periods("TLIST(D1)", codes, [1.0] * len(codes))
    client = CSOClient(cache_dir=tmp_path)

    with caplog.at_level(logging.DEBUG, logger="cso"):
        frame = client.data("TST01", start="2019")
        again = client.data("TST01", start="2019")

    assert frame["period"].tolist() == [c for c in codes if c >= "2019"]
    assert again.equals(frame)
    assert [c.request.method for c in responses.calls] == ["GET", "POST"]
    sent = responses.calls[1].request
    assert sent.url == BASE
    assert sent.headers["Content-Type"] == "application/json"
    index = body_of(sent)["params"]["dimension"]["TLIST(D1)"]["category"]["index"]
    assert index == frame["period"].tolist()
    assert "POST PxStat.Data.Cube_API.ReadDataset {" in caplog.text


@responses.activate
def test_only_a_refused_address_is_posted(client):
    """This function checks that a GET the service answers stays one, and that a refused length is not tried twice."""
    # A service that takes addresses of up to 8,000 characters.
    responses.get(
        BASE,
        status=414,
        body="<html><head><title>414 Request-URI Too Large</title></head></html>",
        content_type="text/html",
        match=[lambda request: (len(request.url) > 8000, "short enough")],
    )
    codes = _days(700)
    add_periods("TLIST(D1)", codes, [1.0] * len(codes))

    def verbs(last):
        responses.calls.reset()
        client.data("TST01", last=last)
        sent = [c.request for c in responses.calls]
        sent = [r for r in sent if body_of(r)["method"] == DATASET]
        for request in sent:
            asked = body_of(request)["params"]["dimension"]["TLIST(D1)"]
            assert asked["category"]["index"] == codes[-last:]
        return [r.method for r in sent]

    assert verbs(300) == ["GET"]
    assert verbs(600) == ["GET", "POST"]
    assert verbs(700) == ["POST"]
    assert verbs(300) == ["GET"]


@responses.activate
def test_repeated_dimension_narrows(client):
    """This function checks that the same dimension named twice keeps only the codes both name."""
    add_cpi()
    client.data(
        "CPM01", {"statistic": ["CPM01C07", "CPM01C08"], "STATISTIC": "CPM01C07"}
    )
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["STATISTIC"]["category"]["index"] == ["CPM01C07"]


@responses.activate
def test_unknown_category(client):
    """This function checks that an unknown code is refused, listing the dimension's codes."""
    add_rpc(METADATA, "metadata_cpm01")
    with pytest.raises(
        ValueError,
        match=r"Unknown Commodity Group \(C01779V03424\) in table CPM01: 99, ZZ",
    ):
        client.data("CPM01", {"commodity_group": "99,ZZ,01"})
    with pytest.raises(ValueError, match="Unknown Statistic"):
        client.data("CPM01", {"statistic": "nope"})


@responses.activate
def test_unknown_dimension_in_filter(client):
    """This function checks that an unknown dimension is a ValueError."""
    add_rpc(METADATA, "metadata_cpm01")
    with pytest.raises(ValueError, match="has no dimension 'Sex'"):
        client.data("CPM01", {"Sex": "1"})


@pytest.mark.parametrize("bad", [0, -1, True, 2.5])
@responses.activate
def test_last_must_be_positive(client, bad):
    """This function checks that ``last`` is a positive whole number."""
    add_rpc(METADATA, "metadata_cpm01")
    with pytest.raises(ValueError, match="last must be a positive"):
        client.data("CPM01", CPI_FILTERS, last=bad)


def test_filter_values():
    """This function checks that values may be text, numbers or iterables."""
    assert _values("01") == ["01"]
    assert _values(1) == ["1"]
    assert _values(["a", " ", "b"]) == ["a", "b"]
    assert _values(("x",)) == ["x"]


@responses.activate
def test_wide_with_labels(client):
    """This function checks that the wide frame names series by their labels."""
    add_cpi()
    wide = client.data("CPM01", CPI_FILTERS, wide=True)

    assert wide.columns.tolist()[:2] == ["date", "period"]
    assert (
        "Percentage Change over 12 months for Consumer Price Index | All items"
        in wide.columns
    )
    assert len(wide) == 6
    assert wide["period"].tolist()[0] == "202507"
    last = wide.iloc[-1]["Consumer Price Index (Base Dec 2023=100) | All items"]
    assert last == pytest.approx(104.2)


@responses.activate
def test_wide_with_codes(client):
    """This function checks that ``labels=False`` names series by codes; constant dimensions drop out."""
    add_cpi()
    wide = client.data("CPM01", CPI_FILTERS, wide=True, labels=False)
    assert wide.columns.tolist() == [
        "date",
        "period",
        "CPM01C07.-",
        "CPM01C07.01",
        "CPM01C08.-",
        "CPM01C08.01",
    ]


@responses.activate
def test_wide_single_series(client):
    """This function checks that a single series is named by its statistic."""
    add_rpc(DATASET, "dataset_msa03", matrix="MSA03")
    frame = client.data("MSA03")
    one = frame[
        (frame["statistic"] == "MSA03C01") & (frame["nace_rev_2_sector"] == "-")
    ]
    from cso.client import to_wide  # For the wide pivot under test
    from cso.models import TableInfo  # For the table's metadata

    info = TableInfo.from_dict(load("dataset_msa03")["result"])
    wide = to_wide(one, info)
    assert wide.columns.tolist() == ["date", "period", "Services Index Value"]
    assert to_wide(one.iloc[0:0], info).columns.tolist() == ["date", "period"]


@responses.activate
def test_wide_falls_back_to_codes_when_labels_repeat(client):
    """This function checks that labels that repeat would merge series: codes are used instead."""
    data = load("metadata_cpm01")
    labels = data["result"]["dimension"]["C01779V03424"]["category"]["label"]
    labels["01"] = labels["-"]
    add_rpc(METADATA, data)
    add_rpc(DATASET, "dataset_cpm01_slice")
    wide = client.data("CPM01", {"statistic": "CPM01C07"}, wide=True)
    assert wide.columns.tolist()[2:] == [
        "CPM01C07.-",
        "CPM01C07.01",
        "CPM01C08.-",
        "CPM01C08.01",
    ]


@responses.activate
def test_as_polars(client):
    """This function checks that ``as_polars=True`` returns a polars DataFrame."""
    import polars as pl  # For checking the polars frame type

    add_rpc(DATASET, "dataset_msa03")
    frame = client.data("MSA03", as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.height == 240


@responses.activate
def test_writers(client, tmp_path):
    """This function checks that CSV, Excel and Parquet writers report what they wrote."""
    add_rpc(DATASET, "dataset_msa03")
    assert client.to_csv(tmp_path / "a.csv", "MSA03") == 240
    assert client.to_excel(tmp_path / "a.xlsx", "MSA03", wide=True) == 5
    assert client.to_parquet(tmp_path / "a.parquet", "MSA03") == tmp_path / "a.parquet"
    stored = pd.read_csv(tmp_path / "a.csv", dtype={"nace_rev_2_sector": str})
    assert stored["nace_rev_2_sector"].iloc[0] == "-"


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #


@responses.activate
def test_rpc_error(client):
    """This function checks that a JSON-RPC error member raises CSORPCError."""
    add_rpc(SEARCH, "error_method")
    with pytest.raises(
        CSORPCError, match=r"failed \(-32601\): Method not found"
    ) as info:
        client.search("cpi")
    assert info.value.code == -32601


@responses.activate
def test_rpc_error_as_text(client):
    """This function checks that a bare error member is reported too."""
    add_rpc(SEARCH, {"jsonrpc": "2.0", "error": "boom", "id": "1"})
    with pytest.raises(CSORPCError, match="boom") as info:
        client.search("cpi")
    assert info.value.code is None


@responses.activate
def test_throttled(client, sleeps):
    """This function checks that HTTP 429 is retried, then reported as throttling."""
    for _ in range(4):
        responses.get(BASE, status=429, body="Too many requests")
    with pytest.raises(CSOThrottledError, match="429") as info:
        client.search("cpi")
    assert info.value.status_code == 429
    assert len(responses.calls) == 4
    assert any(s >= 16 for s in sleeps)


@responses.activate
def test_connection_error_keeps_its_type(client, sleeps):
    """This function checks that a dropped connection is retried, then raised as the requests error."""
    import requests  # For the connection error the fake raises

    for _ in range(4):
        responses.get(BASE, body=requests.ConnectionError("connection refused"))
    with pytest.raises(requests.ConnectionError, match="connection refused"):
        client.search("cpi")
    assert sleeps == [20.0, 40.0, 80.0]


@responses.activate
def test_server_error(client):
    """This function checks that a 404 answer is a CSOHTTPError with the body's text."""
    responses.get(BASE, status=404, body="NotFound")
    with pytest.raises(CSOHTTPError, match=r"\[404\]: NotFound"):
        client.search("cpi")


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("<html><body>Checking your browser</body></html>", "text/html"),
        ("  <!DOCTYPE html>", "text/plain"),
    ],
)
@responses.activate
def test_web_page_is_blocked(client, body, content_type):
    """This function checks that a web page instead of JSON (a bot challenge) raises BlockedError."""
    responses.get(BASE, status=403, body=body, content_type=content_type)
    with pytest.raises(BlockedError, match="does not get past it"):
        client.search("cpi")


@pytest.mark.parametrize("status", [413, 414])
@responses.activate
def test_a_request_too_long_for_the_service(client, status):
    """This function checks that a refused length is named, not taken for a bot challenge."""
    page = "<html><head><title>414 Request-URI Too Large</title></head></html>"
    for verb in (responses.GET, responses.POST):
        responses.add(verb, BASE, status=status, body=page, content_type="text/html")
    with pytest.raises(CSOHTTPError, match="too long") as info:
        client.search("cpi")
    assert info.value.status_code == status
    assert [c.request.method for c in responses.calls] == ["GET", "POST"]


@responses.activate
def test_another_refusal_is_not_sent_again_as_a_post(client):
    """This function checks that only a refused length leads to a POST, not a block."""
    page = "<html><head><title>403 Forbidden</title></head></html>"
    responses.get(BASE, status=403, body=page, content_type="text/html")
    responses.get(BASE, status=400, body="Bad Request")
    with pytest.raises(BlockedError):
        client.search("cpi")
    with pytest.raises(CSOHTTPError):
        client.search("cpi")
    assert [c.request.method for c in responses.calls] == ["GET", "GET"]


@responses.activate
def test_not_json(client):
    """This function checks that a success body that is not JSON is a ValueError."""
    responses.get(
        BASE, status=200, body="InternalServerError", content_type="application/json"
    )
    with pytest.raises(ValueError, match="not JSON"):
        client.search("cpi")


@responses.activate
def test_not_an_object(client):
    """This function checks that a JSON body that is not a JSON-RPC object is a ValueError."""
    responses.get(BASE, status=200, json=[1, 2])
    with pytest.raises(ValueError, match="not a JSON-RPC object"):
        client.search("cpi")
