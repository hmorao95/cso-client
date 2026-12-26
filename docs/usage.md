# Usage

## Getting started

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
