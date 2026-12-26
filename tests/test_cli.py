"""This module tests the ``cso`` command line (python-fire), driven through ``main``."""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For reading CSV output from text
import logging  # For the CLI's log handlers
import sys  # For the standard streams

import pandas as pd  # For parsing CSV output
import pytest  # For raises checks and parametrized cases
import responses  # For mocking the service's answers

from cso.cli import (
    _filters,  # For the ``--filters`` reader under test
    _utf8_pipes,  # For the UTF-8 stream switch under test
    _whole,  # For the whole-number check under test
    cli,  # For the console script under test
    main,  # For driving the CLI
)
from tests.conftest import (
    COLLECTION,  # For the collection method name
    DATASET,  # For the data method name
    METADATA,  # For the metadata method name
    SEARCH,  # For the search method name
    add_cpi,  # For registering the CPI answers
    add_rpc,  # For registering recorded answers
    body_of,  # For reading the JSON-RPC body sent
)


def test_filters_text_and_dict():
    """This function checks that both spellings of ``--filters`` are read."""
    assert _filters("statistic=CPM01C07;commodity_group=-,01;") == {
        "statistic": "CPM01C07",
        "commodity_group": "-,01",
    }
    assert _filters({"statistic": ["CPM01C07"]}) == {"statistic": ["CPM01C07"]}
    assert _filters(None) is None
    assert _filters("") is None
    with pytest.raises(ValueError, match="--filters must look like"):
        _filters("statistic")


@pytest.mark.parametrize("name", ["Sex", " sex ", "SEX"])
def test_filters_refuse_a_name_given_twice(name):
    """This function checks that a repeated name is an error that shows the form for several codes."""
    text = name.strip()
    with pytest.raises(
        ValueError, match=f"--filters names '{text}' twice.*'{text}=code1,code2'"
    ):
        _filters(f"sex=1;age=5;{name}=2")
    assert _filters("sex=1,2;age=5") == {"sex": "1,2", "age": "5"}


@pytest.mark.parametrize("name", [" sex ", "SEX"])
def test_filters_refuse_a_name_given_twice_in_a_dict(name):
    """This function checks that a dict whose names differ only in case or blanks is refused too."""
    with pytest.raises(ValueError, match=f"--filters names '{name.strip()}' twice"):
        _filters({"sex": 1, "age": 5, name: 2})
    assert _filters({"sex": [1, 2], "age": 5}) == {"sex": [1, 2], "age": 5}


@responses.activate
def test_start_after_end_keeps_the_file(tmp_path, capsys):
    """This function checks that ``to-csv`` with exchanged dates fails and leaves the file as it was."""
    add_cpi()
    path = tmp_path / "cpi.csv"
    path.write_bytes(b"the earlier file")
    with pytest.raises(SystemExit) as excinfo:
        main(["to-csv", str(path), "CPM01", "--start", "2025", "--end", "2024"])
    assert excinfo.value.code == 1
    assert "start (2025) is after end (2024)" in capsys.readouterr().err
    assert path.read_bytes() == b"the earlier file"
    assert len(responses.calls) == 0


@pytest.mark.parametrize("bad", ["7", 7.5, True])
def test_whole_numbers(bad):
    """This function checks that only a whole number is accepted."""
    with pytest.raises(ValueError, match="--last must be a whole number"):
        _whole(bad, "last")


@responses.activate
def test_search(capsys):
    """This function checks that ``cso search`` joins the words and prints CSV."""
    add_rpc(SEARCH, "search_cpi")
    out = main(["search", "consumer", "price", "index"])
    frame = pd.read_csv(io.StringIO(out))
    assert frame["table"].tolist() == ["CPM23", "CPA01", "CPM01"]
    assert (
        body_of(responses.calls[0].request)["params"]["Search"]
        == "consumer price index"
    )
    assert "CPM23" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("words", "sent"),
    [
        (["births, deaths"], "births, deaths"),
        (["births,", "deaths"], "births, deaths"),
        (["2022", "census"], "2022 census"),
        (["1.10"], "1.10"),
        (["[housing]"], "[housing]"),
    ],
)
@responses.activate
def test_search_words_are_sent_as_typed(words, sent):
    """This function checks that words Fire would read as Python values reach the service unchanged."""
    add_rpc(SEARCH, "search_cpi")
    main(["search", *words])
    assert body_of(responses.calls[0].request)["params"]["Search"] == sent


@responses.activate
def test_dates_are_read_as_the_library_reads_them(client):
    """This function checks that ``--start 2024.10`` is October, not the number 2024.1."""
    add_cpi()
    bounds = {"start": "2024.10", "end": "2025.10"}
    client.data("CPM01", **bounds)
    main(["data", "CPM01", "--start", bounds["start"], "--end", bounds["end"]])

    asked = [
        body_of(c.request)["params"]["dimension"]["TLIST(M1)"]["category"]["index"]
        for c in responses.calls
        if body_of(c.request)["method"] == DATASET
    ]
    assert asked[1] == asked[0]
    assert asked[1][0] == "202410"
    assert asked[1][-1] == "202510"


@responses.activate
def test_file_names_are_kept_as_typed(tmp_path, monkeypatch):
    """This function checks that a file name that looks like a number stays a name."""
    add_cpi()
    monkeypatch.chdir(tmp_path)
    main(["update-csv", "2024", "CPM01", "--filters", "statistic=CPM01C07"])
    main(["update-csv", "2024", "--force"])
    assert main(["to-csv", "2025.10", "CPM01"]) == "Wrote 24 rows to 2025.10"
    assert (tmp_path / "2024").is_file()


@responses.activate
def test_recent():
    """This function checks that ``cso recent --since`` sends the date."""
    add_rpc(COLLECTION, "collection_recent")
    out = main(["recent", "--since", "2026-12-11"])
    assert len(pd.read_csv(io.StringIO(out))) == 3
    assert body_of(responses.calls[0].request)["params"]["datefrom"] == "2026-12-11"


@responses.activate
def test_metadata():
    """This function checks that ``cso metadata`` summarises the table."""
    add_rpc(METADATA, "metadata_cpm01")
    out = main(["metadata", "CPM01"])
    assert out["frequency"] == "monthly"
    assert out["periods"] == "202401 to 202512 (24)"
    assert (
        out["dimensions"]["C01779V03424"]
        == "Commodity Group [commodity_group] (13 categories)"
    )
    assert out["updated"].startswith("2026-01-15T11:00")


@responses.activate
def test_metadata_without_time():
    """This function checks that a table without time or release time still summarises."""
    add_rpc(
        METADATA,
        {
            "jsonrpc": "2.0",
            "result": {
                "id": ["X"],
                "dimension": {"X": {"category": {"index": ["1"]}}},
                "extension": {"matrix": "X1"},
            },
            "id": "1",
        },
    )
    out = main(["metadata", "X1"])
    assert not out["periods"]
    assert out["updated"] is None


@responses.activate
def test_dimensions():
    """This function checks that ``cso dimensions`` lists the categories."""
    add_rpc(METADATA, "metadata_cpm01")
    frame = pd.read_csv(io.StringIO(main(["dimensions", "CPM01"])), dtype=str)
    assert len(frame) == 45


@responses.activate
def test_data_with_text_filters():
    """This function checks that ``--filters`` text, ``--last`` and a bare ``--wide`` before the table all work."""
    add_cpi()
    out = main(
        [
            "data",
            "--wide",
            "CPM01",
            "--filters",
            "statistic=CPM01C07;commodity_group=-,01",
            "--last",
            "2",
        ]
    )
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["TLIST(M1)"]["category"]["index"] == ["202511", "202512"]
    frame = pd.read_csv(io.StringIO(out))
    assert frame.columns.tolist()[:2] == ["date", "period"]


@responses.activate
def test_data_with_dict_filters_keeps_codes():
    """This function checks that a dict filter keeps a leading-zero code such as 01 as text."""
    add_cpi()
    out = main(
        [
            "data",
            "CPM01",
            "--filters",
            "{commodity_group: [01], statistic: CPM01C07}",
            "--start",
            "2025",
            "--wide",
            "--codes",
        ]
    )
    params = body_of(responses.calls[1].request)["params"]
    assert params["dimension"]["C01779V03424"]["category"]["index"] == ["01"]
    assert "CPM01C07.01" in out.splitlines()[0]


@responses.activate
def test_writers(tmp_path):
    """This function checks that ``to-csv``, ``to-excel`` and ``to-parquet`` write files and report."""
    add_rpc(DATASET, "dataset_msa03")
    csv, xlsx, parquet = (tmp_path / f"msa.{ext}" for ext in ("csv", "xlsx", "parquet"))
    assert main(["to-csv", str(csv), "MSA03"]) == f"Wrote 240 rows to {csv}"
    assert main(["to-excel", str(xlsx), "MSA03", "--wide"]) == f"Wrote 5 rows to {xlsx}"
    assert main(["to-parquet", str(parquet), "MSA03"]) == f"Wrote {parquet}"
    assert csv.is_file()
    assert xlsx.is_file()
    assert parquet.is_file()


@responses.activate
def test_update_csv_and_new_observations(tmp_path):
    """This function checks that ``update-csv`` then ``new-observations`` work on the same file."""
    add_cpi()
    path = tmp_path / "cpi.csv"
    assert (
        main(["update-csv", str(path), "CPM01", "--filters", "statistic=CPM01C07"])
        == f"Added or revised 24 observations in {path}"
    )
    assert (
        main(["update-csv", str(path), "--force", "--lookback-days", "0"])
        == f"Added or revised 0 observations in {path}"
    )
    out = main(["new-observations", str(path)])
    assert out.strip().startswith("date,table,statistic")
    assert len(out.strip().splitlines()) == 1


@pytest.mark.parametrize(
    "command",
    [
        ["search", "cpi"],
        ["recent"],
        ["dimensions", "CPM01"],
        ["data", "CPM01", "--last", "2"],
        ["new-observations", "old.csv"],
    ],
)
@responses.activate
def test_redirected_output_has_no_blank_lines(command, client, tmp_path, monkeypatch):
    """This function checks that CSV text written to a file has one line per row, on Windows too."""
    add_cpi()
    add_rpc(SEARCH, "search_cpi")
    add_rpc(COLLECTION, "collection_recent")
    monkeypatch.chdir(tmp_path)
    client.to_csv("old.csv", "CPM01", {"time": "202507"}, end="2025-07")
    out = tmp_path / "out.csv"
    with out.open("w", encoding="utf-8") as stream:
        monkeypatch.setattr(sys, "stdout", stream)
        main(command)

    # Bytes: reading as text would hide the "\r\r\n" line ends.
    lines = out.read_bytes().decode("utf-8").splitlines()
    assert len(lines) > 1
    assert all(lines)


@responses.activate
def test_cache_dir_flag(tmp_path):
    """This function checks that ``--cache-dir`` stores answers; ``--no-cache`` turns it off."""
    add_rpc(SEARCH, "search_cpi")
    cache = tmp_path / "cache"
    main(["--cache-dir", str(cache), "search", "cpi"])
    main(["--cache-dir", str(cache), "search", "cpi"])
    assert len(responses.calls) == 1
    main(["--cache-dir", str(cache), "--no-cache", "search", "cpi"])
    assert len(responses.calls) == 2


@responses.activate
def test_unknown_table_is_a_clean_error(capsys):
    """This function checks that an unknown table prints one ``Error:`` line and exits 1."""
    add_rpc(METADATA, "result_null")
    with pytest.raises(SystemExit) as info:
        main(["metadata", "NOPE99"])
    assert info.value.code == 1
    assert capsys.readouterr().err.strip() == "Error: Unknown CSO table: NOPE99"


def test_bad_language_is_a_clean_error(capsys):
    """This function checks that an unknown language is reported, not a traceback."""
    with pytest.raises(SystemExit):
        main(["--lang", "fr", "search", "cpi"])
    assert "lang must be one of en, ga" in capsys.readouterr().err


@responses.activate
def test_log_file_gets_debug_lines(tmp_path):
    """This function checks that ``--log-file`` keeps a full DEBUG log, including the request."""
    add_rpc(SEARCH, "search_cpi")
    log_file = tmp_path / "cso.log"
    main(["--log-file", str(log_file), "search", "cpi"])
    for handler in logging.getLogger("cso").handlers:
        handler.flush()
    text = log_file.read_text("utf-8")
    assert "GET PxStat.System.Navigation.Navigation_API.Search" in text
    assert "HTTP 200 for Search" in text


@responses.activate
def test_console_entry_point_returns_none(monkeypatch, capsys):
    """This function checks that ``cli()`` prints once and returns ``None``, so the script exits 0."""
    add_rpc(SEARCH, "search_cpi")
    monkeypatch.setattr("sys.argv", ["cso", "search", "cpi"])
    assert cli() is None
    captured = capsys.readouterr()
    assert captured.out.count("CPM23") == 1
    assert not captured.err


def test_pipes_are_utf8(monkeypatch, tmp_path):
    """This function checks that redirected stdout and stderr are switched to UTF-8; a console is not."""
    files = [(tmp_path / name).open("w", encoding="cp1252") for name in ("out", "err")]
    monkeypatch.setattr(sys, "__stdout__", files[0])
    monkeypatch.setattr(sys, "__stderr__", files[1])
    _utf8_pipes()
    assert [f.encoding for f in files] == ["utf-8", "utf-8"]
    for f in files:
        f.close()

    class Console(io.TextIOWrapper):
        def isatty(self):  # ruff: ignore[unused-self] - overrides TextIOWrapper.isatty
            return True

    console = Console(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "__stdout__", console)
    monkeypatch.setattr(sys, "__stderr__", None)
    _utf8_pipes()
    assert console.encoding == "cp1252"


def test_module_entry_point_runs_cli():
    """This function checks that ``python -m cso`` runs the same ``cli`` as the console script."""
    import cso.__main__ as module_main  # For the ``python -m cso`` module

    assert module_main.cli is cli
