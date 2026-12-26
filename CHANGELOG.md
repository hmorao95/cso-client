# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.1] - 2026-12-26

### Fixed

- A `start` after `end`, such as two exchanged dates, raises a `ValueError`
  before any request is sent. `data()` returned an empty table, and `to_csv()`,
  `to_excel()`, `to_parquet()` and their commands replaced an existing file with
  one that held only the header, without a warning (since 0.1.0). `start` is
  compared with the last day of the period that `end` names, so
  `start="2025-03", end="2025"` still works. Other bounds that select no
  published period, such as a `start` after the last one, still give an empty
  table, and a file written with them still holds only the header. **A file
  written with exchanged dates holds only the header: fetch it again.**
- `--filters` with the same name twice, such as `"Sex=1;Sex=2"`, is an error. It
  kept the last one without a message, so the output lacked what was asked for
  first; with another case, `"Sex=1;sex=2"`, the output was empty. Give several
  codes as `"Sex=1,2"`. Output made with a repeated name lacks codes that were
  asked for: run the command again. In a dict, `"{Sex: 1, Sex: 2}"`, two equal
  names cannot be seen, and the last one counts.

## [0.4.0] - 2026-12-26

### Fixed

- `update_csv(path)` no longer calls a file up to date because of the time it
  was last modified. Since 0.1.0 a CSV checked out from Git, copied by a tool
  that sets a new time, extended with another series or written by
  `to_csv(end=...)` after a release was reported as current without the
  periods and revisions it lacked. The release a file holds is now kept next to
  it, in `<path>.provenance.json`, with a hash of the file; without a matching
  record the table is fetched.
- `data()`, the exports and `update_csv()` work on daily tables with a long
  span. The code of every period travelled in the address of the request, so
  `data("NGSD01", start="2020")` was refused (HTTP 414) and reported as "a bot
  challenge, a block or maintenance". When the service refuses an address as too
  long (HTTP 413 or 414), the same request is now sent as a POST; requests that
  it answers are sent as before. If it refuses the POST for its length too, a
  `CSOHTTPError` says so.
- `update_csv(path)` and `new_observations(path)` without `filters` no longer
  add series nobody asked for. When a file held two slices (say the index for
  all items and the inflation rate for food), they also fetched the other
  combinations of those codes (since 0.1.0), and `update_csv` stored only their
  last two years. Now only the series in the file are updated, and at log level
  `INFO` each fetch says how many of the table's series the file holds.
- `update_csv()` refuses, with a `ValueError`, to update a file in the other
  language than the one recorded for it. For a table whose dimension names are
  the same in both, a client with `lang="ga"` used to put Irish labels and units
  on the last two years of a series and leave the English ones on the rest.
- `update_csv()` keeps every series in date order. The file was sorted by the
  labels before the period, so after the CSO reworded a label, or an update in
  the other language, the last two years could come before the older ones. It is
  now sorted by the codes and the period, which leaves other files as they are.
- `update_csv()` replaces a whole projection when the CSO publishes a new one.
  The look-back was counted from the last stored date: in a table that ran to
  2057, only the values from 2055 on would be compared, and the file would mix
  the old projection with the end of the new one. It is now counted from today
  when the last stored date lies in the future.
- A table released before ten in the morning has its release time again. The
  service writes such an hour with one digit (`2026-09-08T9:48:15.267Z`), which
  could not be read: `updated` was empty, `recent_tables()` listed the table
  last instead of in order, and `update_csv()` downloaded it on every run.
- The command line passes text on as typed. `cso search "births, deaths"`
  searched for `('births', 'deaths')`, `--start 2024.10` began in January
  instead of October, and a file name such as `2024` was refused.
- Command output redirected to a file on Windows no longer has a blank line
  after every row, and on every system the extra one at the end is gone.

**Stored CSVs:**

- Files written so far have no release record, so the next `update_csv()`
  fetches each of them once, adds what is missing and writes the record. If you
  keep the CSV in Git, commit the record with it; without it every fresh
  checkout costs one more request.
- A file updated with both `lang="en"` and `lang="ga"`, or after the CSO
  reworded a label, may hold two labels for one code and have its rows out of
  date order. The figures are right. `update_csv(path, force=True,
  lookback_days=40000)`, run once with the language you want, corrects both.
- A file that was filled by calls with different `filters` and then updated
  without any may hold series that begin about two years before that update.
  Fetching them again with `filters` does not complete them, because they count
  as stored. Delete their rows if you do not want them. To complete them, run
  `update_csv(path, force=True, lookback_days=40000)` once, which fetches the
  whole history (over a hundred years) of every series in the file.
- A file with projections that was updated after the CSO published new ones may
  mix the two. The next `update_csv()` replaces everything from two years ago
  on; for a projection with an earlier base year, use the same call with
  `lookback_days=40000`.

### Changed

- `update_csv()` writes a second file, `<path>.provenance.json`, next to the
  CSV (see above). A provenance record that something else wrote there is left
  as it is, and the CSV is then fetched at every update.
- `uv.lock` moves to wrapkit 0.11.8. The requirement stays
  `wrapkit>=0.11,<0.12`.

## [0.3.0] - 2026-12-24

### Fixed

- Quarters spelled with five digits (`20253`, used by many quarterly tables,
  the Labour Force Survey among them), days such as `2010M01D01` and months
  such as `2022M1` now have a `date`. It used to be empty, so `data()` with
  `start` or `end` returned no rows for those tables, without an error, and
  `new_observations()` returned every stored row as new. `period_date()` takes
  the table's frequency as an optional second argument, because five digits
  mean a quarter only in a quarterly table: `period_date("20253", "Q1")`.
- `data()` and the export methods no longer leave out periods silently when
  `start` or `end` is given and a time code has no known date. They raise a
  `ValueError` when that is so for every period, and otherwise give a
  `UserWarning` that names the periods left out (such as `2022W53` in some
  weekly tables).
- `update_csv()` and `new_observations()` find new periods whose time code has
  no known date; they used to miss them in a table whose other periods have one.

**Stored CSVs:** in files of the tables above, the rows written so far have an
empty `date`. The next `update_csv()` that fetches the table fetches it in
full, fills the dates in and reports those rows as revised once. That happens
at the table's next release, or at once with `force=True` (CLI `--force`).

### Changed

- `update_csv()` runs on wrapkit's shared update, `update_frame`, instead of
  chaining `select_new`, `upsert` and `write_frame` itself. What it adds,
  keeps and returns is unchanged, and so are the release-time check, the
  look-back window and the file's bytes (sorted by the table's dimensions and
  date, `\n` line endings). A stored file with other columns now raises
  `wrapkit.incremental.SchemaChangeError` and is left as it is; it used to be
  rewritten without the extra columns.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). Every answer the client
  receives is now recorded with its time and hashes, and the client can record
  and replay snapshots; files written through `wrapkit.io.write_frame` are now
  the same bytes on every run and OS (CSV with `\n` line endings).

## [0.2.0] - 2026-12-18

### Changed

- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method"
  or "This function".
- The data and metadata calls' budget is declared as a named entry of
  wrapkit 0.9's `rate_limits` table (`"cube"`, chosen with
  `_send(throttle="cube")`) instead of a throttle built in the constructor.
  Its limit, its throttle key (`ws.cso.ie/cube`, shared by every client in
  the process) and the caller's `requests_per_second` applying to it only
  when slower are unchanged; the throttle is now built on the first data or
  metadata call.
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `CSOClient` is built on wrapkit's `BaseClient`, and the package requires
  wrapkit 0.7 (`wrapkit>=0.7,<0.8`). The base class now provides the session
  handling (`close`, `with`), the User-Agent, the timeout, the retries, the
  on-disk cache and the throttle of the search and collection calls.
  Requests, results, errors and log lines are unchanged, except that:
  - `repr(client)` shows the timeout and language
    (`CSOClient(timeout=120.0, lang='en')`);
  - the User-Agent carries the installed distribution's version;
  - a transport error (`requests.ConnectionError`, ...) is raised without
    the original exception chained to it;
  - cache files hold the whole answer and are named after the URL and query,
    so answers cached by an earlier version are fetched again once. A cache
    hit is logged with its request line at DEBUG, as a request is.
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- The documentation is published to GitHub Pages, at
  <https://hmorao95.github.io/cso-client/>: the Docs workflow deploys the site
  on pushes to `main` instead of keeping it as a run artifact.
- Every pre-commit hook is pinned to a commit SHA, and new hooks check
  `pyproject.toml` (validate-pyproject), keep `uv.lock` in step (uv-lock) and
  check the workflows (zizmor, actionlint, check-github-workflows). Git
  normalises line endings to LF (`.gitattributes`); an `.editorconfig` and a
  pull request template were added. `CLAUDE.md` now only points to
  `AGENTS.md`, which gained guidance on writing for readers and on code review.
- Code moved to the standard wrapper layout (`cli.py`, `client.py`,
  `exceptions.py`, `models.py`, `jsonstat.py`, `periods.py`): the Fire CLI
  (`CSOCLI`, `main`, `cli`) moved from `__main__.py` to `cli.py`, and
  `__version__` from `_version.py` (removed) to `__init__.py`; the console
  script now targets `cso.cli:cli`. Public imports from `cso` are unchanged.

### Security

- The workflows check out the repository without keeping the GitHub token in
  the Git configuration (`persist-credentials: false`), and Dependabot waits
  seven days after a release before proposing it.

## [0.1.0] - 2026-12-11

### Added

- `CSOClient`, a typed wrapper over the CSO Ireland PxStat JSON-RPC API
  (`https://ws.cso.ie/public/api.jsonrpc`, sent as GET), in English or Irish
  (`lang="en"` or `"ga"`), usable as a context manager.
- `search()` and `search_frame()`: full-text table search
  (`Navigation_API.Search`).
- `recent_tables()` and `recent_frame()`: tables released or revised since a
  date (`ReadCollection`; seven days by default).
- `metadata()` (`TableInfo`: dimensions, categories, units, release time,
  notes, copyright, RESTful links) and `dimensions()` (every category as a
  DataFrame).
- `data()`: a whole table, or a slice filtered on the server by dimension and
  category (codes or labels, checked against the metadata), with `start` /
  `end` bounds and `last` N periods; the tidy shape with codes and labels
  (`date`, `table`, `statistic`, `statistic_label`, one code and label column
  per dimension, `period`, `value`, `unit`), `wide=True` (labels or codes as
  column names) and `as_polars=True`. `dataset_raw()` returns the decoded
  JSON-stat; `call()` any JSON-RPC method.
- `period_date()`: PxStat time codes (`2025`, `2025-2026`, `2026H1`,
  `2026Q3`, `202610`, `2026W49`, `20261211`) to dates.
- `to_csv()`, `to_excel()` and `to_parquet()`, written through
  `wrapkit.io.write_frame`.
- `update_csv()` (incremental: skips the download when the table was not
  released since the file was written; revision look-back) and
  `new_observations()`.
- Optional on-disk cache (off by default; six hours), retries with long
  backoff, and two throttles: one data or metadata request every 20 s
  (`CUBE_RATE_LIMIT`, under PxStat's default of 10 per 180 s) and one other
  request per second (`RATE_LIMIT`).
- `CSOError`, `CSOHTTPError`, `CSOThrottledError`, `CSORPCError`,
  `TableNotFoundError` and `BlockedError` (a web page instead of data).
- The `cso` command line (python-fire): `search`, `recent`, `metadata`,
  `dimensions`, `data`, `to-csv`, `to-excel`, `to-parquet`, `update-csv`,
  `new-observations`, with `--lang`, `--log-level`, `--log-file`,
  `--requests-per-second`, `--cache-dir` and `--no-cache`; UTF-8 output when
  piped on Windows.
- Network-free test suite on trimmed recorded answers, one optional live
  smoke test, Sphinx docs, CI, docs and release-triggered publish workflows.

[Unreleased]: https://github.com/hmorao95/cso-client/compare/v0.4.1...HEAD
[0.4.1]: https://github.com/hmorao95/cso-client/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/hmorao95/cso-client/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hmorao95/cso-client/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/cso-client/compare/1be14b5528c5...v0.2.0
[0.1.0]: https://github.com/hmorao95/cso-client/tree/1be14b5528c5
