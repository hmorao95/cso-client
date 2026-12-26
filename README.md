# cso-client
*This project is independent and not affiliated with or endorsed by the Central Statistics Office Ireland (CSO).*
*It was built to make research data extraction from the Central Statistics Office Ireland (CSO) less burdensome and more reproducible: every request is rate-limited, logged and recorded with its provenance.*

[![Tests](https://github.com/hmorao95/cso-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/cso-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/cso-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/cso-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/cso-client.svg)](https://pypi.org/project/cso-client/)
[![Downloads](https://static.pepy.tech/badge/cso-client/month)](https://pepy.tech/projects/cso-client)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/cso-client)](https://github.com/hmorao95/cso-client/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

A typed Python wrapper around the PxStat API of the Central Statistics Office
(CSO) Ireland, the service behind [data.cso.ie](https://data.cso.ie/).

The CSO publishes every table of its statistical database (prices, labour
market, national accounts, population, transport, tourism and many more)
through PxStat, which serves them as JSON-stat 2.0. This wrapper:

- Finds tables by keyword (`search`) and lists the tables released since a
  date (`recent_tables`).
- Reads a table's metadata (`metadata`: dimensions, categories, units, last
  release) and lists every category code (`dimensions`).
- Fetches a table or a **slice of it, filtered on the server**
  (`data(table, filters)`), by dimension and category codes or labels, with
  `start` / `end` bounds or the `last` N periods.
- Returns the tidy long shape shared with the author's other API wrappers,
  with codes *and* labels, or a wide frame with one column per series.
- Turns PxStat time codes (`2025`, `2025-2026`, `2026Q3`, `202610`,
  `2026W49`) into dates.
- Exports to CSV, Excel or Parquet, and updates a CSV incrementally, skipping
  the download when the file holds the table's current release and picking up
  CSO revisions when it does not.
- Keeps under PxStat's request throttle, retries transient failures and can
  cache answers on disk (off by default).
- English or Irish labels (`lang="en"` or `"ga"`).
- Is fully typed (strict `mypy` and `ty`, PEP 561 `py.typed`).

No API key required; the data is open (CC BY 4.0).

## Installation

Python 3.12 or newer is required.

```bash
uv add cso-client
# or
pip install cso-client
```

Try it: find the CPI tables, then the last year of annual inflation.

```bash
cso search consumer price index
cso data CPM01 --filters "statistic=CPM01C07;commodity_group=-" --last 12
```

## Usage

```python
from cso import CSOClient

# Use as a context manager so the HTTP session is closed for you.
with CSOClient() as client:
    # Find tables; or list those released since a date.
    client.search_frame("consumer price index")
    client.recent_frame(since="2026-12-01")

    # What a table holds: dimensions, categories, units, last release.
    info = client.metadata("CPM01")
    info.label, info.frequency, info.updated, info.periods[-1]
    client.dimensions("CPM01")  # every code and label, one row each

    # A slice in the tidy shape: annual CPI inflation, all items and food.
    client.data(
        "CPM01",
        {"statistic": "CPM01C07", "Commodity Group": ["All items", "01"]},
        start="2020",
    )

    # The last 12 months, one column per series.
    client.data("CPM01", {"statistic": "CPM01C07"}, last=12, wide=True)

    # A whole (small) table in one request.
    client.data("MSA03")

    # One-liners to files.
    client.to_csv("cpi.csv", "CPM01", {"statistic": "CPM01C07"})
    client.to_excel("cpi.xlsx", "CPM01", {"statistic": "CPM01C07"}, wide=True)
    client.to_parquet("services.parquet", "MSA03")
```

What the options mean:

- `table` is the table (matrix) code, such as `CPM01`. The search, the
  recent-tables list and the web pages of data.cso.ie show it.
- `filters` maps a dimension to the categories to keep. Name a dimension by
  its id (`C01779V03424`), its label (`Commodity Group`), its tidy column
  (`commodity_group`), `statistic` or `time`, ignoring case; name a category
  by its code (`01`, `-`) or its label (`All items`). A category is one value
  or a list; a text with commas that is no code or label itself is split.
  Unknown dimensions or categories raise a `ValueError` that lists the codes.
- `start` and `end` keep the periods between them: `start="2020"`,
  `end="2024-Q2"`, `end="2024-06-15"`. A period (year, quarter, month) covers
  all of it, so `end="2024"` keeps all of 2024; a full date is inclusive.
  A `start` after the period that `end` names raises a `ValueError`.
  Periods whose time code has no known date (see [Time codes](#time-codes))
  cannot be compared with a bound: they are left out with a `UserWarning` that
  names them, and if the table has no other periods a `ValueError` is raised.
- `last` keeps the latest N periods (after `start` and `end`).
- `lang` selects the language of labels and metadata, `"en"` (default) or
  `"ga"`; tables without Irish metadata come in English.

### Requests per call

`data(table)` without filters or bounds fetches the whole table in one
request. With filters, bounds or `last`, the client first reads the table's
metadata (one request) to check the filters and turn the bounds into time
codes, then fetches only that slice: the CSO filters on the server, so a
slice of a large table stays small. Because of the throttle (below), the
second request waits about 20 seconds. A selection with so many codes that the
service refuses the address as too long (a daily table over several years) is
sent again as a POST.

## Tidy output

`data()` returns one row per cell of the table:

| Column | Content |
|---|---|
| `date` | `datetime64[ns]`: the first day of the period (see below); `NaT` for a time code of unknown shape |
| `table` | The table code (string) |
| `statistic`, `statistic_label` | The statistic's code (`CPM01C07`) and label (`Percentage Change over 12 months for Consumer Price Index`) |
| `<dimension>`, `<dimension>_label` | One code and one label column per other dimension, named after the dimension's label in snake case (`commodity_group`, `commodity_group_label`; `sex`, `sex_label`) |
| `period` | The raw PxStat time code (`202512`), so nothing is lost |
| `value` | `float64`; `NaN` where the CSO has no figure |
| `unit` | The statistic's unit (`%`, `€`, `Base Dec 2023=100`) |

Rows are sorted by the code columns, then the period's code as text, so each
series' rows are together and in time order (except in tables whose months have
no leading zero, where `2022M10` comes before `2022M2`: sort those by `date`). `client.dimensions(table)` shows which column each
dimension becomes. `as_polars=True` returns a `polars.DataFrame` (install the
`polars` extra: `pip install "cso-client[polars]"`).

`wide=True` gives `date`, `period` and one column per series (a combination of
statistic and categories). Only the dimensions that vary name the columns: by
their labels joined with `" | "` (`labels=True`, the default), or by their
codes joined with `"."` (`labels=False`, or when labels would repeat).

### Time codes

PxStat names the time dimension `TLIST(<frequency>)` and spells periods
compactly. `cso.period_date(code)` gives the date the tidy frame uses:

| Dimension | Code | `date` |
|---|---|---|
| `TLIST(A1)` | `2025` | 2025-01-01 |
| `TLIST(A1)` | `2025-2026` (academic or financial year) | 2025-01-01 |
| `TLIST(Q1)` | `2026Q3` or `20263` | 2026-07-01 |
| `TLIST(M1)` | `202610` or `2026M10` | 2026-10-01 |
| `TLIST(W1)` | `2026W49` (ISO week) | 2026-11-30 (its Monday) |
| `TLIST(D1)` | `2010M01D01` or `20100101` | 2010-01-01 |

Half-years (`2026H1`) are read too. A five-digit code such as `20263` is a
quarter only in a quarterly table, so on its own it needs the frequency:
`cso.period_date("20263", "Q1")`. Any other code keeps `date` empty and stays
in `period`; that includes a week 53 of a year that has 52 ISO weeks
(`2022W53`), which a few weekly tables use.

## Incremental updates

`update_csv()` keeps a tidy CSV of one table current. The first run writes the
slice asked for. Later runs read the table's metadata first: if the file
already holds the table's current release, they stop there (one request).
Otherwise they re-check, per series, the periods from `lookback_days` (730, two
years, by default) before the last stored date (or before today, for
projections of later years), append new periods and overwrite values the CSO
has revised. Older history is kept as stored. Without `filters`, only the
series the file already holds are updated; a series that `filters` name and the
file lacks is added in full. So a category that the CSO adds to a table later
does not enter the file until you name it in `filters`; at log level `INFO`,
each fetch says how many of the table's series the file holds. If nothing
changed, the file is not touched. The update is wrapkit's `update_frame`: the
file is sorted by the table's codes and period and has the same bytes on
every run, and a stored file with other columns raises
`wrapkit.incremental.SchemaChangeError` instead of being rewritten.

```python
client = CSOClient()
client.update_csv("cpi.csv", "CPM01", {"statistic": "CPM01C07"})  # first run
changed = client.update_csv("cpi.csv")  # later: the rows added or revised
client.update_csv("cpi.csv", force=True)  # fetch even if not re-released
```

Which release a file holds, and the language of its labels, is written next to
it, in `cpi.csv.provenance.json` (wrapkit's provenance record), with a hash of
the file. Keep the two files together, in Git as well; line ends that Git
changes on a checkout make no difference. A CSV without that record (written by
version 0.3.0 or earlier, or by `to_csv()`), or changed since it was recorded,
is fetched at the next update and recorded then. The time the file was last
modified plays no part, because a Git checkout or a copy resets it. A
provenance record that you wrote yourself is left as it is, and the file is
then fetched at every update. A call with `filters` always fetches the slice it
names.

Use the same `lang` on every run. An update in the other language would leave
two languages in one series, so it raises `ValueError`; only a file without a
record cannot be checked for this. Labels that the CSO rewords change in the
periods re-checked and stay as they were in the older ones. To give every row
the present labels, run `update_csv("cpi.csv", force=True, lookback_days=40000)`.

Files of tables with five-digit quarters, days such as `2010M01D01` or months
such as `2022M1`, written by version 0.2.0 or earlier, have an empty `date` in
those rows. The next update fills them in, and counts those rows as revised
once.

`new_observations(existing)` returns only the rows newer than each series'
last period in `existing` (a tidy DataFrame or a CSV written by this
library), without looking for revisions.

To see what changed across the whole database, `recent_tables(since)` lists
the tables released or revised since a date, with their release times.

## Cache

There is no cache by default: every call asks the service, so you always get
the CSO's current data. To keep answers on disk for six hours
(`cache_ttl=6 * 3600`), pass a folder with `cache_dir="..."` (CLI
`--cache-dir`), or `cache_dir=wrapkit.cache.DEFAULT_CACHE_DIR` for
`~/.cache/cso`. Only answers that found something are stored, unaltered.

## Request limits

The CSO publishes no request limit. PxStat, the open-source software behind
the API, throttles anonymous callers by IP address and User-Agent: its shipped
configuration allows **10 data or metadata requests per 180 seconds**
(`throttle.nonSubscribedCallLimit` and `nonSubscribedWindowSeconds` in
[`init-db-pxstat.sql`](https://github.com/CSOIreland/PxStat/blob/master/server/build/PxStat/init-db-pxstat.sql),
read 11 December 2026) and answers HTTP 429 beyond it. The CSO's own setting is
not published. This client therefore sends at most **one data or metadata
request every 20 seconds** (`cso.client.CUBE_RATE_LIMIT`) and, for the search
and the recent-tables list, which PxStat does not throttle, at most one
request per second (`cso.client.RATE_LIMIT`, no published limit). Every
request waits its turn, retries included; cache hits do not. All clients in
one Python process share the budget; separate processes are not coordinated.

Failed requests (HTTP 429 and 5xx, dropped connections) are retried up to
three times with long pauses (20 s, then 40 s, then 80 s), since the throttle
window is three minutes; a numeric `Retry-After` is waited out in full, up to
two minutes. If the CSO still refuses, `cso.CSOThrottledError` is raised:
wait a few minutes. A web page instead of data (a bot challenge, a block or a
maintenance page) raises `cso.BlockedError`; the client does not try to get
past it.

To go slower, pass a lower rate; asking for more than one request per second
raises `wrapkit.http.RateLimitError` (a `ValueError`), and `None` or `0`
means the default:

```python
CSOClient(requests_per_second=0.02)  # one request every 50 s
```

## Command line

The CLI is generated from the library with
[python-fire](https://github.com/google/python-fire). Run `cso --help` to see
every subcommand (`python -m cso` works too; inside a uv project, prefix with
`uv run`).

```bash
# Find tables; list those released since a date
cso search consumer price index
cso recent --since 2026-12-01

# Metadata, and every category code
cso metadata CPM01
cso dimensions CPM01

# Observations to stdout as CSV: filters, bounds, last N periods, wide
cso data CPM01 --filters "statistic=CPM01C07;commodity_group=-,01" --start 2024
cso data CPM01 --filters "{statistic: CPM01C07, commodity_group: [01]}" --last 12 --wide
cso data MSA03 --wide --codes

# Files (path first, then the table)
cso to-csv cpi.csv CPM01 --filters "statistic=CPM01C07"
cso to-excel cpi.xlsx CPM01 --filters "statistic=CPM01C07" --wide
cso to-parquet services.parquet MSA03

# Incremental updates
cso update-csv cpi.csv CPM01 --filters "statistic=CPM01C07"
cso update-csv cpi.csv
cso new-observations cpi.csv

# Irish labels, progress on stderr and a full debug log
cso --lang ga metadata CPM01 --log-level info --log-file cso.log
```

`--filters` takes `"dimension=code1,code2;other=code"` or a dict; naming a
dimension twice in the text is an error. An unknown table, a service error or an
invalid argument prints a one-line `Error: ...` message and exits with status 1;
the traceback goes to the log. Output piped or redirected on Windows is written
as UTF-8.

## Logging

The library logs to the `cso` logger and stays silent until you attach a
handler: each request (its method and parameters, HTTP status and time) and
cache hits at `DEBUG`, one summary per fetch, export or update at `INFO`.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("cso").setLevel(logging.INFO)
```

## Errors

Every package error derives from `cso.CSOError`. An unknown table raises
`cso.TableNotFoundError` (with the code in `.table`); a JSON-RPC error
`cso.CSORPCError` (with `.method`, `.code` and `.message`); any other refused
request `cso.CSOHTTPError` (with `status_code`, `url` and the body's text in
`detail`), and `cso.CSOThrottledError` when the throttle refuses it.
A selection the service finds too long (HTTP 413 or 414) is a `CSOHTTPError`
too. `cso.BlockedError` means a web page came back instead of data. Unknown
dimensions, categories or bounds raise `ValueError`.

## Documentation

A Sphinx site (installation, usage guide, API reference, glossary and
changelog) lives in `docs/`. Build it with
`uv run --group docs sphinx-build docs docs/_build/html`, then open
`docs/_build/html/index.html`. CI builds it on every push and pull request,
with warnings as errors and publishes it to
<https://hmorao95.github.io/cso-client/> from `main`.

## Development

See AGENTS.md for the conventions and the full quality gate, which CI runs on
every push and pull request:

```bash
uv sync                                                 # .venv with the dev + typing groups
uv run ruff check .                                     # lint
uv run ruff format --check .                            # formatting
uv run codespell src tests docs README.md CHANGELOG.md  # spelling
uv run deptry src                                       # dependency hygiene
uv run interrogate -c pyproject.toml src tests          # docstring coverage >= 95%
uv run mypy                                             # strict type checking
uv run ty check                                         # second type checker
uv run pytest                                           # tests + coverage >= 95%
uv run --group docs sphinx-build -W -b html docs docs/_build/html  # docs site
```

The tests never touch the network: they stub HTTP with
[`responses`](https://github.com/getsentry/responses) and serve small, trimmed
answers recorded from the service (`tests/fixtures`, see its `NOTICE.md`). One
smoke test calls the live API; it is deselected by default
(`uv run pytest -m live --no-cov`).

In a clone, `uv sync` uses Python 3.12, set in `.python-version`.

## Citation

If you use this package, please cite it (see CITATION.cff):

> Morão, H. (2026). *cso-client* (version 0.4.0). https://github.com/hmorao95/cso-client

Please also credit the underlying data source, the Central Statistics Office.

## Data and terms

The MIT License covers this code only, not the data. The data come from the
Central Statistics Office (CSO), Ireland. Its copyright and reuse policy
(<https://www.cso.ie/en/aboutus/whoweare/copyrightpolicy/>, read 11 December
2026) states that its statistical information is free of charge and licensed
under [Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/)
(CC BY 4.0): you may copy, redistribute and adapt it, including commercially,
provided you credit the source and indicate changes. The CSO logo may not be
used for commercial purposes or to spread misinformation. Material marked
otherwise is excluded: some tables are published by the CSO for other bodies
(PxStat names the holder in each table's `copyright`, shown in
`TableInfo.copyright`), so credit that body where it is not the CSO.

For example: "Source: Central Statistics Office, Ireland (CSO), table CPM01,
CC BY 4.0". The package ships no data; the test fixtures are a few trimmed
answers of the service (CSO tables, with the statistician's contact details
replaced), kept for the tests and left out of the published package. Not
affiliated with or endorsed by the CSO.
