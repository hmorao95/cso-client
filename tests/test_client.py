"""Tests for :class:`cso.CSOClient` against recorded answers."""

from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest
import responses

from cso import (
    BlockedError,
    CSOClient,
    CSOHTTPError,
    CSORPCError,
    CSOThrottledError,
    TableNotFoundError,
)
from cso.client import _day, _values
from tests.conftest import (
    BASE,
    COLLECTION,
    CPI_FILTERS,
    DATASET,
    METADATA,
    SEARCH,
    add_cpi,
    add_rpc,
    body_of,
    load,
)

# --------------------------------------------------------------------------- #
# Construction
# --------------------------------------------------------------------------- #


def test_bad_language():
    """Only English and Irish are offered."""
    with pytest.raises(ValueError, match="lang must be one of en, ga"):
        CSOClient(lang="fr")


def test_irish_is_accepted():
    """``lang="GA"`` is normalised to ``ga``."""
    assert CSOClient(lang="GA").lang == "ga"


def test_session_is_reused_and_left_open():
    """A caller's session is used and not closed by the client."""
    import requests

    session = requests.Session()
    with CSOClient(session=session) as client:
        assert client._session is session
    assert session.adapters  # still usable


def test_repr_shows_the_timeout_and_language():
    """The client describes itself by its class, timeout and language."""
    assert repr(CSOClient(timeout=30, lang="ga")) == "CSOClient(timeout=30, lang='ga')"


@responses.activate
def test_own_user_agent_through_a_callers_session():
    """The client's User-Agent is sent even when the caller's session has one."""
    import requests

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
    """The search sends the words and language, and parses the hits."""
    add_rpc(SEARCH, "search_cpi")
    hits = client.search("  consumer price index ")

    assert [h.code for h in hits] == ["CPM23", "CPA01", "CPM01"]
    body = body_of(responses.calls[0].request)
    assert body["jsonrpc"] == "2.0"
    assert body["params"] == {"Search": "consumer price index", "LngIsoCode": "en"}
    assert "cso-client/" in responses.calls[0].request.headers["User-Agent"]


@responses.activate
def test_search_frame(client):
    """The hits as a DataFrame."""
    add_rpc(SEARCH, "search_cpi")
    frame = client.search_frame("consumer price index")
    assert frame.columns.tolist()[:3] == ["table", "title", "subject"]
    assert frame.loc[2, "table"] == "CPM01"
    assert frame.loc[2, "archived"]
    assert frame.loc[0, "released"] == pd.Timestamp("2026-12-10 11:00")


@responses.activate
def test_search_without_hits(client):
    """A null result is no hits; the frame keeps its columns."""
    add_rpc(SEARCH, {"jsonrpc": "2.0", "result": None, "id": "1"})
    frame = client.search_frame("zzzz")
    assert frame.empty
    assert "table" in frame.columns


def test_blank_search(client):
    """A blank query is refused before any request."""
    with pytest.raises(ValueError, match="words to search"):
        client.search("  ")


@responses.activate
def test_recent_tables(client):
    """The collection since a date, newest first."""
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
def test_recent_frame_default_week(client):
    """By default the last seven days are asked for."""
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
    """A null result lists nothing."""
    add_rpc(COLLECTION, {"jsonrpc": "2.0", "result": None, "id": "1"})
    assert client.recent_tables(dt.date(2026, 12, 11)) == []


def test_day_argument():
    """Dates, datetimes and ISO text are accepted; other text is not."""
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
    """ReadMetadata asks for JSON-stat 2.0 in the client's language."""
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
    """A null result means the table does not exist."""
    add_rpc(METADATA, "result_null")
    add_rpc(DATASET, "result_null")
    with pytest.raises(TableNotFoundError, match="NOPE99"):
        client.metadata("NOPE99")
    with pytest.raises(TableNotFoundError) as info:
        client.data("NOPE99")
    assert info.value.table == "NOPE99"


def test_blank_table(client):
    """A blank table code is refused."""
    with pytest.raises(ValueError, match="table code"):
        client.metadata(" ")


@responses.activate
def test_dimensions(client):
    """Every category of every dimension, with units for statistics."""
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
    """Without filters the whole table comes in one request."""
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
    """Filters are checked against the metadata, then sent as a query."""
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
    """A label containing commas is not split when it is a label itself."""
    add_cpi()
    client.data(
        "CPM01", {"commodity_group": "Housing, water, electricity, gas and other fuels"}
    )
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["C01779V03424"]["category"]["index"] == ["04"]


@responses.activate
def test_start_end_and_last_select_periods(client):
    """Bounds and ``last`` become a list of time codes."""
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
def test_inclusive_day_bound(client):
    """A full-date ``end`` is inclusive."""
    add_cpi()
    frame = client.data("CPM01", CPI_FILTERS, end="2025-09-01")
    assert frame["period"].max() == "202509"


@responses.activate
def test_time_filter_and_bounds_intersect(client):
    """A time filter and bounds both apply."""
    add_cpi()
    client.data("CPM01", {"time": ["202401", "202512"]}, start="2025")
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["TLIST(M1)"]["category"]["index"] == ["202512"]


@responses.activate
def test_nothing_selected_sends_no_data_request(client):
    """When no period is left, the frame is empty and no data is asked for."""
    add_cpi()
    frame = client.data("CPM01", CPI_FILTERS, start="2030")
    assert frame.empty
    assert len(responses.calls) == 1
    assert "commodity_group_label" in frame.columns


@responses.activate
def test_repeated_dimension_narrows(client):
    """The same dimension named twice keeps only the codes both name."""
    add_cpi()
    client.data(
        "CPM01", {"statistic": ["CPM01C07", "CPM01C08"], "STATISTIC": "CPM01C07"}
    )
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["STATISTIC"]["category"]["index"] == ["CPM01C07"]


@responses.activate
def test_unknown_category(client):
    """An unknown code is refused, listing the dimension's codes."""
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
    """An unknown dimension is a ValueError."""
    add_rpc(METADATA, "metadata_cpm01")
    with pytest.raises(ValueError, match="has no dimension 'Sex'"):
        client.data("CPM01", {"Sex": "1"})


@pytest.mark.parametrize("bad", [0, -1, True, 2.5])
@responses.activate
def test_last_must_be_positive(client, bad):
    """``last`` is a positive whole number."""
    add_rpc(METADATA, "metadata_cpm01")
    with pytest.raises(ValueError, match="last must be a positive"):
        client.data("CPM01", CPI_FILTERS, last=bad)


def test_filter_values():
    """Values may be text, numbers or iterables."""
    assert _values("01") == ["01"]
    assert _values(1) == ["1"]
    assert _values(["a", " ", "b"]) == ["a", "b"]
    assert _values(("x",)) == ["x"]


@responses.activate
def test_wide_with_labels(client):
    """The wide frame names series by their labels."""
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
    """``labels=False`` names series by codes; constant dimensions drop out."""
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
    """A single series is named by its statistic."""
    add_rpc(DATASET, "dataset_msa03", matrix="MSA03")
    frame = client.data("MSA03")
    one = frame[
        (frame["statistic"] == "MSA03C01") & (frame["nace_rev_2_sector"] == "-")
    ]
    from cso.client import to_wide
    from cso.models import TableInfo

    info = TableInfo.from_dict(load("dataset_msa03")["result"])
    wide = to_wide(one, info)
    assert wide.columns.tolist() == ["date", "period", "Services Index Value"]
    assert to_wide(one.iloc[0:0], info).columns.tolist() == ["date", "period"]


@responses.activate
def test_wide_falls_back_to_codes_when_labels_repeat(client):
    """Labels that repeat would merge series: codes are used instead."""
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
    """``as_polars=True`` returns a polars DataFrame."""
    import polars as pl

    add_rpc(DATASET, "dataset_msa03")
    frame = client.data("MSA03", as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.height == 240


@responses.activate
def test_writers(client, tmp_path):
    """CSV, Excel and Parquet writers report what they wrote."""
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
    """A JSON-RPC error member raises CSORPCError."""
    add_rpc(SEARCH, "error_method")
    with pytest.raises(
        CSORPCError, match=r"failed \(-32601\): Method not found"
    ) as info:
        client.search("cpi")
    assert info.value.code == -32601


@responses.activate
def test_rpc_error_as_text(client):
    """A bare error member is reported too."""
    add_rpc(SEARCH, {"jsonrpc": "2.0", "error": "boom", "id": "1"})
    with pytest.raises(CSORPCError, match="boom") as info:
        client.search("cpi")
    assert info.value.code is None


@responses.activate
def test_throttled(client, sleeps):
    """HTTP 429 is retried, then reported as throttling."""
    for _ in range(4):
        responses.get(BASE, status=429, body="Too many requests")
    with pytest.raises(CSOThrottledError, match="429") as info:
        client.search("cpi")
    assert info.value.status_code == 429
    assert len(responses.calls) == 4
    assert any(s >= 16 for s in sleeps)


@responses.activate
def test_connection_error_keeps_its_type(client, sleeps):
    """A dropped connection is retried, then raised as the requests error."""
    import requests

    for _ in range(4):
        responses.get(BASE, body=requests.ConnectionError("connection refused"))
    with pytest.raises(requests.ConnectionError, match="connection refused"):
        client.search("cpi")
    assert sleeps == [20.0, 40.0, 80.0]


@responses.activate
def test_server_error(client):
    """A 404 answer is a CSOHTTPError with the body's text."""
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
    """A web page instead of JSON (a bot challenge) raises BlockedError."""
    responses.get(BASE, status=403, body=body, content_type=content_type)
    with pytest.raises(BlockedError, match="does not get past it"):
        client.search("cpi")


@responses.activate
def test_not_json(client):
    """A success body that is not JSON is a ValueError."""
    responses.get(
        BASE, status=200, body="InternalServerError", content_type="application/json"
    )
    with pytest.raises(ValueError, match="not JSON"):
        client.search("cpi")


@responses.activate
def test_not_an_object(client):
    """A JSON body that is not a JSON-RPC object is a ValueError."""
    responses.get(BASE, status=200, json=[1, 2])
    with pytest.raises(ValueError, match="not a JSON-RPC object"):
        client.search("cpi")
