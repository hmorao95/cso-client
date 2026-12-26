"""
This module provides the command-line interface for the :mod:`cso` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`CSOCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. ``--lang``, ``--log-level``, ``--log-file``,
``--requests-per-second``, ``--cache-dir`` and ``--no-cache`` are constructor
flags shared by every subcommand.

Examples:
    Find tables, or list the ones released this week::

        cso search consumer price index
        cso recent --since 2026-12-01

    A table's metadata and its dimensions' codes::

        cso metadata CPM01
        cso dimensions CPM01

    A slice of a table to stdout, or to a CSV / Excel / Parquet file::

        cso data CPM01 --filters "statistic=CPM01C07;commodity_group=-" --start 2024
        cso data CPM01 --filters "statistic=CPM01C07" --last 12 --wide
        cso to-csv cpi.csv CPM01 --filters "statistic=CPM01C07"

    Keep a CSV up to date incrementally::

        cso update-csv cpi.csv CPM01 --filters "statistic=CPM01C07"
        cso update-csv cpi.csv

    Irish labels, progress on stderr and a full debug log::

        cso --lang ga metadata CPM01 --log-level info --log-file cso.log
"""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For spotting redirected text streams
import sys  # For the standard output and error streams
from typing import TYPE_CHECKING, Any  # For type-only imports and Fire's untyped values

import requests  # For the request errors the CLI reports
from fire.decorators import SetParseFn  # For keeping the search words as typed
from wrapkit.cli import (
    as_text,  # For reading Fire's values as text
    literal_keeping_codes,  # For parsing ``--filters`` with leading zeros kept
    run,  # For running the Fire CLI
    set_parse_fns,  # For hooking the arguments' parsers into Fire
)
from wrapkit.log import configure_logging, package_logger  # For the CLI's logging

from cso.client import (
    DEFAULT_LOOKBACK_DAYS,  # For update-csv's default look-back
    CSOClient,  # For the client each command drives
)
from cso.exceptions import CSOError  # For the errors reported as one line

if TYPE_CHECKING:
    from collections.abc import Iterable  # For the names of a filter

    import pandas as pd  # For the type of the frames the commands print
    from wrapkit.cache import CacheDir  # For the cache directory type hint

# The package logger (the client logs to it); the CLI attaches its handlers here.
_log = package_logger("cso")

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_cso_cli_handler"

# Boolean flags, pinned to ``True`` so a bare flag works in any position
# (``cso data --wide CPM01``, ``cso --no-cache metadata CPM01``).
_BOOL_FLAGS = ("wide", "codes", "force", "no_cache")

_DATE_FORMAT = "%Y-%m-%d"


def _refuse_repeated(names: Iterable[str]) -> None:
    """
    This function refuses a ``--filters`` that gives the same name twice.

    Args:
        names: The names as given; blanks around them and case do not count.

    Raises:
        ValueError: If a name comes twice.
    """
    seen: set[str] = set()
    for name in names:
        known = name.strip().casefold()
        if known in seen:
            msg = (
                f"--filters names '{name.strip()}' twice. Give several codes of "
                f"one dimension together, as in '{name.strip()}=code1,code2'."
            )
            raise ValueError(msg)
        seen.add(known)


def _filters(value: Any) -> dict[str, Any] | None:
    """
    This function reads the ``--filters`` flag.

    Two spellings work: a dict, as Fire reads ``{statistic: CPM01C07}``, and
    a text ``"statistic=CPM01C07;commodity_group=-,01"`` (dimensions joined by
    ``;``, categories by ``,``).

    Args:
        value: What Fire parsed, or ``None``.

    Returns:
        Dimension to categories, or ``None`` for no filter.

    Raises:
        ValueError: If a text part has no ``=``, or a name comes twice. In a
            dict only names that differ in case or blanks can be seen twice:
            Python keeps the last of two equal ones.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, dict):
        _refuse_repeated(str(k) for k in value)
        return {str(k): v for k, v in value.items()}
    pairs: list[tuple[str, str]] = []
    for part in str(value).split(";"):
        if not part.strip():
            continue
        key, sep, codes = part.partition("=")
        if not sep or not key.strip():
            msg = (
                "--filters must look like 'dimension=code1,code2;other=code', "
                f"got {value!r}."
            )
            raise ValueError(msg)
        pairs.append((key.strip(), codes))
    _refuse_repeated(name for name, _ in pairs)
    return dict(pairs) or None


def _whole(value: Any, flag: str) -> int:
    """
    This function validates a flag that takes a whole number.

    Args:
        value: What Fire parsed (an int, or text it could not read as one).
        flag: The flag's name, for the message.

    Returns:
        The number.

    Raises:
        ValueError: If ``value`` is not a whole number.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    msg = f"--{flag} must be a whole number, got {value!r}."
    raise ValueError(msg)


def _csv_text(frame: pd.DataFrame, date_format: str | None = None) -> str:
    r"""
    This function renders a frame as the CSV text a command prints.

    pandas ends lines with ``"\r\n"`` on Windows, which redirected output turns
    into ``"\r\r\n"``: a blank line after every row. The last line end is left
    out, as Fire's ``print`` adds one.

    Args:
        frame: The rows.
        date_format: How dates are written; pandas' own form when ``None``.

    Returns:
        The text.
    """
    text = frame.to_csv(index=False, date_format=date_format, lineterminator="\n")
    return text.removesuffix("\n")


class CSOCLI:
    """This class queries the Central Statistics Office (CSO) Ireland PxStat API."""

    def __init__(
        self,
        lang: str = "en",
        log_level: str = "WARNING",
        log_file: str | None = None,
        requests_per_second: float | None = None,
        cache_dir: str | None = None,
        no_cache: bool = False,
    ) -> None:
        """
        This method captures options shared by every subcommand and sets up logging.

        Args:
            lang: Language of labels and metadata (``en`` or ``ga``).
            log_level: Console log threshold: ``DEBUG``, ``INFO``, ``WARNING``
                (default, quiet) or ``ERROR``. Log lines go to stderr, so command
                output on stdout stays clean.
            log_file: Append a full DEBUG log with timestamps to this file.
            requests_per_second: Request rate; by default the most allowed
                (one data request every 20 s, other calls one per second). A
                slower rate is fine; a faster one is an error.
            cache_dir: Cache answers in this directory (off by default).
            no_cache: Do not use a cache, even with ``--cache-dir``.
        """
        configure_logging(
            _log, log_level, str(log_file) if log_file else None, flag=_CLI_HANDLER_FLAG
        )
        # Stored privately so Fire does not expose them as their own subcommands.
        self._lang = str(lang)
        self._requests_per_second = requests_per_second
        self._cache_dir = cache_dir
        self._no_cache = no_cache

    def _client(self) -> CSOClient:
        """
        This method builds a client configured with the shared options.

        Returns:
            A new :class:`CSOClient`.
        """
        cache_dir: CacheDir = None
        if self._cache_dir and not self._no_cache:
            cache_dir = str(self._cache_dir)
        return CSOClient(
            lang=self._lang,
            requests_per_second=self._requests_per_second,
            cache_dir=cache_dir,
        )

    def search(self, *words: str) -> str:
        """
        This method searches the tables by keyword and lists them as CSV text.

        Args:
            *words: Words to look for.

        Returns:
            One CSV row per table: code, title, subject, product, frequency,
            first and last period, release time, copyright, archived.
        """
        with self._client() as client:
            frame = client.search_frame(" ".join(str(w) for w in words))
        return _csv_text(frame)

    def recent(self, since: str | None = None) -> str:
        """
        This method lists the tables released or revised since a date, as CSV text.

        Args:
            since: The first day (``2026-12-01``); default the last seven days.

        Returns:
            One CSV row per table: code, label, update time, time dimension,
            first and last period, copyright.
        """
        with self._client() as client:
            frame = client.recent_frame(as_text(since))
        return _csv_text(frame)

    def metadata(self, table: str) -> dict[str, Any]:
        """
        This method shows a table's metadata.

        Args:
            table: The table code.

        Returns:
            The title, release time, frequency, periods covered, dimensions
            (id: label, number of categories) and copyright.
        """
        with self._client() as client:
            info = client.metadata(str(table))
        periods = info.periods
        return {
            "table": info.code,
            "label": info.label,
            "updated": info.updated.isoformat() if info.updated else None,
            "frequency": info.frequency,
            "periods": f"{periods[0]} to {periods[-1]} ({len(periods)})"
            if periods
            else "",
            "dimensions": {
                d.id: f"{d.label} [{d.column}] ({len(d.codes)} categories)"
                for d in info.dimensions
            },
            "copyright": info.copyright,
        }

    def dimensions(self, table: str) -> str:
        """
        This method lists every category of every dimension of a table, as CSV text.

        Args:
            table: The table code.

        Returns:
            One CSV row per category: dimension, its label, role, tidy column,
            code, label and unit.
        """
        with self._client() as client:
            frame = client.dimensions(str(table))
        return _csv_text(frame)

    def data(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one flag per data() option
        self,
        table: str,
        filters: Any = None,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
        codes: bool = False,
    ) -> str:
        """
        This method fetches a table (or a slice) and returns it as CSV text (stdout).

        Args:
            table: The table code.
            filters: ``"dimension=code1,code2;other=code"`` or a dict; a
                dimension by id, label or column, a category by code or label.
            start: Keep periods from this date or period on.
            end: Keep periods up to this date or period (a period covers all of it).
            last: Keep only the latest N periods.
            wide: Pivot to one column per series.
            codes: Name the wide columns by codes, not labels.

        Returns:
            The observations rendered as CSV text.
        """
        with self._client() as client:
            frame = client.data(
                str(table),
                _filters(filters),
                start=as_text(start),
                end=as_text(end),
                last=None if last is None else _whole(last, "last"),
                wide=wide,
                labels=not codes,
            )
        return _csv_text(frame, _DATE_FORMAT)

    def to_csv(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one flag per data() option
        self,
        output: str,
        table: str,
        filters: Any = None,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
    ) -> str:
        """
        This method writes a table (or a slice) to a CSV file (``cso to-csv PATH TABLE``).

        Args:
            output: Destination CSV path.
            table: The table code.
            filters: See ``data``.
            start: See ``data``.
            end: See ``data``.
            last: See ``data``.
            wide: Pivot to one column per series.

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_csv(
                output,
                str(table),
                _filters(filters),
                start=as_text(start),
                end=as_text(end),
                last=None if last is None else _whole(last, "last"),
                wide=wide,
            )
        return f"Wrote {rows} rows to {output}"

    def to_excel(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one flag per data() option
        self,
        output: str,
        table: str,
        filters: Any = None,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
    ) -> str:
        """
        This method writes a table (or a slice) to an Excel workbook.

        Args:
            output: Destination ``.xlsx`` path.
            table: The table code.
            filters: See ``data``.
            start: See ``data``.
            end: See ``data``.
            last: See ``data``.
            wide: Pivot to one column per series.

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_excel(
                output,
                str(table),
                _filters(filters),
                start=as_text(start),
                end=as_text(end),
                last=None if last is None else _whole(last, "last"),
                wide=wide,
            )
        return f"Wrote {rows} rows to {output}"

    def to_parquet(  # ruff: ignore[too-many-parameters, too-many-positional-parameters] - one flag per data() option
        self,
        output: str,
        table: str,
        filters: Any = None,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
    ) -> str:
        """
        This method writes a table (or a slice) to a Parquet file.

        Args:
            output: Destination ``.parquet`` path.
            table: The table code.
            filters: See ``data``.
            start: See ``data``.
            end: See ``data``.
            last: See ``data``.
            wide: Pivot to one column per series.

        Returns:
            A status line naming the file written.
        """
        with self._client() as client:
            path = client.to_parquet(
                output,
                str(table),
                _filters(filters),
                start=as_text(start),
                end=as_text(end),
                last=None if last is None else _whole(last, "last"),
                wide=wide,
            )
        return f"Wrote {path}"

    def update_csv(
        self,
        path: str,
        table: str | None = None,
        filters: Any = None,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        force: bool = False,
    ) -> str:
        """
        This method incrementally updates a tidy CSV of one table in place.

        Args:
            path: The CSV to create or extend.
            table: The table code; read from the file when omitted.
            filters: The slice (see ``data``); by default what the file holds.
            lookback_days: Days before each series' last stored date that are
                re-checked for revisions.
            force: Fetch even if the table looks unchanged since the last run.

        Returns:
            A status line with the number of observations added or revised.
        """
        days = _whole(lookback_days, "lookback-days")
        with self._client() as client:
            changed = client.update_csv(
                path,
                as_text(table),
                _filters(filters),
                lookback_days=days,
                force=force,
            )
        return f"Added or revised {len(changed)} observations in {path}"

    def new_observations(
        self, existing: str, table: str | None = None, filters: Any = None
    ) -> str:
        """
        This method prints (as CSV) only the observations newer than those in a CSV.

        Args:
            existing: A CSV previously written by this library.
            table: The table code; read from the file when omitted.
            filters: The slice (see ``data``); by default what the file holds.

        Returns:
            The missing observations rendered as CSV text.
        """
        with self._client() as client:
            new_rows = client.new_observations(
                existing, as_text(table), _filters(filters)
            )
        return _csv_text(new_rows, _DATE_FORMAT)


def _filters_arg(text: str) -> object:
    """
    This function parses the raw ``--filters`` text as Fire would, keeping codes as text.

    A dict (``{commodity_group: [01]}``) is parsed with leading-zero codes
    such as ``01`` kept as text; the ``dimension=codes;...`` spelling is
    passed on untouched.

    Args:
        text: The argument as typed.

    Returns:
        The parsed dict (or list), or the text itself.
    """
    if text.lstrip()[:1] in {"{", "["}:
        return literal_keeping_codes(text)
    return text


# Arguments that are text: Fire would read 2024.10 as the number 2024.1.
_TEXT_ARGS = ("table", "start", "end", "since", "output", "path", "existing")

# Keep leading-zero category codes ("01") as text inside a dict filter.
set_parse_fns(CSOCLI, {"filters": _filters_arg, **dict.fromkeys(_TEXT_ARGS, str)})
# Fire would read the words "births, deaths" as a tuple. They are a ``*words``
# parameter, which a parser set by name does not reach.
SetParseFn(str)(CSOCLI.search)


def main(argv: list[str] | None = None) -> Any:
    """
    This function is the entry point for the ``cso`` console script.

    Args:
        argv: Optional argument list; defaults to ``sys.argv`` when ``None``.
            Passing a list lets tests drive the CLI without touching argv.

    Returns:
        Whatever the invoked subcommand returns (also printed by Fire).

    Raises:
        SystemExit: With code 1 after printing a concise message for an expected
            error (service failure, network failure, unknown table, invalid
            arguments, an output path that cannot be written).
    """  # ruff: ignore[extraneous-docstring-exception] - raised by wrapkit's run
    return run(
        CSOCLI,
        name="cso",
        logger=_log,
        expected=(CSOError, ValueError, requests.RequestException, OSError),
        argv=argv,
        bool_flags=_BOOL_FLAGS,
    )


def _utf8_pipes() -> None:
    """
    This function writes UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so Irish text (and the euro sign) piped to another program or
    redirected to a file arrives garbled. An interactive console is left
    alone: Python already writes Unicode to it. The original streams are
    changed, as colorama (imported with colorlog) wraps ``sys.stdout`` on
    Windows and writes through to them.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """
    This function runs the ``cso`` console script (and ``python -m cso``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``, which would print a command's output a second time, to
    stderr, and exit with status 1. Fire has already printed it, so it is
    dropped here and a successful command exits 0. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
