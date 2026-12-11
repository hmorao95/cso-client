# cso-client

A typed Python wrapper around the PxStat API of the Central Statistics Office
(CSO) Ireland, the service behind [data.cso.ie](https://data.cso.ie/).

It searches the tables, lists recent releases, reads a table's metadata and
fetches a table or a server-side slice of it, and returns tidy
[pandas](https://pandas.pydata.org/) DataFrames with codes and labels
(`date`, `table`, `statistic`, one column pair per dimension, `period`,
`value`, `unit`), with date bounds, a wide pivot, CSV/Excel/Parquet export,
incremental updates, an opt-in on-disk cache and a
[python-fire](https://github.com/google/python-fire) command line. Labels come
in English or Irish. No API key is required.

```python
from cso import CSOClient

with CSOClient() as client:
    client.search_frame("consumer price index")
    client.data("CPM01", {"statistic": "CPM01C07"}, start="2024")
```

The import name is `cso`; the distribution is `cso-client`.

```{toctree}
:maxdepth: 2
:caption: Guide

installation
usage
```

```{toctree}
:maxdepth: 2
:caption: Reference

api
glossary
changelog
```
