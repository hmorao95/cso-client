"""
This module turns JSON-stat 2.0 datasets, as PxStat sends them, into the tidy long frame.

A JSON-stat dataset holds its values as one flat array in row-major order over
the dimensions listed in ``id`` (the last dimension varies fastest), or as an
object ``{"position": value}`` when it is sparse. :func:`to_tidy` spreads that
array over the categories, adds the labels, the date of each time code and the
unit of each statistic.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import math  # For NaN checks and the cell count
from typing import TYPE_CHECKING, Any  # For type-only imports and decoded JSON

import pandas as pd  # For the tidy data frame
from wrapkit.frames import empty_tidy, tidy_frame  # For the tidy frame, empty or not

from cso.models import TableInfo  # For table metadata read from the dataset
from cso.periods import (
    frequency_of,  # For the time dimension's frequency
    period_date,  # For each period's date
)

if TYPE_CHECKING:
    from collections.abc import Sequence  # For the dimension list type hints

    from cso.models import Dimension  # For the dimension type hints

__all__ = ["dims_of", "to_tidy", "values_of"]


def dims_of(info: TableInfo) -> list[str]:
    """
    This function returns the tidy frame's dimension columns for a table.

    Args:
        info: The table's metadata (or the parsed dataset).

    Returns:
        ``table``, ``statistic``, ``statistic_label``, then a code and a
        ``_label`` column per classification, in the table's order, and last
        ``period`` (the raw time code). A table without a statistic dimension
        has no ``statistic`` columns. The tidy frame is sorted by these, then
        by date, so each series' rows are together and in time order.
    """
    dims = ["table"]
    if info.statistic is not None:
        dims += ["statistic", "statistic_label"]
    for dim in info.classifications:
        dims += [dim.column, f"{dim.column}_label"]
    return [*dims, "period"]


def values_of(dataset: dict[str, Any], size: int) -> list[float | None]:
    """
    This function returns a dataset's values as a dense list of ``size`` numbers.

    Args:
        dataset: The decoded dataset.
        size: The product of the dimension sizes.

    Returns:
        The values in row-major order; ``None`` where the dataset has none.

    Raises:
        ValueError: If a dense ``value`` array does not have ``size`` entries.
    """
    raw = dataset.get("value")
    if raw is None:
        return [None] * size
    if isinstance(raw, dict):
        dense: list[float | None] = [None] * size
        for position, value in raw.items():
            dense[int(position)] = _number(value)
        return dense
    values = [_number(v) for v in raw]
    if len(values) != size:
        msg = f"JSON-stat dataset has {len(values)} values for {size} cells."
        raise ValueError(msg)
    return values


def _number(value: object) -> float | None:
    """
    This function reads one JSON-stat value as a float.

    Args:
        value: A number, ``None``, or a text such as ``".."``.

    Returns:
        The number, or ``None`` when it is missing or not a number.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value))
    except ValueError:
        return None
    return None if math.isnan(number) else number


def _cells(dims: Sequence[Dimension]) -> pd.DataFrame:
    """
    This function returns every combination of the dimensions' codes, in row-major order.

    Args:
        dims: The dimensions, in the dataset's ``id`` order.

    Returns:
        One column per dimension id, one row per cell.
    """
    index = pd.MultiIndex.from_product(
        [list(d.codes) for d in dims], names=[d.id for d in dims]
    )
    return index.to_frame(index=False).astype(str)


def to_tidy(dataset: dict[str, Any], info: TableInfo | None = None) -> pd.DataFrame:
    """
    This function turns a JSON-stat 2.0 dataset into the tidy long frame.

    Args:
        dataset: The decoded ``ReadDataset`` result.
        info: The table's metadata; read from ``dataset`` when ``None``. Only
            used for column names and labels, so a filtered dataset and the
            full table's metadata give the same columns.

    Returns:
        One row per cell: ``date`` (the first day of the period, ``NaT`` for
        an unknown time code), the columns of :func:`dims_of`, ``value``
        (``float64``, NaN where the CSO has no figure) and ``unit`` (the
        statistic's unit), sorted by the dimensions and then date.
    """
    own = TableInfo.from_dict(dataset)
    meta = info or own
    dims = list(own.dimensions)
    size = math.prod(len(d.codes) for d in dims) if dims else 0
    if size == 0:
        return empty_tidy(dims_of(meta))
    cells = _cells(dims)
    frame = pd.DataFrame({"table": meta.code or own.code}, index=cells.index)
    time = own.time
    frame["period"] = cells[time.id] if time else pd.NA
    statistic = own.statistic
    if statistic is not None:
        stat_meta = meta.statistic or statistic
        codes = cells[statistic.id]
        frame["statistic"] = codes
        frame["statistic_label"] = codes.map(stat_meta.label_of)
        frame["unit"] = codes.map(
            lambda c: stat_meta.units.get(c) or statistic.units.get(c) or ""
        )
    for dim in own.classifications:
        dim_meta = _matching(meta, dim)
        codes = cells[dim.id]
        frame[dim_meta.column] = codes
        frame[f"{dim_meta.column}_label"] = codes.map(dim_meta.label_of)
    dates = pd.Series(frame["period"].unique())
    frequency = frequency_of(time.id) if time else None
    lookup = {code: period_date(code, frequency) for code in dates}
    frame["date"] = frame["period"].map(lookup)
    frame["value"] = pd.Series(values_of(dataset, size), dtype="float64")
    return tidy_frame(frame, dims_of(meta))


def _matching(meta: TableInfo, dim: Dimension) -> Dimension:
    """
    This function returns ``meta``'s dimension with ``dim``'s id (``dim`` if none).

    Args:
        meta: The table's metadata.
        dim: A dimension of the dataset.

    Returns:
        The metadata's dimension, which holds the full labels.
    """
    return next((d for d in meta.dimensions if d.id == dim.id), dim)
