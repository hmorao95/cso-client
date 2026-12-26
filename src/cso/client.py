"""
This module provides the HTTP client for the Central Statistics Office (CSO) Ireland PxStat API.

The public entry point is :class:`CSOClient`. It speaks PxStat's JSON-RPC
interface (``https://ws.cso.ie/public/api.jsonrpc``), sending each call as a
GET request with the JSON-RPC body in the ``data`` parameter (or as a POST
when the service refuses the address as too long), and returns typed models or
tidy :class:`pandas.DataFrame` objects.

Why JSON-RPC and not the RESTful URLs: only JSON-RPC filters a table on the
server (a slice of ``CPM01`` is 1.3 kB, the whole table 344 kB), and only
JSON-RPC offers the full-text table search. A call is retried, throttled and
cached like any other request. The RESTful download links of a table are kept
in :attr:`cso.TableInfo.links`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For release dates and the ``since`` date
import hashlib  # For checking that a file is the one its record describes
import json  # For the JSON-RPC request body and its log line
import math  # For the number of series a table has
import warnings  # For naming the periods a bound cannot place
from collections.abc import Iterable  # For filter values that may be iterables
from functools import partial  # For the options a GET and a POST share
from pathlib import Path  # For output file paths
from types import MappingProxyType  # For the read-only per-endpoint limits
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For decoded, untyped JSON
    Literal,  # For the ``as_polars`` overload flags
    overload,  # For the pandas and polars signatures of ``data``
)
from urllib.parse import urlencode  # For the length a request's address would have

import pandas as pd  # For the data frames every query returns
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.frames import as_polars as _to_polars  # For the ``as_polars=True`` output
from wrapkit.frames import (
    empty_tidy,  # For the empty frame when nothing is selected
    period_end,  # For the end of an ``end`` bound
    period_start,  # For the start of a bound
)
from wrapkit.http import (
    EndpointLimit,  # For the data endpoint's own limit
    RateLimit,  # For the request-rate limits
    RetryPolicy,  # For the retry rules
)
from wrapkit.incremental import (
    read_existing,  # For reading the stored CSV
    update_frame,  # For updating the stored CSV in place
)
from wrapkit.io import write_frame  # For writing CSV, Excel and Parquet files
from wrapkit.log import package_logger  # For the package logger
from wrapkit.provenance import (
    read_record,  # For the release a stored CSV holds
    write_record,  # For recording it next to the CSV
)

from cso.exceptions import (
    BlockedError,  # For a web page instead of data
    CSOError,  # For the client's base error class
    CSOHTTPError,  # For failure statuses
    CSORPCError,  # For JSON-RPC error members
    CSOThrottledError,  # For repeated HTTP 429 answers
    TableNotFoundError,  # For unknown table codes
)
from cso.jsonstat import dims_of, to_tidy  # For the tidy frame and its columns
from cso.models import (
    RecentTable,  # For recently released tables
    SearchResult,  # For search hits
    TableInfo,  # For table metadata
    api_datetime,  # For the release time of a data answer
)
from cso.periods import (
    frequency_of,  # For the time dimension's frequency
    period_date,  # For dating time codes against the bounds
)

if TYPE_CHECKING:
    from collections.abc import Mapping  # For the filter and selection type hints

    import polars as pl  # For the polars return type
    import requests  # For the session type hint
    from wrapkit.cache import CacheDir  # For the cache directory type hint
    from wrapkit.provenance import Record  # For the record next to a stored CSV

    from cso.models import Dimension  # For the dimension type hints

DEFAULT_BASE_URL = "https://ws.cso.ie/public/api.jsonrpc"
DEFAULT_TIMEOUT = 120.0
# Cached answers stay fresh for six hours: the CSO publishes at 11:00 on
# release days, and a cached table should not hide a release for long.
DEFAULT_CACHE_TTL = 6 * 3600.0
# update_csv re-checks this many days before each series' last stored date for
# revisions: two years, enough for revised monthly and quarterly releases.
DEFAULT_LOOKBACK_DAYS = 730
# recent_tables looks back this many days when no date is given.
DEFAULT_RECENT_DAYS = 7

#: The languages the service answers in: English and Irish. A table without
#: Irish metadata is served in English.
LANGUAGES = ("en", "ga")

#: The limit on data and metadata requests (``ReadDataset``, ``ReadMetadata``).
#: The CSO publishes no number; PxStat itself throttles anonymous callers, by
#: IP address and User-Agent, to 10 such requests per 180 seconds in its
#: shipped configuration (``throttle.nonSubscribedCallLimit`` and
#: ``nonSubscribedWindowSeconds``), answering HTTP 429 beyond that. One request
#: every 20 s stays under it.
CUBE_RATE_LIMIT = RateLimit(
    per_minute=3,
    source=(
        "PxStat's default throttle, 10 anonymous ReadDataset/ReadMetadata "
        "requests per 180 s (server/build/PxStat/init-db-pxstat.sql in "
        "github.com/CSOIreland/PxStat, read 2026-12-11); the CSO publishes "
        "no limit of its own"
    ),
)

#: The limit on the other calls (search, collection), which PxStat does not
#: throttle. The CSO publishes no limit; one request per second is polite.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    source=(
        "no published limit; client default (none is stated at "
        "https://github.com/CSOIreland/PxStat/wiki or "
        "https://www.cso.ie/en/aboutus/whoweare/copyrightpolicy/, read 2026-12-11)"
    ),
)

# Retries for transient failures (429, 5xx, dropped connections). PxStat's
# throttle window is three minutes, so the waits are long; a numeric
# Retry-After is honoured in full up to two minutes. Every attempt also waits
# on the throttle.
RETRY_POLICY = RetryPolicy(max_retries=3, backoff=20.0, max_wait=90.0)

# The JSON-RPC methods used.
_SEARCH = "PxStat.System.Navigation.Navigation_API.Search"
_COLLECTION = "PxStat.Data.Cube_API.ReadCollection"
_METADATA = "PxStat.Data.Cube_API.ReadMetadata"
_DATASET = "PxStat.Data.Cube_API.ReadDataset"
# The methods PxStat throttles hard (see CUBE_RATE_LIMIT).
_CUBE_METHODS = frozenset({_METADATA, _DATASET})
# The format asked for: JSON-stat 2.0.
_FORMAT = {"type": "JSON-stat", "version": "2.0"}

_THROTTLED = 429
# The body or the address is longer than the service takes.
_TOO_LONG = frozenset({413, 414})
# The shortest address the service is known to refuse (HTTP 414, 25 December
# 2026), in characters. The CSO names no limit.
_REFUSED_LENGTH = 47_371
# How many codes an unknown-category error lists.
_SHOWN_CODES = 8
# The entries of a CSV's provenance record that name the release it holds and
# the language of its labels.
_RELEASE = "cso_release"
_LANGUAGE = "cso_language"

# The package logger. As a library it only emits records; its NullHandler keeps
# them silent until an application (or the CLI, see ``cso.cli``) attaches
# a handler, e.g. ``logging.getLogger("cso").setLevel("DEBUG")``. The service
# is public and keyless, so there is nothing to redact.
_log = package_logger("cso")


class CSOClient(BaseClient):
    """
    This class is a thin, typed wrapper over the CSO's PxStat API.

    Example:
        >>> client = CSOClient()
        >>> df = client.data("CPM01", {"statistic": "CPM01C07"}, start="2024")
        >>> df.columns.tolist()[:4]
        ['date', 'table', 'statistic', 'statistic_label']

    The client can be used as a context manager to ensure the underlying HTTP
    session is closed::

        with CSOClient() as client:
            hits = client.search("consumer price index")
    """

    distribution = "cso-client"
    project_url = "https://github.com/hmorao95/cso-client"
    default_base_url = DEFAULT_BASE_URL
    default_timeout = DEFAULT_TIMEOUT
    rate_limit = RATE_LIMIT
    throttle_key = "ws.cso.ie"
    # The calls PxStat throttles hard have a budget of their own, chosen by
    # name (``call`` passes ``throttle="cube"``), under the key
    # ``ws.cso.ie/cube`` (derived from ``throttle_key`` and the name).
    rate_limits = MappingProxyType(
        {"cube": EndpointLimit(CUBE_RATE_LIMIT, match=False)}
    )
    retry_policy = RETRY_POLICY
    logger = _log
    error_class = CSOError
    default_cache_ttl = DEFAULT_CACHE_TTL
    # The client's User-Agent is sent even through a caller's session.
    force_user_agent = True

    def __init__(  # ruff: ignore[too-many-parameters] - keyword-only configuration
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        lang: str = "en",
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        requests_per_second: float | None = None,
        cache_dir: CacheDir = None,
        cache_ttl: float = DEFAULT_CACHE_TTL,
    ) -> None:
        """
        This method configures the client.

        Args:
            base_url: The JSON-RPC endpoint.
            lang: Language of labels and metadata, ``"en"`` (default) or
                ``"ga"`` (Irish; case-insensitive).
            timeout: Per-request timeout in seconds (large tables take a
                while to build on the server).
            session: An existing :class:`requests.Session` to reuse. When
                omitted, the client creates and owns one.
            requests_per_second: Request rate. ``None`` (default) or ``0``
                means the limits: :data:`CUBE_RATE_LIMIT` (one data or
                metadata request every 20 s) and :data:`RATE_LIMIT` (one
                search or collection request per second). A slower rate is
                allowed; a faster one raises. Every client shares one budget.
            cache_dir: Directory of an on-disk answer cache. Off by default
                (``None``): every call asks the service. Pass a folder, or
                :data:`wrapkit.cache.DEFAULT_CACHE_DIR` for ``~/.cache/cso``.
            cache_ttl: Seconds a cached answer stays fresh (six hours by
                default); ``0`` always asks the service again.

        Raises:
            ValueError: If ``lang`` is not ``"en"`` or ``"ga"``.
            RateLimitError: If ``requests_per_second`` is faster than
                :data:`RATE_LIMIT` (``wrapkit.http.RateLimitError``).
        """  # ruff: ignore[extraneous-docstring-exception] - RateLimitError propagates from wrapkit Throttle
        language = str(lang).strip().lower()
        if language not in LANGUAGES:
            msg = f"lang must be one of {', '.join(LANGUAGES)}, got {lang!r}."
            raise ValueError(msg)
        self.lang = language
        # An address at least this long is sent as a POST; lowered when the
        # service refuses a shorter one (see ``call``).
        self._refused_length = _REFUSED_LENGTH
        # BaseClient builds the session (closed by ``close`` only when it made
        # it), the User-Agent, the cache and two throttles, each shared by
        # every client in the process: ``_throttle``, for the calls PxStat
        # does not throttle (RATE_LIMIT, key ``ws.cso.ie``), and the strict
        # "cube" one (``rate_limits``), built on the first data or metadata
        # call, at the caller's rate only when that is slower than
        # CUBE_RATE_LIMIT. Retries wait their turn; cache hits do not.
        super().__init__(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            session=session,
            requests_per_second=requests_per_second,
            cache_dir=cache_dir,
            cache_ttl=cache_ttl,
        )

    def _repr_fields(self) -> dict[str, object]:
        """
        This method shows the language next to the timeout in ``repr``.

        Returns:
            The fields, such as ``{"timeout": 120.0, "lang": "en"}``.
        """
        return {**super()._repr_fields(), "lang": self.lang}

    def _announce(
        self,
        method: str,
        label: str,
        pairs: list[tuple[str, Any]],
        body: object = None,
    ) -> None:
        """
        This method logs a call at DEBUG as ``GET`` (or ``POST``) ``<JSON-RPC method> <its params>``.

        Args:
            method: The HTTP method.
            label: The full JSON-RPC method (``call`` passes it as
                ``log_label``).
            pairs: The query parameters of a GET: the JSON-RPC body in ``data``.
            body: The JSON-RPC body of a POST.
        """
        request = body if isinstance(body, dict) else json.loads(dict(pairs)["data"])
        params = request["params"]
        self.logger.debug(
            "%s %s %s", method, label, json.dumps(params, ensure_ascii=False)
        )

    def _cacheable(self, resp: requests.Response) -> bool:  # ruff: ignore[unused-self] - a BaseClient hook
        """
        This method caches only answers that found something: a non-null ``result``.

        Args:
            resp: An answer that passed ``_check``.

        Returns:
            Whether :func:`_result_of` would return a result that is not
            ``None`` (an unknown table answers ``null``).
        """
        try:
            payload = resp.json()
        except ValueError:
            return False
        return (
            isinstance(payload, dict)
            and not payload.get("error")
            and payload.get("result") is not None
        )

    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method raises the package's error for a web page or a failure status.

        Args:
            resp: The final answer (after retries).
            label: The short method name.
        """
        del label  # messages name the endpoint, as before
        _check_status(resp, self.base_url)

    # -- low-level ---------------------------------------------------------

    def call(self, method: str, params: dict[str, Any]) -> Any:
        """
        This method calls a JSON-RPC method (or reads the cache) and returns its result.

        The request is a GET with the JSON-RPC body in the ``data`` query
        parameter, which PxStat accepts like a POST. When the service refuses
        the address as too long (thousands of time codes, say), the same body
        is sent as a POST, and so is every later call of this client with an
        address of that length or more. An address as long as one the CSO has
        refused before (47,371 characters) is not tried.

        Args:
            method: The method, such as ``PxStat.Data.Cube_API.ReadDataset``.
            params: Its parameters.

        Returns:
            The decoded ``result`` member (``None`` when the service found
            nothing, as for an unknown table).

        Raises:
            CSOThrottledError: If the service keeps answering HTTP 429.
            CSOHTTPError: If the response status is not a success code (HTTP
                413 and 414: only when the POST is refused too).
            BlockedError: If the service answers with a web page.
            CSORPCError: If the answer holds a JSON-RPC ``error``.
            ValueError: If a success response is not JSON-RPC.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _check and _result_of
        body = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
        query = [("data", json.dumps(body, ensure_ascii=False, separators=(",", ":")))]
        length = len(f"{self.base_url}?{urlencode(query)}")
        # Only answers that found something are cached (see ``_cacheable``).
        send = partial(
            self._send,
            label=method.rsplit(".", 1)[-1],
            log_label=method,
            cache=True,
            throttle="cube" if method in _CUBE_METHODS else None,
        )
        if length < self._refused_length:
            try:
                return _result_of(send("GET", self.base_url, params=query), method)
            except CSOHTTPError as exc:
                if exc.status_code not in _TOO_LONG:
                    raise
            _log.debug("An address of %d characters was refused: POST", length)
            self._refused_length = length
        return _result_of(send("POST", self.base_url, json=body), method)

    # -- discovery ---------------------------------------------------------

    def search(self, query: str) -> list[SearchResult]:
        """
        This method searches the tables by keyword (title, subject, product, variables).

        Args:
            query: Words to look for, such as ``"consumer price index"``.

        Returns:
            The matching tables, in the service's order (most relevant first).

        Raises:
            ValueError: If ``query`` is blank.
        """
        text = str(query).strip()
        if not text:
            msg = "Give some words to search for."
            raise ValueError(msg)
        result = self.call(_SEARCH, {"Search": text, "LngIsoCode": self.lang})
        hits = [SearchResult.from_dict(r) for r in _objects(result)]
        _log.info("Search %r: %d tables", text, len(hits))
        return hits

    def search_frame(self, query: str) -> pd.DataFrame:
        """
        This method searches the tables and returns one row per table.

        Args:
            query: Words to look for (see :meth:`search`).

        Returns:
            Columns ``table``, ``title``, ``subject``, ``product``,
            ``frequency``, ``first_period``, ``last_period``, ``released``,
            ``copyright`` and ``archived``.
        """
        rows = [
            {
                "table": r.code,
                "title": r.title,
                "subject": r.subject,
                "product": r.product,
                "frequency": r.frequency,
                "first_period": r.first_period,
                "last_period": r.last_period,
                "released": pd.Timestamp(r.released) if r.released else pd.NaT,
                "copyright": r.copyright,
                "archived": r.archived,
            }
            for r in self.search(query)
        ]
        return pd.DataFrame(rows, columns=_SEARCH_COLUMNS)

    def recent_tables(self, since: str | dt.date | None = None) -> list[RecentTable]:
        """
        This method lists the tables released or revised since a date (``ReadCollection``).

        Args:
            since: The first day to include (``"2026-12-01"`` or a date); by
                default the last seven days. The service fails (HTTP 500) when
                asked for every table at once, so a date is always sent.

        Returns:
            One :class:`RecentTable` per table, newest release first.
        """
        day = _day(since)
        result = self.call(_COLLECTION, {"language": self.lang, "datefrom": day})
        items = (result or {}).get("link", {}).get("item") if result else None
        tables = [RecentTable.from_dict(i) for i in _objects(items)]
        tables.sort(
            key=lambda t: t.updated or dt.datetime.min.replace(tzinfo=dt.UTC),
            reverse=True,
        )
        _log.info("%d tables released since %s", len(tables), day)
        return tables

    def recent_frame(self, since: str | dt.date | None = None) -> pd.DataFrame:
        """
        This method lists the recently released tables as a DataFrame.

        Args:
            since: The first day to include (see :meth:`recent_tables`).

        Returns:
            Columns ``table``, ``label``, ``updated`` (UTC), ``time_dimension``,
            ``first_period``, ``last_period`` and ``copyright``.
        """
        rows = [
            {
                "table": t.code,
                "label": t.label,
                "updated": pd.Timestamp(t.updated) if t.updated else pd.NaT,
                "time_dimension": t.time_dimension,
                "first_period": t.periods[0] if t.periods else "",
                "last_period": t.periods[-1] if t.periods else "",
                "copyright": t.copyright,
            }
            for t in self.recent_tables(since)
        ]
        return pd.DataFrame(rows, columns=_RECENT_COLUMNS)

    # -- metadata ----------------------------------------------------------

    def metadata(self, table: str) -> TableInfo:
        """
        This method fetches a table's metadata: dimensions, categories, units, release.

        Args:
            table: The table (matrix) code, such as ``"CPM01"``.

        Returns:
            The :class:`TableInfo`.

        Raises:
            TableNotFoundError: If the CSO has no such table.
        """
        code = _table_code(table)
        result = self.call(
            _METADATA, {"matrix": code, "language": self.lang, "format": _FORMAT}
        )
        if not isinstance(result, dict):
            raise TableNotFoundError(code)
        return TableInfo.from_dict(result)

    def dimensions(self, table: str | TableInfo) -> pd.DataFrame:
        """
        This method lists every category of every dimension of a table.

        Args:
            table: A table code, or metadata already fetched.

        Returns:
            One row per category: ``dimension`` (the id), ``dimension_label``,
            ``role`` (``metric``, ``time`` or ``classification``), ``column``
            (its column in the tidy frame), ``code``, ``label`` and ``unit``
            (statistics only).
        """
        info = table if isinstance(table, TableInfo) else self.metadata(table)
        rows = [
            {
                "dimension": dim.id,
                "dimension_label": dim.label,
                "role": dim.role,
                "column": dim.column,
                "code": code,
                "label": dim.label_of(code),
                "unit": dim.units.get(code, ""),
            }
            for dim in info.dimensions
            for code in dim.codes
        ]
        return pd.DataFrame(rows, columns=_DIMENSION_COLUMNS)

    # -- data --------------------------------------------------------------

    def dataset_raw(
        self, table: str, selection: Mapping[str, Iterable[str]] | None = None
    ) -> dict[str, Any]:
        """
        This method fetches a table, or a slice of it, as the decoded JSON-stat 2.0 dataset.

        Args:
            table: The table code.
            selection: Dimension id to the category codes to keep, exactly as
                the service names them; a dimension left out is kept whole.
                ``None`` fetches the whole table.

        Returns:
            The dataset.

        Raises:
            TableNotFoundError: If the CSO has no such table.
        """
        code = _table_code(table)
        chosen = {str(k): [str(c) for c in v] for k, v in (selection or {}).items()}
        params = {
            "class": "query",
            "id": list(chosen),
            "dimension": {k: {"category": {"index": v}} for k, v in chosen.items()},
            "extension": {
                "matrix": code,
                "language": {"code": self.lang},
                "format": _FORMAT,
            },
            "version": "2.0",
        }
        result = self.call(_DATASET, params)
        if not isinstance(result, dict):
            raise TableNotFoundError(code)
        return result

    @overload
    def data(
        self,
        table: str,
        filters: Mapping[str, Any] | None = ...,
        *,
        start: str | None = ...,
        end: str | None = ...,
        last: int | None = ...,
        wide: bool = ...,
        labels: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def data(
        self,
        table: str,
        filters: Mapping[str, Any] | None = ...,
        *,
        start: str | None = ...,
        end: str | None = ...,
        last: int | None = ...,
        wide: bool = ...,
        labels: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def data(  # ruff: ignore[too-many-parameters] - keyword-only options
        self,
        table: str,
        filters: Mapping[str, Any] | None = None,
        *,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
        labels: bool = True,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches a table's observations as a tidy (or wide) DataFrame.

        Without ``filters``, ``start``, ``end`` or ``last`` the whole table is
        fetched in one request. With any of them the table's metadata is read
        first (one more request), the filters are checked against it, and only
        the slice asked for is fetched: the CSO filters on the server.

        Args:
            table: The table code, such as ``"CPM01"``.
            filters: Dimension to categories, such as
                ``{"statistic": "CPM01C07", "Commodity Group": ["-", "01"]}``.
                A dimension is named by its id (``C01779V03424``), its label
                (``Commodity Group``) or its tidy column (``commodity_group``);
                a category by its code or its label. A text with commas that
                is not itself a code or label is split into several. Time may
                be filtered here too (``{"time": ["202511", "202512"]}``).
            start: Keep periods starting on or after this date or period
                (``"2020"``, ``"2020-Q2"``, ``"2020-06"``, ``"2020-06-15"``).
            end: Keep periods up to this date or period; a period covers all
                of it (``"2024"`` keeps all of 2024).
            last: Keep only the latest ``last`` periods (after ``start`` and
                ``end``).
            wide: Pivot to ``date``, ``period`` and one column per series.
            labels: Name the wide columns by their labels (``True``,
                default) or their codes.
            as_polars: Return a :class:`polars.DataFrame` (requires the
                ``polars`` extra).

        Returns:
            The tidy long shape: ``date`` (``datetime64[ns]``, the first day
            of the period; see :func:`cso.periods.period_date`), ``table``,
            ``statistic`` and ``statistic_label``, a code and a ``_label``
            column per classification (``commodity_group``,
            ``commodity_group_label``), ``period`` (the raw time code),
            ``value`` (``float64``, NaN where the CSO has no figure) and
            ``unit`` (the statistic's unit). With ``wide=True``, one column
            per series.

        Raises:
            TableNotFoundError: If the CSO has no such table.
            ValueError: If ``start`` lies after the period that ``end`` names
                (no request is sent then), a filter names an unknown dimension
                or category, a bound cannot be parsed, or a bound is given and
                none of the periods has a date to compare with it. When only
                some have none, they are left out with a ``UserWarning`` naming
                them.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by the helpers
        _bounds(start, end)  # Exchanged dates are refused before any request.
        whole = not filters and start is None and end is None and last is None
        if whole:
            dataset = self.dataset_raw(table)
            info = TableInfo.from_dict(dataset)
            frame = to_tidy(dataset, info)
        else:
            info = self.metadata(table)
            frame, _ = self._slice(info, filters, start=start, end=end, last=last)
        _log.info("Fetched %d observations of table %s", len(frame), info.code)
        if wide:
            frame = to_wide(frame, info, labels=labels)
        return _to_polars(frame, "cso-client") if as_polars else frame

    def _slice(
        self,
        info: TableInfo,
        filters: Mapping[str, Any] | None,
        *,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        keep_undated: bool = False,
    ) -> tuple[pd.DataFrame, str | None]:
        """
        This method fetches the slice of a table that the filters and bounds select.

        Args:
            info: The table's metadata.
            filters: See :meth:`data`.
            start: See :meth:`data`.
            end: See :meth:`data`.
            last: See :meth:`data`.
            keep_undated: Keep the periods whose code has no known date
                whatever the bounds, instead of refusing or leaving them out.

        Returns:
            The tidy frame (empty, with no request, when nothing is selected),
            and the release the data answer belongs to (see
            :func:`_release_text`), ``None`` when unknown.
        """
        selection = resolve_filters(info, filters)
        bounds = _bounds(start, end)
        time = info.time
        if time is not None and (bounds != (None, None) or last is not None):
            codes = selection.get(time.id, list(time.codes))
            dates = _period_dates(info, codes)
            if bounds != (None, None) and not keep_undated:
                _check_dated(info, dates)
            selection[time.id] = _periods_within(
                dates, bounds, last, keep_undated=keep_undated
            )
        if any(not codes for codes in selection.values()):
            _log.info("Nothing in table %s matches the filters", info.code)
            return empty_tidy(dims_of(info)), None
        dataset = self.dataset_raw(info.code, selection)
        frame = to_tidy(dataset, info)
        release = _release_text(api_datetime(dataset.get("updated")))
        return _filter_dates(frame, bounds, keep_undated=keep_undated), release

    def to_csv(  # ruff: ignore[too-many-parameters] - keyword-only options
        self,
        path: str | Path,
        table: str,
        filters: Mapping[str, Any] | None = None,
        *,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
    ) -> int:
        """
        This method fetches observations and writes them to a CSV file.

        Args:
            path: Destination CSV path.
            table: The table code.
            filters: See :meth:`data`.
            start: See :meth:`data`.
            end: See :meth:`data`.
            last: See :meth:`data`.
            wide: Write one column per series.

        Returns:
            The number of rows written.
        """
        frame = self.data(table, filters, start=start, end=end, last=last, wide=wide)
        write_frame(frame, path, "csv")
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_excel(  # ruff: ignore[too-many-parameters] - keyword-only options
        self,
        path: str | Path,
        table: str,
        filters: Mapping[str, Any] | None = None,
        *,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
    ) -> int:
        """
        This method fetches observations and writes them to an Excel workbook (sheet ``data``).

        Args:
            path: Destination ``.xlsx`` path.
            table: The table code.
            filters: See :meth:`data`.
            start: See :meth:`data`.
            end: See :meth:`data`.
            last: See :meth:`data`.
            wide: Write one column per series.

        Returns:
            The number of rows written.
        """
        frame = self.data(table, filters, start=start, end=end, last=last, wide=wide)
        write_frame(frame, path, "excel")
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_parquet(  # ruff: ignore[too-many-parameters] - keyword-only options
        self,
        path: str | Path,
        table: str,
        filters: Mapping[str, Any] | None = None,
        *,
        start: str | None = None,
        end: str | None = None,
        last: int | None = None,
        wide: bool = False,
    ) -> Path:
        """
        This method fetches observations and writes them to a Parquet file.

        Args:
            path: Destination ``.parquet`` path.
            table: The table code.
            filters: See :meth:`data`.
            start: See :meth:`data`.
            end: See :meth:`data`.
            last: See :meth:`data`.
            wide: Write one column per series.

        Returns:
            The path that was written.
        """
        frame = self.data(table, filters, start=start, end=end, last=last, wide=wide)
        written = write_frame(frame, path, "parquet")
        _log.info("Wrote %d rows to %s", len(frame), written)
        return written

    # -- incremental -------------------------------------------------------

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        table: str | None = None,
        filters: Mapping[str, Any] | None = None,
    ) -> pd.DataFrame:
        """
        This method returns only the observations newer than what ``existing`` holds.

        For each series (one combination of statistic and classification
        codes) the latest stored period is the cutoff and only later periods
        are returned. Without ``filters`` only the series ``existing`` holds
        are checked; a series that ``filters`` name and ``existing`` lacks
        comes in full. A period whose code has no known date is returned when
        ``existing`` does not hold it. Unlike :meth:`update_csv`, revised older
        values are not looked for.

        Args:
            existing: A tidy DataFrame or a CSV written by this library, for
                one table.
            table: The table; read from ``existing`` when ``None``.
            filters: The slice to check (see :meth:`data`); by default the
                series ``existing`` holds.

        Returns:
            Only the new rows, in the tidy shape.
        """
        stored = _load_existing(existing)
        info = self.metadata(_stored_table(stored, table))
        fresh, _ = self._fetch_after(info, stored, filters, lookback_days=None)
        return fresh

    def update_csv(
        self,
        path: str | Path,
        table: str | None = None,
        filters: Mapping[str, Any] | None = None,
        *,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        force: bool = False,
    ) -> pd.DataFrame:
        """
        This method incrementally updates a tidy CSV file of one table in place.

        The first run (file missing) writes the slice asked for. Later runs read
        the table's metadata (one request) and stop there when the file holds
        the table's current release and no ``filters`` are given. Otherwise they
        fetch, for each stored series, the periods from ``lookback_days`` before
        its last stored date (before today, when the file holds projections for
        later dates) onwards and compare them with the file, since the CSO
        revises recent figures: new periods are appended and revised values (or
        labels and units) overwrite the stored ones; older history is kept as
        stored. Series that ``filters`` name and the file lacks are added in
        full; without ``filters`` no series is added, a category new to the
        table included. Periods whose code has no
        known date are compared on every fetch. A file that holds rows without a
        date for periods that can be dated (written by version 0.2.0 or earlier)
        is fetched once in full to fill the dates in; those rows count as
        revised. The file is left untouched when nothing is new or revised. The
        update is wrapkit's ``update_frame``: the file is sorted by the table's
        codes and period and has the same bytes on every run, and a stored
        file with other columns raises
        ``wrapkit.incremental.SchemaChangeError``.

        The release a file holds and the language of its labels are kept next
        to it, in wrapkit's provenance record ``<path>.provenance.json``, with
        a hash of the file (line ends aside, which Git may change). Keep the
        two together (in Git, too). A file without a record (written by version
        0.3.0 or earlier, or by :meth:`to_csv`), or changed since it was
        recorded, is fetched. The file's modification time plays no part: a
        Git checkout or a copy resets it. A provenance record that something
        else wrote is left as it is, and the file is then fetched every time.

        Args:
            path: The CSV file to create or update.
            table: The table; required on the first run, otherwise read from
                the file.
            filters: The slice (see :meth:`data`); by default the series the
                file already holds.
            lookback_days: Days before each series' last stored date, or
                before today if that is earlier, that are re-checked for
                revisions (two years by default; ``0`` re-checks only the last
                stored period).
            force: Fetch even when the file holds the table's current release.

        Returns:
            The rows newly added or revised (empty when the file was current).

        Raises:
            ValueError: If ``lookback_days`` is negative, or the file is
                recorded as holding labels in the other language.
        """
        if lookback_days < 0:
            msg = f"lookback_days must be zero or more, got {lookback_days!r}"
            raise ValueError(msg)
        csv_path = Path(path)
        existed = csv_path.exists() and csv_path.stat().st_size > 0
        stored = _load_existing(csv_path if existed else None)
        info = self.metadata(_stored_table(stored, table))
        held = _held(csv_path)
        _check_language(csv_path, held.get(_LANGUAGE), _language_of(info, self.lang))
        latest = _release_text(info.updated)
        current = latest is not None and held.get(_RELEASE) == latest
        if current and not force and not filters:
            _log.info("%s is already up to date (%s unchanged)", csv_path, info.code)
            return empty_tidy(dims_of(info))
        _check_columns(stored, info)
        fresh, release = self._fetch_after(
            info, stored, filters, lookback_days=lookback_days
        )
        # The file as a whole holds the release fetched, unless only some of
        # its series, or only some periods, were asked for. The metadata, which
        # list the periods to ask for, must be of the same release: with a
        # cache, either answer can be older than the other.
        whole = release == latest and (stored.empty or not filters or current)
        if info.time is not None and info.time.id in resolve_filters(info, filters):
            whole = False
        dims = dims_of(info)
        keys = _key_columns(info)
        if fresh.empty and existed:
            _log.info("%s is already up to date", csv_path)
            return fresh
        result = update_frame(
            csv_path,
            fresh,
            keys,
            # Not by the labels: a reworded one would move the rows that have it.
            [*keys, "date"],
            value_cols=[c for c in ["date", *dims, "value", "unit"] if c not in keys],
            number_cols=["value"],
        )
        if not result.written:
            _log.info("%s is already up to date", csv_path)
        else:
            _log.info(
                "Added or revised %d observations in %s (%d rows total)",
                len(result.changes),
                csv_path,
                result.rows,
            )
        if whole or result.written:
            _record(
                csv_path,
                result.rows,
                {
                    _RELEASE: release if whole else None,
                    _LANGUAGE: _language_of(info, self.lang),
                },
            )
        return result.changes

    def _fetch_after(
        self,
        info: TableInfo,
        stored: pd.DataFrame,
        filters: Mapping[str, Any] | None,
        *,
        lookback_days: int | None,
    ) -> tuple[pd.DataFrame, str | None]:
        """
        This method fetches the slice, keeping rows past each stored series' cutoff.

        The cutoff is the latest date ``stored`` holds for the series. With
        ``lookback_days=None`` only rows strictly after it are kept; otherwise
        rows on or after ``lookback_days`` before it (or before today, when that
        is earlier), so revised values can be compared. Without ``filters`` only
        the series ``stored`` holds are fetched, from the earliest cutoff on;
        with them, series absent from ``stored`` are kept in full. Rows without
        a date have no place around a cutoff: they are all kept, or, with
        ``lookback_days=None``, those whose period is not stored. Stored rows
        without a date whose period can be dated take that date with
        ``lookback_days=None``; otherwise there is then no cutoff, so the caller
        can fill in their dates.

        Args:
            info: The table's metadata.
            stored: The stored rows of this table (possibly empty).
            filters: The slice; the stored series when ``None``.
            lookback_days: Days re-checked before the cutoff, or ``None`` for a
                strictly-newer cutoff.

        Returns:
            The fetched rows past each series' cutoff, in the tidy shape, and
            the release they belong to (see :meth:`_slice`).
        """
        wanted = filters or _stored_filters(info, stored)
        series = _series_columns(info)
        if "period" not in stored.columns:
            stored = stored.assign(period="")
        last_seen = _last_dates(info, stored, date_periods=lookback_days is None)
        if lookback_days is not None:
            # A projection is dated years ahead: count back from today instead,
            # or a new one would replace only the last years of the stored one.
            today = pd.Timestamp(dt.datetime.now(dt.UTC).date())
            last_seen = {key: min(last, today) for key, last in last_seen.items()}
        window = pd.Timedelta(days=lookback_days or 0)
        start = None
        if last_seen and not filters:
            start = (min(last_seen.values()) - window).date().isoformat()
        fresh, release = self._slice(info, wanted, start=start, keep_undated=True)
        if not filters and not stored.empty:
            _log_unheld(info, stored)
        if not filters and not stored.empty and not fresh.empty:
            # The service answers with every combination of the stored codes; the
            # file may hold only some of them.
            held = _series_key(fresh, series).isin(_series_key(stored, series))
            fresh = fresh[held.to_numpy()].reset_index(drop=True)
        undated = fresh[fresh["date"].isna()]
        if lookback_days is None and not undated.empty and not stored.empty:
            keys = _key_columns(info)
            known = _series_key(undated, keys).isin(_series_key(stored, keys))
            fresh = fresh.drop(index=undated.index[known.to_numpy()])
        if not fresh.empty and last_seen:
            cutoff = pd.to_datetime(_series_key(fresh, series).map(last_seen))
            after = (
                fresh["date"] > cutoff
                if lookback_days is None
                else fresh["date"] >= cutoff - window
            )
            fresh = fresh[(cutoff.isna() | after | fresh["date"].isna()).to_numpy()]
        _log.debug("%d observations past the stored cutoff", len(fresh))
        return fresh.reset_index(drop=True), release


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

_SEARCH_COLUMNS = [
    "table",
    "title",
    "subject",
    "product",
    "frequency",
    "first_period",
    "last_period",
    "released",
    "copyright",
    "archived",
]
_RECENT_COLUMNS = [
    "table",
    "label",
    "updated",
    "time_dimension",
    "first_period",
    "last_period",
    "copyright",
]
_DIMENSION_COLUMNS = [
    "dimension",
    "dimension_label",
    "role",
    "column",
    "code",
    "label",
    "unit",
]


def _check_status(response: requests.Response, url: str) -> None:
    """
    This function raises the package's error for a web page or a failure status.

    Args:
        response: The final answer (after retries).
        url: The endpoint, for messages (the query holds the request body).

    Raises:
        CSOThrottledError: On HTTP 429.
        BlockedError: If the body is a web page (a bot challenge, a firewall
            block or a maintenance page), whatever the status but 413 and 414.
        CSOHTTPError: On any other failure status; for 413 and 414 it says
            that the selection is too long.
    """
    if response.status_code in _TOO_LONG:
        msg = (
            "the selection is too long for the service. Name fewer categories "
            "or periods, or fetch the whole table and cut it afterwards."
        )
        raise CSOHTTPError(response.status_code, url, msg)
    text = response.text or ""
    if text.lstrip()[:1] == "<" or "html" in response.headers.get("Content-Type", ""):
        msg = (
            f"The CSO answered {url} with a web page (HTTP {response.status_code}) "
            "instead of data: a bot challenge, a block or maintenance. Try again "
            "later, from a browser if need be; this client does not get past it."
        )
        raise BlockedError(msg)
    detail = " ".join(text.split())[:200]
    if response.status_code == _THROTTLED:
        raise CSOThrottledError(response.status_code, url, detail or "throttled")
    if not response.ok:
        raise CSOHTTPError(response.status_code, url, detail)


def _result_of(response: requests.Response, method: str) -> Any:
    """
    This function returns the JSON-RPC ``result`` of an answer that passed ``_check``.

    Args:
        response: The final answer (after retries).
        method: The JSON-RPC method called.

    Returns:
        The ``result`` member.

    Raises:
        CSORPCError: If the answer holds an ``error`` member.
        ValueError: If a success body is not a JSON-RPC answer.
    """
    try:
        payload = response.json()
    except ValueError as exc:
        msg = f"The CSO answered {method} with a body that is not JSON."
        raise ValueError(msg) from exc
    if not isinstance(payload, dict):
        msg = f"Unexpected CSO answer to {method}: not a JSON-RPC object."
        raise ValueError(msg)  # ruff: ignore[type-check-without-type-error] - a malformed answer is a ValueError, as everywhere here
    error = payload.get("error")
    if error:
        info = error if isinstance(error, dict) else {"message": str(error)}
        code = info.get("code")
        raise CSORPCError(
            method,
            code if isinstance(code, int) else None,
            str(info.get("message") or info.get("data") or "unknown error"),
        )
    return payload.get("result")


def _objects(items: Any) -> list[dict[str, Any]]:
    """
    This function returns the objects of a JSON list, ignoring anything else.

    Args:
        items: The decoded JSON (a list, or ``None``).

    Returns:
        Its object members.
    """
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _table_code(table: object) -> str:
    """
    This function validates a table code.

    Args:
        table: The code given.

    Returns:
        The code, stripped.

    Raises:
        ValueError: If it is blank.
    """
    code = str(table or "").strip()
    if not code:
        msg = "Give a CSO table code, such as CPM01."
        raise ValueError(msg)
    return code


def _day(since: str | dt.date | None) -> str:
    """
    This function turns the ``since`` argument into the service's ``YYYY-MM-DD``.

    Args:
        since: A date, an ISO date text, or ``None`` for seven days ago.

    Returns:
        The day as text.

    Raises:
        ValueError: If the text is not a date.
    """
    if since is None:
        return (
            dt.datetime.now(dt.UTC).date() - dt.timedelta(DEFAULT_RECENT_DAYS)
        ).isoformat()
    if isinstance(since, dt.datetime):
        return since.date().isoformat()
    if isinstance(since, dt.date):
        return since.isoformat()
    try:
        return dt.date.fromisoformat(str(since).strip()).isoformat()
    except ValueError as exc:
        msg = f"since must be a date such as 2026-12-01, got {since!r}."
        raise ValueError(msg) from exc


def _values(raw: object) -> list[str]:
    """
    This function turns one filter's value into a list of texts.

    Args:
        raw: A text, a number, or an iterable of them.

    Returns:
        The values, stripped, blanks dropped.
    """
    items: list[object] = (
        list(raw) if isinstance(raw, Iterable) and not isinstance(raw, str) else [raw]
    )
    return [str(v).strip() for v in items if str(v).strip()]


def _match(dim: Dimension, value: str) -> str | None:
    """
    This function returns the code ``value`` names in a dimension: a code or a label.

    Args:
        dim: The dimension.
        value: A code or label.

    Returns:
        The code, or ``None`` when nothing matches.
    """
    if value in dim.codes:
        return value
    folded = value.casefold()
    for code in dim.codes:
        if dim.label_of(code).strip().casefold() == folded or code.casefold() == folded:
            return code
    return None


def resolve_filters(
    info: TableInfo, filters: Mapping[str, Any] | None
) -> dict[str, list[str]]:
    """
    This function translates filters into the category codes of each dimension.

    Args:
        info: The table's metadata.
        filters: Dimension (id, label or column) to categories (codes or
            labels); a text with commas that is no code or label itself is
            split.

    Returns:
        Dimension id to codes, in the table's order of categories.

    Raises:
        ValueError: If a dimension or a category is unknown.
    """
    selection: dict[str, list[str]] = {}
    for key, raw in (filters or {}).items():
        try:
            dim = info.dimension(str(key))
        except KeyError as exc:
            raise ValueError(exc.args[0]) from exc
        chosen: set[str] = set()
        unknown: list[str] = []
        for value in _values(raw):
            code = _match(dim, value)
            parts = [p.strip() for p in value.split(",") if p.strip()]
            if code is None and len(parts) > 1:
                codes = [_match(dim, p) for p in parts]
                unknown += [p for p, c in zip(parts, codes, strict=True) if c is None]
                chosen.update(c for c in codes if c is not None)
            elif code is None:
                unknown.append(value)
            else:
                chosen.add(code)
        if unknown:
            shown = dim.codes[:_SHOWN_CODES]
            more = ", ..." if len(dim.codes) > _SHOWN_CODES else ""
            sample = ", ".join(shown) + more
            msg = (
                f"Unknown {dim.label} ({dim.id}) in table {info.code}: "
                f"{', '.join(unknown)}. Its codes are {sample}."
            )
            raise ValueError(msg)
        previous = set(selection.get(dim.id, chosen))
        selection[dim.id] = [c for c in dim.codes if c in chosen and c in previous]
    return selection


def _bounds(
    start: str | None, end: str | None
) -> tuple[pd.Timestamp | None, tuple[pd.Timestamp, bool] | None]:
    """
    This function parses the ``start`` and ``end`` bounds.

    Args:
        start: Lower bound text, or ``None``.
        end: Upper bound text, or ``None``.

    Returns:
        The first instant of ``start``, and the upper bound with whether it is
        inclusive: a period (year, quarter, month) ends at the exclusive start
        of the next one; a full date is inclusive.

    Raises:
        ValueError: If ``start`` lies after the period that ``end`` names.
    """
    low = period_start(str(start)) if start is not None else None
    high: tuple[pd.Timestamp, bool] | None = None
    if end is not None:
        label = str(end)
        bound = period_end(label)
        inclusive = bound == period_start(label)
        high = (bound, inclusive)
        if low is not None and (low > bound or (low == bound and not inclusive)):
            msg = f"start ({start}) is after end ({end})."
            raise ValueError(msg)
    return low, high


def _within(
    date: object,
    bounds: tuple[pd.Timestamp | None, tuple[pd.Timestamp, bool] | None],
) -> bool:
    """
    This function tells whether a period's date is within the bounds.

    Args:
        date: The period's first day (``None`` or ``NaT`` when unknown).
        bounds: As :func:`_bounds` returns.

    Returns:
        ``True`` when within; an unknown date is within only without bounds.
    """
    low, high = bounds
    # NaT and None are not Timestamps: an unknown date.
    if not isinstance(date, pd.Timestamp):
        return low is None and high is None
    stamp = date
    if low is not None and stamp < low:
        return False
    if high is not None:
        bound, inclusive = high
        return bool(stamp <= bound) if inclusive else bool(stamp < bound)
    return True


def _period_dates(
    info: TableInfo, codes: Iterable[str]
) -> dict[str, pd.Timestamp | None]:
    """
    This function dates time codes by the frequency of a table's time dimension.

    Args:
        info: The table's metadata.
        codes: Time codes.

    Returns:
        Each code's date in the order given, ``None`` where it has none.
    """
    frequency = frequency_of(info.time.id) if info.time else None
    return {code: period_date(code, frequency) for code in codes}


def _check_dated(info: TableInfo, dates: Mapping[str, pd.Timestamp | None]) -> None:
    """
    This function reports the periods that ``start`` and ``end`` cannot be compared with.

    Args:
        info: The table's metadata.
        dates: As :func:`_period_dates` returns.

    Raises:
        ValueError: If there are periods and none has a date. When only some
            have none, a ``UserWarning`` names them instead.
    """
    undated = [code for code, date in dates.items() if date is None]
    if not undated:
        return
    names = ", ".join(undated[:5]) + (", ..." if len(undated) > 5 else "")  # ruff: ignore[magic-value-comparison] - as many as fit a message
    if len(undated) == len(dates):
        msg = (
            f"start and end cannot be applied to table {info.code}: the dates of "
            f"its time codes are not known ({names}). Use last, or a time filter."
        )
        raise ValueError(msg)
    msg = (
        f"start and end leave out {len(undated)} of the {len(dates)} periods of "
        f"table {info.code}, whose dates are not known: {names}."
    )
    warnings.warn(msg, UserWarning, stacklevel=4)


def _periods_within(
    dates: Mapping[str, pd.Timestamp | None],
    bounds: tuple[pd.Timestamp | None, tuple[pd.Timestamp, bool] | None],
    last: int | None,
    *,
    keep_undated: bool = False,
) -> list[str]:
    """
    This function selects the time codes within the bounds, then the latest ``last``.

    Args:
        dates: Each time code's date (see :func:`_period_dates`), oldest first.
        bounds: As :func:`_bounds` returns.
        last: How many of the latest periods to keep, or ``None`` for all.
        keep_undated: Keep the codes without a date whatever the bounds.

    Returns:
        The selected codes, oldest first.

    Raises:
        ValueError: If ``last`` is not a positive whole number.
    """
    chosen = [
        code
        for code, date in dates.items()
        if _within(date, bounds) or (keep_undated and date is None)
    ]
    if last is None:
        return chosen
    if isinstance(last, bool) or not isinstance(last, int) or last < 1:
        msg = f"last must be a positive whole number of periods, got {last!r}."
        raise ValueError(msg)
    return chosen[-last:]


def _filter_dates(
    frame: pd.DataFrame,
    bounds: tuple[pd.Timestamp | None, tuple[pd.Timestamp, bool] | None],
    *,
    keep_undated: bool = False,
) -> pd.DataFrame:
    """
    This function keeps the rows of a tidy frame between the bounds.

    Args:
        frame: A tidy frame.
        bounds: As :func:`_bounds` returns.
        keep_undated: Keep the rows without a date too.

    Returns:
        The rows within the bounds (the frame itself when there are none).
    """
    if frame.empty or bounds == (None, None):
        return frame
    mask = frame["date"].map(lambda d: _within(d, bounds)).astype(bool)
    if keep_undated:
        mask |= frame["date"].isna()
    return frame[mask.to_numpy()].reset_index(drop=True)


def _series_columns(info: TableInfo) -> list[str]:
    """
    This function returns the code columns that identify a series (all but time).

    Args:
        info: The table's metadata.

    Returns:
        ``table``, ``statistic`` (if any) and each classification's column.
    """
    cols = ["table"]
    if info.statistic is not None:
        cols.append("statistic")
    cols += [d.column for d in info.classifications]
    return cols


def _key_columns(info: TableInfo) -> list[str]:
    """
    This function returns the columns that identify a row: the series and its period.

    Args:
        info: The table's metadata.

    Returns:
        :func:`_series_columns` plus ``period``.
    """
    return [*_series_columns(info), "period"]


def _series_key(frame: pd.DataFrame, columns: list[str]) -> pd.Series:
    """
    This function joins a frame's series columns into one text key per row.

    Args:
        frame: A tidy frame.
        columns: The series columns.

    Returns:
        The keys (codes joined by a unit separator).
    """
    text = frame[columns].astype("string").fillna("")
    return text.agg("\x1f".join, axis=1)


def _last_dates(
    info: TableInfo, stored: pd.DataFrame, *, date_periods: bool
) -> dict[str, pd.Timestamp]:
    """
    This function returns the latest stored date of each series.

    Args:
        info: The table's metadata.
        stored: The stored rows, with a ``period`` column.
        date_periods: What to do with rows that have no date though their
            period can be dated: date them by it (``True``), or return no
            dates at all, so everything is fetched again (``False``).

    Returns:
        :func:`_series_key` to the latest date, without the series that have
        none.
    """
    if stored.empty:
        return {}
    dates = pd.to_datetime(stored["date"])
    periods = stored["period"]
    known = pd.to_datetime(periods.map(_period_dates(info, periods.unique())))
    if date_periods:
        dates = dates.fillna(known)
    elif (dates.isna() & known.notna()).any():
        return {}
    dated = stored.assign(date=dates).dropna(subset=["date"])
    if dated.empty:
        return {}
    maxima = dated.groupby(_series_key(dated, _series_columns(info)))["date"].max()
    return {str(k): pd.Timestamp(v) for k, v in maxima.items()}


def _stored_table(stored: pd.DataFrame, table: str | None) -> str:
    """
    This function picks the table an incremental update is about.

    Args:
        stored: The stored rows.
        table: The table the caller named, if any.

    Returns:
        The table code.

    Raises:
        ValueError: If there is no table, or the stored rows mix tables or
            hold another table than the one named.
    """
    found = (
        sorted({str(t) for t in stored["table"].dropna()}) if not stored.empty else []
    )
    if len(found) > 1:
        msg = f"The stored data holds several tables ({', '.join(found)}); keep one per file."
        raise ValueError(msg)
    if table is not None:
        code = _table_code(table)
        if found and found[0] != code:
            msg = f"The stored data is table {found[0]}, not {code}."
            raise ValueError(msg)
        return code
    if not found:
        msg = "Name the table when there is no existing data to update."
        raise ValueError(msg)
    return found[0]


def _stored_filters(info: TableInfo, stored: pd.DataFrame) -> dict[str, list[str]]:
    """
    This function rebuilds the filters of a stored slice from the codes it holds.

    A slice fetched with filters is the cross product of the chosen codes, so
    the stored codes of each dimension give it back. A file filled by several
    calls may hold only some of the combinations: the caller drops the others.

    Args:
        info: The table's metadata.
        stored: The stored rows.

    Returns:
        Dimension id to stored codes (empty when nothing is stored).
    """
    if stored.empty:
        return {}
    filters: dict[str, list[str]] = {}
    for column in _series_columns(info)[1:]:
        dim = info.dimension(column)
        filters[dim.id] = sorted({str(c) for c in stored[column].dropna()})
    return filters


def _release_text(updated: dt.datetime | None) -> str | None:
    """
    This function spells a release time one way, to store and compare it.

    Args:
        updated: The release time (one without a zone is read as UTC), or
            ``None``.

    Returns:
        The time as ISO text, or ``None`` when it is unknown.
    """
    if updated is None:
        return None
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=dt.UTC)
    return updated.isoformat()


def _record_of(path: Path) -> Record | None:
    """
    This function reads the provenance record next to a CSV.

    Args:
        path: The CSV.

    Returns:
        The record, or ``None`` when there is none that can be read.
    """
    try:
        return read_record(path)
    except (OSError, ValueError):
        return None


def _digest(path: Path) -> str:
    r"""
    This function hashes a CSV whatever its line ends.

    Git for Windows turns ``"\n"`` into ``"\r\n"`` on a checkout, which does
    not change the data.

    Args:
        path: The CSV.

    Returns:
        The SHA-256 of its bytes with ``"\n"`` line ends.
    """
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _held(path: Path) -> dict[str, Any]:
    """
    This function returns what is recorded about a stored CSV: its release and language.

    Args:
        path: The CSV.

    Returns:
        The entries of the file's provenance record; empty without a readable
        record, or when the file is not the one the record describes.
    """
    record = _record_of(path)
    if record is None or not path.is_file() or record.data_sha256 != _digest(path):
        return {}
    return record.extra


def _record(path: Path, rows: int, entries: dict[str, Any]) -> None:
    """
    This function writes a CSV's provenance record, unless it is there already.

    A record without a ``cso_release`` entry was written by something else
    (wrapkit's ``write_record`` in a replication script, say) and is kept.

    Args:
        path: The CSV.
        rows: How many rows it has.
        entries: The release and the language to record.
    """
    record = _record_of(path)
    if record is not None and _RELEASE not in record.extra:
        _log.info("%s has a provenance record of its own, which is kept", path)
    elif _held(path) != entries:
        write_record(path, (), data_sha256=_digest(path), rows=rows, extra=entries)


def _language_of(info: TableInfo, asked: str) -> str:
    """
    This function returns the language of a table's labels.

    Args:
        info: The table's metadata.
        asked: The language asked for. The CSO answers in English when a table
            has no Irish metadata.

    Returns:
        The language the answer names, or ``asked`` when it names none.
    """
    language = (info.raw.get("extension") or {}).get("language") or {}
    return str(language.get("code") or asked)


def _check_language(path: Path, recorded: str | None, language: str) -> None:
    """
    This function refuses to update a CSV with labels in another language.

    Only the periods fetched would change language, so one series would end up
    with labels and units in two. A file without a record is not refused: from
    its labels alone, another language looks the same as a label that the CSO
    has reworded.

    Args:
        path: The CSV.
        recorded: The language recorded for it, or ``None`` when unknown.
        language: The language of the table's labels now.

    Raises:
        ValueError: If the two languages differ.
    """
    if recorded is not None and recorded != language:
        msg = (
            f"{path} was last updated with labels in the language {recorded!r}, "
            f"and this client gets them in {language!r}: an update would leave two "
            f"languages in one series. Use lang={recorded!r}, or write a new file."
        )
        raise ValueError(msg)


def _log_unheld(info: TableInfo, stored: pd.DataFrame) -> None:
    """
    This function logs how many of a table's series the stored rows lack, if any.

    Args:
        info: The table's metadata.
        stored: The stored rows, some at least.
    """
    held = _series_key(stored, _series_columns(info)).nunique()
    offered = math.prod(len(d.codes) for d in info.dimensions if d.role != "time")
    if held < offered:
        _log.info(
            "The stored rows hold %d of the %d series of table %s; name others "
            "in filters to add them",
            held,
            offered,
            info.code,
        )


def _check_columns(stored: pd.DataFrame, info: TableInfo) -> None:
    """
    This function checks that stored rows have this table's tidy columns.

    Args:
        stored: The stored rows.
        info: The table's metadata.

    Raises:
        ValueError: If a tidy column is missing.
    """
    if stored.empty:
        return
    missing = {"date", *dims_of(info), "value"} - set(stored.columns)
    if missing:
        msg = (
            f"existing data is missing column(s) of table {info.code}: "
            f"{sorted(missing)}"
        )
        raise ValueError(msg)


def _load_existing(existing: pd.DataFrame | str | Path | None) -> pd.DataFrame:
    """
    This function reads the ``existing`` argument into a frame of stored rows.

    Args:
        existing: A tidy DataFrame, a CSV path, or ``None``.

    Returns:
        The stored rows (text codes, numeric values); an empty frame with a
        ``table`` column for ``None`` and for a missing or empty file.

    Raises:
        ValueError: If a non-empty input has no ``table`` column.
    """
    like = empty_tidy(["table", "period"])
    if existing is None:
        return like
    frame = read_existing(existing, like, value_cols=["value"])
    if frame.empty:
        return like
    if "table" not in frame.columns:
        msg = "existing data has no 'table' column: was it written by cso-client?"
        raise ValueError(msg)
    return frame


def to_wide(
    frame: pd.DataFrame, info: TableInfo, *, labels: bool = True
) -> pd.DataFrame:
    """
    This function pivots a tidy frame to ``date``, ``period`` and one column per series.

    A series is one combination of the statistic and the classifications;
    only the dimensions that vary in ``frame`` name it. With ``labels`` the
    names are the categories' labels joined by ``" | "``, or their codes
    joined by ``"."`` when labels would repeat.

    Args:
        frame: A tidy frame of one table.
        info: The table's metadata.
        labels: Name the columns by labels (``True``) or codes.

    Returns:
        The wide frame, sorted by date and period.
    """
    if frame.empty:
        return pd.DataFrame(
            {
                "date": pd.Series(dtype="datetime64[ns]"),
                "period": pd.Series(dtype="string"),
            }
        )
    codes = [
        c
        for c in _series_columns(info)[1:]
        if not (frame[c] == frame[c].iloc[0]).fillna(value=False).all()
    ]
    if not codes:
        codes = _series_columns(info)[1:2] or ["table"]
    code_names = frame[codes].astype("string").fillna("").agg(".".join, axis=1)
    names = code_names
    if labels:
        label_cols = [f"{c}_label" if f"{c}_label" in frame else c for c in codes]
        label_names = (
            frame[label_cols].astype("string").fillna("").agg(" | ".join, axis=1)
        )
        pairs = pd.DataFrame(
            {"code": code_names, "label": label_names}
        ).drop_duplicates()
        if not pairs["label"].duplicated().any():
            names = label_names
    work = frame.assign(_series=names.to_numpy())
    order = list(dict.fromkeys(work["_series"]))
    wide = work.pivot_table(
        index="period", columns="_series", values="value", aggfunc="first", dropna=False
    )
    wide = wide.reindex(columns=order)
    wide.columns = [str(c) for c in wide.columns]
    wide = wide.reset_index()
    dates = work.drop_duplicates("period").set_index("period")["date"]
    wide.insert(0, "date", wide["period"].map(dates).astype("datetime64[ns]"))
    wide["period"] = wide["period"].astype("string")
    return wide.sort_values(["date", "period"], kind="stable").reset_index(drop=True)
