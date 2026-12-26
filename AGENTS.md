# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`cso-client` (import name `cso`, command `cso`) is a small, typed Python
wrapper around the PxStat API of the Central Statistics Office (CSO) Ireland
(`https://ws.cso.ie/public/api.jsonrpc`; PxStat is documented at
<https://github.com/CSOIreland/PxStat/wiki>). It searches tables, lists recent
releases, reads metadata and fetches tables or server-side slices of them as
JSON-stat 2.0, and returns typed models and the tidy long DataFrame shared
with the author's other wrappers (codes and labels), a wide pivot,
CSV/Excel/Parquet export, incremental updates, an opt-in on-disk cache and a
python-fire CLI.

Layout:

- `src/cso/`: the package.
  - `client.py`: `CSOClient`, the whole HTTP and data layer (the JSON-RPC
    choke point `call`, filters, bounds, wide pivot, incremental helpers),
    built on wrapkit's `BaseClient`, which owns the session (`close`,
    `with`), the User-Agent, the base URL, the timeout, the retries, the
    disk cache and both throttles (the data calls' declared in
    `rate_limits`).
  - `jsonstat.py`: JSON-stat 2.0 dataset to the tidy frame (`to_tidy`,
    `dims_of`, `values_of`).
  - `models.py`: frozen dataclasses `TableInfo`, `Dimension`, `SearchResult`,
    `RecentTable`, and the tidy column naming.
  - `periods.py`: PxStat time codes to dates (`period_date`, `frequency_of`).
  - `exceptions.py`: `CSOError` and its subclasses.
  - `cli.py`: the Fire CLI (`CSOCLI`; `main`, which returns the command's
    value for callers and tests; `cli`, the console-script entry point
    (`cso.cli:cli`), which returns `None` so a successful command exits 0 and
    switches redirected stdout/stderr to UTF-8).
  - `__main__.py`: only runs `cli()`, for `python -m cso`.
  - `__init__.py`: re-exports the public API and defines `__version__`;
    `py.typed` marks the package typed.
- `tests/`: network-mocked pytest suite; `tests/fixtures/` holds trimmed real
  answers recorded on 2026-12-11 (see its `NOTICE.md`). `test_live.py` is the
  one optional live smoke test (marker `live`, deselected by default).
- `docs/`: the Sphinx site (built in CI, published to GitHub Pages).
- `examples/`: runnable examples (they call the live service).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
from PyPI (`wrapkit>=0.11,<0.12` in `pyproject.toml`): the client base class
(`wrapkit.client.BaseClient`), the package logger and
CLI logging, the CLI runner (`wrapkit.cli.run`) with `as_text`,
`literal_keeping_codes` and `set_parse_fns`, the disk cache, retries, the
throttle and the User-Agent, the tidy shape's column order/dtypes/sort,
period bounds (`period_start`/`period_end`), polars conversion, the
incremental helpers (`read_existing`, and `update_frame` for `update_csv`)
and every file write (`wrapkit.io.write_frame`; write files only through it).
Fix shared bugs there, release it to PyPI, then raise the bound here. These stay here: the
JSON-RPC request building, JSON-stat parsing (PxStat is not SDMX, so
`wrapkit.sdmx` does not apply), PxStat time codes, filter resolution and the
wide naming.

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

`.python-version` pins the local environment to Python 3.12, the minimum
supported version. CI sets `UV_PYTHON` for each job (3.12 for the checks,
3.12 and 3.13 for the tests). Keep that variable.

On Windows, deep checkout paths break mypy and deptry ("filename too long"):
run `git config core.longpaths true`, and if needed point uv at a short
environment path with `UV_PROJECT_ENVIRONMENT`.

Run anything through `uv run`:

```bash
uv run cso search consumer price index
uv run python -m cso --help
```

The service is public: no API key or other secret is needed, for live use or
for the tests.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html   # docs build, warnings are errors
uv lock --check
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`) and deselects the live test (`-m 'not live'` in
`addopts`; run it with `uv run pytest -m live --no-cov`, three requests,
about 20 s). The docs build runs in its own workflow
(`.github/workflows/docs.yml`). `docs/usage.md` mirrors the README from "Usage"
to "Errors": keep them in step when a feature changes.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides ruff, codespell,
mypy, ty and the whitespace checks, they validate `pyproject.toml`
(validate-pyproject), keep `uv.lock` in step with it (uv-lock), and check the
workflows with zizmor, actionlint and check-github-workflows. Every hook is
pinned to a commit SHA; the ruff and codespell hooks match the versions in
`uv.lock`.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

## The API, as found

Checked live on 11 December 2026 with 18 small, spaced probe requests and 6
more for the smoke runs (an earlier
probe of the RESTful `ReadDataset/CPM01/JSON-stat/2.0/en` gave 200, 344 kB),
and by reading the PxStat source on GitHub (`CSOIreland/PxStat`, MIT).

### Limits and terms

- **No published limit.** Neither the PxStat wiki, the CSO's PxStat user
  guide nor its copyright page names one.
- **PxStat's own throttle** (`Throttle_BSO.IsThrottled`, applied in
  `Cube_BSO_ReadDataset` and `Cube_BSO_ReadMetadata`, not to the search or
  the collection): an anonymous caller, keyed by User-Agent plus IP address,
  gets `throttle.nonSubscribedCallLimit` = 10 requests per
  `nonSubscribedWindowSeconds` = 180 in the shipped configuration
  (`server/build/PxStat/init-db-pxstat.sql`); a caller with a valid
  `SubscriberKey` header gets 30 per 60 s. Beyond it: HTTP 429 with the
  label `error.throttled`. Answers already in the server's memcache are
  served before the check and do not count. The CSO's production values are
  not published, so the shipped ones are assumed.
- `CUBE_RATE_LIMIT = RateLimit(per_minute=3)` (one request every 20 s, 9 per
  180 s) with throttle key `ws.cso.ie/cube` for `ReadDataset` and
  `ReadMetadata`; `RATE_LIMIT` (one per second, no published limit) with key
  `ws.cso.ie` for the rest. Keep every request behind its throttle, and keep
  `CUBE_RATE_LIMIT` at or below PxStat's anonymous limit: never speed it up.
  429 was not hit while probing.
- No bot challenge or CDN was seen (`Server: n/a`, no Cloudflare headers).
  `BlockedError` is raised for any HTML body; never add code that tries to
  pass a challenge.
- `robots.txt` on `ws.cso.ie`: 404 (none).
- **Terms:** the CSO's copyright and reuse policy
  (<https://www.cso.ie/en/aboutus/whoweare/copyrightpolicy/>) licenses its
  statistical information under CC BY 4.0, free of charge; attribution
  required; the CSO logo is excluded; material "otherwise noted" is excluded.
  Some tables are hosted for other bodies (`extension.copyright`, e.g. SUSI
  for `SUS19`, DES for `EDA70`): credit that holder.

### Transport: JSON-RPC over GET (and why)

- Endpoint `https://ws.cso.ie/public/api.jsonrpc`. A GET with the JSON-RPC
  object URL-encoded in `?data=` is answered as a POST of the same body is
  (verified: 200, `application/json`, the same values for the same slice). The client uses GET, so
  `BaseClient._send` (wrapkit's retries and throttle) and the disk cache
  apply as for any REST API.
- A GET of 47,371 characters (the days of `NGSD01` since 2020) got HTTP 414
  with a web page (25 December 2026); the longest address the service takes is
  not known. `call` therefore sends a GET first and, after HTTP 413 or 414, the
  same body as a POST; an address of a length already refused
  (`_REFUSED_LENGTH`, lowered in the client by each refusal) is not tried
  again. A POST has been checked live on a small slice only, so do not send as
  a POST what a GET can fetch. Never answer any other refusal, such as 403,
  with a POST.
- Chosen over the RESTful URLs (`https://ws.cso.ie/public/api.restful/
  PxStat.Data.Cube_API.ReadDataset/{table}/{format}/{version}/{lang}`)
  because only JSON-RPC (a) filters a table on the server, by dimension and
  category (`CPM01` whole: 344 kB; a 1-statistic, 3-month, 1-group slice:
  1.3 kB), and (b) offers the full-text search
  (`Navigation_API.Search`, whose RESTful form takes only theme, subject
  and product codes, no search words). The RESTful links of each table are
  kept in `TableInfo.links` / `href`.
- Answers are gzip-encoded, UTF-8, `Cache-Control: no-cache`; the envelope is
  `{"jsonrpc": "2.0", "result": ..., "id": "1"}` (the id comes back as a
  string).

### Methods

- **`PxStat.Data.Cube_API.ReadDataset`**: params are a JSON-stat query:
  `{"class": "query", "id": [dim ids], "dimension": {dim: {"category":
  {"index": [codes]}}}, "extension": {"matrix": "CPM01", "language":
  {"code": "en"}, "format": {"type": "JSON-stat", "version": "2.0"}},
  "version": "2.0"}`. A dimension left out is kept whole; `"id": []` and
  `"dimension": {}` give the whole table (verified on `MSA03`, 240 cells).
  The result is a JSON-stat 2.0 `dataset`: `id`, `size`, `dimension`
  (category `index` and `label`; the statistic also has `unit` with `label`,
  `decimals`, `position`), `role` (`metric: ["STATISTIC"]`, `time:
  ["TLIST(M1)"]`), `value` (dense list, `null` for missing: 110 of 240 in
  `MSA03`), `updated` (`2026-01-15T11:00:00.000Z`; an hour before ten has one
  digit, as in `2026-09-08T9:48:15.267Z` for `CVS44`), `note` (BBCode
  `[url=...]`, `[b]`), `href` (the PX link), `link.alternate` (CSV 1.0,
  JSON-stat 2.0 and 1.0, XLSX 2007) and `extension` (`matrix`, `language`,
  `contact` with a named statistician, `subject`, `product`, `copyright`,
  `official`, `archive`, `experimental`, `analytical`, `exceptional`,
  `reservation`, `elimination`, `reasons`).
- **`ReadMetadata`**: params `{"matrix", "language", "format"}`. The same
  dataset with `"value": []`; identical to the RESTful
  `ReadMetadata/{table}/{lang}` (compared byte for byte after decoding).
  `CPM01`: 7.4 kB, 2 to 9 s.
- **`ReadCollection`**: params `{"language", "datefrom": "YYYY-MM-DD"}`.
  A JSON-stat `collection`: `link.item[]`, each with `extension` (matrix,
  copyright, language, exceptional), `href`, `label`, `updated`, `id`,
  `role` and `dimension` where only the time dimension lists its categories
  (others have `"category": {}`). Two days back: 66 tables, 116 kB. **The
  whole collection (no `datefrom`) fails: HTTP 500, body
  `InternalServerError`** (RESTful, after ~6 s), so the client always sends a
  date (default seven days back).
- **`PxStat.System.Navigation.Navigation_API.Search`**: params `{"Search":
  "words", "LngIsoCode": "en"}` (also `ThmCode`, `SbjCode`, `PrcCode`,
  `CprCode`, `MtrCode` and flags). A list of releases: `MtrCode`,
  `MtrTitle`, `SbjValue`, `PrcValue`, `FrqCode` (`TLIST(M1)`), `FrqValue`
  (`Month`), `period` (all period *labels*, `1996 November`...),
  `RlsLiveDatetimeFrom` (no zone), `CprValue`, flags and `classification`.
  "consumer price index": 61 tables, 33 kB.
- Languages: `en` and `ga`; PxStat falls back to the default language when a
  table has no metadata in the one asked for.

### Time codes (`TLIST(...)`, seen 2026-12-11 and 2026-12-23)

- `TLIST(A1)`: `2025`, and `2025-2026` for academic years (`SUS19`).
- `TLIST(Q1)`: `2026Q3`, and `20263` in many tables (`QLF68`).
  `TLIST(M1)`: `202610`, and `2022M1` in `HSPAE26`. `TLIST(W1)`: `2026W49`
  (labels `2026 Week 49`). `TLIST(D1)`: `2010M01D01`. Time categories are
  listed oldest first.
- A five-digit code is a quarter only when the time dimension is `TLIST(Q1)`,
  so `period_date` takes the frequency.
- Some weekly tables (`THA25`, `TII03`) have `2019W53`, `2021W53` and
  `2022W53`, which are not ISO weeks: they have no date. Never drop such rows
  silently (`_check_dated` for the caller's bounds, `keep_undated` for the
  incremental helpers).
- Codes are zero-padded except months such as `2022M1`, so sorting them as
  text sorts them in time in every other table.

### Errors

- **Unknown table:** JSON-RPC `ReadDataset`/`ReadMetadata` answer HTTP 200
  with `"result": null` → `TableNotFoundError`. (The RESTful URL answers 404
  with body `NotFound`.)
- **Unknown method:** 200 with `{"error": {"code": -32601, "message":
  "Method not found", "data": null}}` → `CSORPCError`.
- **Unknown category in a filter:** silently dropped (the dimension comes
  back with an empty index and the dataset is empty), so the client checks
  filters against the metadata first and raises `ValueError`.
- **429:** PxStat's throttle (not seen). Retried with long waits, then
  `CSOThrottledError`.
- **500 `InternalServerError`** (plain text): the full collection.

## Conventions

- **Docstrings**: Google style: a summary line, an explanatory paragraph where
  useful, then `Args:` / `Returns:` / `Raises:`. `interrogate` and the ruff
  `D`/`DOC` rules enforce this. Comment non-obvious lines.
- **Typing**: `mypy --strict` and `ty check` must pass; annotate everything.
  `from __future__ import annotations` is on.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). Package errors derive from `CSOError`; bad arguments (unknown
  dimension or category, bounds) are `ValueError`; a malformed success answer
  is a `ValueError`.
- **HTTP**: every request goes through `CSOClient.call`, which hands it to
  `BaseClient._send` with `cache=True`: cache lookup, retries, UTF-8, and
  the throttle (for `ReadDataset`/`ReadMetadata`, the `"cube"` entry of
  `rate_limits`, an `EndpointLimit` with `match=False` chosen by name with
  `throttle="cube"`, key `ws.cso.ie/cube` derived from `throttle_key`;
  `BaseClient`'s `_throttle` for the rest). The hooks keep
  the package's behaviour: `_check` maps a web page or failure status to
  the package's errors, `_cacheable` stores only answers with a non-null
  `result`, and `_announce` logs `GET <JSON-RPC method> <params>` at DEBUG.
  `_result_of` then raises JSON-RPC errors and returns the `result`. The
  User-Agent is `BaseClient`'s (`distribution = "cso-client"` and its
  installed version), sent even through a caller's session
  (`force_user_agent`).
- **Cache**: off by default (`cache_dir=None`, the owner's choice). A caller
  opts in with a folder or wrapkit's `DEFAULT_CACHE_DIR` (`~/.cache/cso`);
  six-hour TTL, answers stored unaltered (`BaseClient`'s cache, keyed by URL
  and query). Keep the default off.
- **Tidy columns**: `date`, `table`, `statistic`, `statistic_label`, a code
  and `_label` column per classification (snake-cased dimension label, or id
  on a clash), `period`, `value`, `unit`. Incremental keys are the code
  columns plus `period` (not `date`, which can be `NaT`).
- **Release a CSV holds**: `update_csv` writes the release time to the CSV's
  provenance record (`wrapkit.provenance`, entry `cso_release`) when the data
  and the metadata answers name the same one (with a cache either can be
  older), and skips the fetch only when the record matches both the file's hash
  (`data_sha256`, of the bytes with `\n` line ends) and the table's `updated`.
  Never decide from a file's modification time. A record without that entry is
  the user's own: never overwrite it. The entry `cso_language` holds the
  language of the labels, and an update in another one is refused. Never refuse
  because the labels differ: the CSO may have reworded one.
- **Secrets**: none are needed today. If a PxStat `SubscriberKey` is ever
  supported, read it from an environment variable; never commit, log or cache
  it.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: only `cso.cli` imports fire, so `import cso` does not load it.

## Writing for human readers

Code comments, docstrings, docs, changelog entries, commit messages and PR
descriptions are read later by people who were not in the session that wrote
them. Write for those readers.

- Base public text on the final code and on facts you have checked. Describe
  the behaviour a user sees, or the problem being fixed, before the
  implementation, and use the real names of functions, files and parameters.
- Leave out abandoned approaches, intermediate edits, tool use, the local
  commands you ran, branch or draft status and the history of the session,
  unless the reader needs them to understand the change.
- A PR description says what changed and why. Do not list the checks CI
  already runs; do mention what CI cannot show, such as a run against the live
  service or a decision about the data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before finishing, reread every text you changed as someone who has none of
  the session's context.

## Code review

- Be thorough: report bugs, regressions, weak or missing tests, unclear code,
  needless complexity and departures from this guide.
- Number the findings and order them by severity. Give the file and line for
  each, and mark it blocking or non-blocking.
- Review the change, not the codebase: do not report unrelated issues that
  were there before it. Do not hold human authors to rules meant only for
  agent sessions.

## Tests

- Never hit the network. HTTP is stubbed with `responses`, serving the
  trimmed answers recorded in `tests/fixtures/` (sources in its
  `NOTICE.md`). Register routes through
  `tests/conftest.py`'s `add_rpc` (which matches the JSON-RPC method, and the
  table if given, in the `data` parameter of a GET or the body of a POST) and
  `add_cpi`; unregistered requests fail the test. `body_of` decodes what a
  request sent.
- A test that needs another answer edits a `load()`ed fixture in memory; to
  add a fixture, record a small real answer of a CSO-copyright table, trim
  it, replace the `contact` block, store it compactly and list it in
  `tests/fixtures/NOTICE.md`.
- CLI tests drive `cso.cli.main([...])` with an argv list.
- `tests/conftest.py` loads `wrapkit.testing` (`pytest_plugins`); its autouse
  fixtures turn on `wrapkit_sleeps` (sleeps recorded, not slept; the
  `sleeps` fixture returns them), `wrapkit_fresh_throttles` and
  `isolated_home` (the default cache lands in a temporary folder), and reset
  the CLI's log handlers after each test. Never patch `wrapkit.http`
  internals.
- Add tests for every new behavior; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev/typing deps go in the `dev`/`typing`
  groups in `pyproject.toml`.
- A dependency used only at runtime by pandas (e.g. `pyarrow`) must be added to
  `[tool.deptry.per_rule_ignores] DEP002`, since it is not imported directly.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, CSO data is CC BY
4.0 (credit the CSO, or the table's own copyright holder), and no data is
shipped in the package (the sdist and wheel leave `tests/` out).

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green. Reference issues with `Closes #N`.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): after merging to `main`,
  1. move the `[Unreleased]` changelog items under a new `## [X.Y.Z] - <date>`
     section and update the compare links at the bottom;
  2. bump the version in **`pyproject.toml`**, **`CITATION.cff`** (`version` and
     `date-released`), **`src/cso/__init__.py`** (`__version__`), the README
     citation line, and **`uv.lock`** (`uv lock`);
  3. commit, push, wait for CI;
  4. `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Releases publish to PyPI as `cso-client`: publishing a GitHub release runs
  `.github/workflows/publish.yml` (there is no manual trigger), which checks
  that the tag, `pyproject`, `CITATION` and `__version__` agree, then runs
  `uv build` and `uv publish` through PyPI Trusted Publishing (needs the
  Trusted Publisher and the `pypi` environment). Actions are pinned to commit
  SHAs; Dependabot keeps them current.
