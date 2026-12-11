# Glossary

```{glossary}
PxStat
  The open-source dissemination platform the CSO built and runs at
  [data.cso.ie](https://data.cso.ie/) (source and wiki at
  <https://github.com/CSOIreland/PxStat>). Its API answers in JSON-RPC and
  REST; this client uses JSON-RPC.

table
  A PxStat matrix, such as `CPM01` (Consumer Price Index). Find codes with
  {py:meth}`~cso.CSOClient.search` or {py:meth}`~cso.CSOClient.recent_tables`.

dimension
  One axis of a table: the statistic (`STATISTIC`), time (`TLIST(M1)`) or a
  classification such as `C01779V03424` (Commodity Group). See
  {py:class}`~cso.Dimension` and {py:meth}`~cso.CSOClient.dimensions`.

statistic
  The metric dimension: what is measured and its unit, such as `CPM01C07`
  (percentage change over 12 months, `%`).

time code
  A category of the time dimension: `2025`, `2025-2026`, `2026Q3`,
  `202610`, `2026W49`. See {py:func}`cso.periods.period_date`.

JSON-stat
  The JSON format PxStat serves datasets in (version 2.0): dimensions with
  their categories, and the values as one flat array.

ReadDataset, ReadMetadata, ReadCollection
  The PxStat `Cube_API` methods for data, metadata, and the tables released
  since a date.

throttle
  PxStat's per-caller limit on data and metadata requests: 10 per 180 seconds
  for anonymous callers in its shipped configuration. See
  {py:data}`cso.client.CUBE_RATE_LIMIT`.
```
