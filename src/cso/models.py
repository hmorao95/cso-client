"""
This module provides typed data models for the CSO PxStat API.

These are thin, immutable views over the JSON the service returns. Each model
keeps the raw payload in ``raw`` so callers can reach fields that are not
surfaced as attributes.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For release timestamps
import re  # For padding a one-digit hour
from dataclasses import dataclass, field  # For the model classes and their defaults
from typing import Any  # For the raw, untyped JSON

from wrapkit.frames import snake  # For snake_case column names

from cso.periods import FREQUENCIES, frequency_of  # For frequency codes and names

#: Columns of the tidy frame that a classification's column name must not take.
RESERVED_COLUMNS = frozenset(
    {
        "date",
        "table",
        "period",
        "statistic",
        "statistic_label",
        "value",
        "unit",
    }
)


def api_datetime(value: object) -> dt.datetime | None:
    """
    This function reads a service timestamp such as ``2026-12-10T11:00:00.000Z``.

    PxStat writes an hour before ten with one digit
    (``2026-09-08T9:48:15.267Z``).

    Args:
        value: The timestamp text (or ``None``).

    Returns:
        The timestamp; time-zone aware when the text names a zone (``Z``),
        naive otherwise. ``None`` when missing or unreadable.
    """
    if not value:
        return None
    text = re.sub(r"T(\d):", r"T0\1:", str(value).strip())
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError:
        return None


def _role_of(dim_id: str, roles: dict[str, list[str]]) -> str:
    """
    This function classifies a dimension as ``time``, ``metric`` or ``classification``.

    Args:
        dim_id: The dimension id.
        roles: The dataset's ``role`` object.

    Returns:
        The role. Without a ``role`` entry, ``TLIST(...)`` is time and
        ``STATISTIC`` the metric, as PxStat names them.
    """
    if dim_id in (roles.get("time") or []) or frequency_of(dim_id):
        return "time"
    if dim_id in (roles.get("metric") or []) or dim_id.upper() == "STATISTIC":
        return "metric"
    return "classification"


@dataclass(frozen=True, slots=True)
class Dimension:
    """This class holds one dimension of a table: its categories, in the table's order."""

    id: str
    label: str
    role: str
    column: str
    codes: tuple[str, ...]
    labels: dict[str, str] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    decimals: dict[str, int] = field(default_factory=dict)

    def label_of(self, code: str) -> str:
        """
        This method returns a category's label (the code itself when it has none).

        Args:
            code: A category code.

        Returns:
            The label.
        """
        return self.labels.get(code, code)


def _dimension(dim_id: str, body: dict[str, Any], role: str, column: str) -> Dimension:
    """
    This function builds a :class:`Dimension` from one JSON-stat ``dimension`` entry.

    Args:
        dim_id: The dimension id.
        body: Its JSON-stat object.
        role: Its role (see :func:`_role_of`).
        column: Its column name in the tidy frame.

    Returns:
        The dimension.
    """
    category = body.get("category") or {}
    index = category.get("index") or []
    # JSON-stat allows the index as an object {code: position}.
    if isinstance(index, dict):
        index = sorted(index, key=lambda code: index[code])
    labels = {str(k): str(v) for k, v in (category.get("label") or {}).items()}
    if not index:
        index = list(labels)
    units: dict[str, str] = {}
    decimals: dict[str, int] = {}
    for code, unit in (category.get("unit") or {}).items():
        if isinstance(unit, dict):
            units[str(code)] = str(unit.get("label") or "")
            if isinstance(unit.get("decimals"), int):
                decimals[str(code)] = unit["decimals"]
    return Dimension(
        id=dim_id,
        label=str(body.get("label") or dim_id),
        role=role,
        column=column,
        codes=tuple(str(c) for c in index),
        labels=labels,
        units=units,
        decimals=decimals,
    )


def _columns(ids: list[str], body: dict[str, Any], roles: dict[str, Any]) -> list[str]:
    """
    This function names each dimension's tidy column.

    The metric is ``statistic`` and time is ``period``; a classification takes
    its label in snake case (``Commodity Group`` is ``commodity_group``), or
    its id in snake case when that clashes with another column.

    Args:
        ids: The dimension ids, in order.
        body: The dataset's ``dimension`` object.
        roles: The dataset's ``role`` object.

    Returns:
        One column name per id.
    """
    taken: set[str] = set(RESERVED_COLUMNS)
    names: list[str] = []
    for dim_id in ids:
        role = _role_of(dim_id, roles)
        if role == "metric":
            names.append("statistic")
            continue
        if role == "time":
            names.append("period")
            continue
        name = snake(str((body.get(dim_id) or {}).get("label") or dim_id))
        if not name or name in taken or f"{name}_label" in taken:
            name = snake(dim_id) or dim_id.lower()
        taken.update({name, f"{name}_label"})
        names.append(name)
    return names


def dimensions_of(dataset: dict[str, Any]) -> tuple[Dimension, ...]:
    """
    This function reads the dimensions of a JSON-stat 2.0 dataset, in its ``id`` order.

    Args:
        dataset: The decoded dataset.

    Returns:
        One :class:`Dimension` per entry of ``id``.
    """
    body = dataset.get("dimension") or {}
    ids = [str(i) for i in (dataset.get("id") or list(body))]
    roles = dataset.get("role") or {}
    columns = _columns(ids, body, roles)
    return tuple(
        _dimension(dim_id, body.get(dim_id) or {}, _role_of(dim_id, roles), column)
        for dim_id, column in zip(ids, columns, strict=True)
    )


@dataclass(frozen=True, slots=True)
class TableInfo:
    """This class holds a table's metadata (``ReadMetadata``): dimensions, units, release."""

    code: str
    label: str
    updated: dt.datetime | None
    dimensions: tuple[Dimension, ...]
    notes: tuple[str, ...] = ()
    copyright: str = ""
    subject: str = ""
    product: str = ""
    official: bool | None = None
    archived: bool | None = None
    experimental: bool | None = None
    exceptional: bool | None = None
    href: str = ""
    links: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TableInfo:
        """
        This method builds a :class:`TableInfo` from a JSON-stat 2.0 dataset.

        Args:
            data: The ``result`` of ``ReadMetadata`` or ``ReadDataset``.

        Returns:
            The parsed metadata.
        """
        ext = data.get("extension") or {}
        links: dict[str, str] = {}
        for link in (data.get("link") or {}).get("alternate") or []:
            if isinstance(link, dict) and link.get("href"):
                # Several JSON-stat versions share a type; keep the first.
                links.setdefault(str(link.get("type")), str(link["href"]))
        return cls(
            code=str(ext.get("matrix") or ""),
            label=str(data.get("label") or ""),
            updated=api_datetime(data.get("updated")),
            dimensions=dimensions_of(data),
            notes=tuple(str(n) for n in data.get("note") or []),
            copyright=str((ext.get("copyright") or {}).get("name") or ""),
            subject=str((ext.get("subject") or {}).get("value") or ""),
            product=str((ext.get("product") or {}).get("value") or ""),
            official=ext.get("official"),
            archived=ext.get("archive"),
            experimental=ext.get("experimental"),
            exceptional=ext.get("exceptional"),
            href=str(data.get("href") or ""),
            links=links,
            raw=data,
        )

    def dimension(self, key: str) -> Dimension:
        """
        This method finds a dimension by its id, label or tidy column name.

        The match ignores case, so ``"STATISTIC"``, ``"statistic"``,
        ``"C01779V03424"``, ``"Commodity Group"`` and ``"commodity_group"``
        all work. ``"time"`` is the time dimension.

        Args:
            key: The id, label or column name.

        Returns:
            The dimension.

        Raises:
            KeyError: If no dimension matches.
        """
        wanted = str(key).strip().casefold()
        for dim in self.dimensions:
            if wanted in {dim.id.casefold(), dim.label.casefold(), dim.column} or (
                wanted == "time" and dim.role == "time"
            ):
                return dim
        names = ", ".join(f"{d.id} ({d.label})" for d in self.dimensions)
        msg = f"Table {self.code} has no dimension {key!r}; it has {names}."
        raise KeyError(msg)

    @property
    def time(self) -> Dimension | None:
        """This method returns the time dimension, or ``None`` if the table has none."""
        return next((d for d in self.dimensions if d.role == "time"), None)

    @property
    def statistic(self) -> Dimension | None:
        """This method returns the statistic (metric) dimension, or ``None`` if there is none."""
        return next((d for d in self.dimensions if d.role == "metric"), None)

    @property
    def classifications(self) -> tuple[Dimension, ...]:
        """This method returns the other dimensions (geography, commodity group, sex, ...)."""
        return tuple(d for d in self.dimensions if d.role == "classification")

    @property
    def frequency(self) -> str:
        """This method returns the frequency in words (``"monthly"``), or ``""`` without time."""
        time = self.time
        code = frequency_of(time.id) if time else None
        return FREQUENCIES.get(code, code) if code else ""

    @property
    def periods(self) -> tuple[str, ...]:
        """This method returns the time codes the table covers, in its order (oldest first)."""
        time = self.time
        return time.codes if time else ()


@dataclass(frozen=True, slots=True)
class SearchResult:
    """This class holds one table found by the search (``Navigation_API.Search``)."""

    code: str
    title: str
    subject: str
    product: str
    frequency: str
    first_period: str
    last_period: str
    n_periods: int
    released: dt.datetime | None
    copyright: str
    official: bool | None
    archived: bool | None
    experimental: bool | None
    classifications: tuple[str, ...] = ()
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SearchResult:
        """
        This method builds a :class:`SearchResult` from one search hit.

        Args:
            data: One object of the search answer.

        Returns:
            The parsed result.
        """
        periods = [str(p) for p in data.get("period") or []]
        return cls(
            code=str(data.get("MtrCode") or ""),
            title=str(data.get("MtrTitle") or ""),
            subject=str(data.get("SbjValue") or ""),
            product=str(data.get("PrcValue") or ""),
            frequency=str(data.get("FrqValue") or ""),
            first_period=periods[0] if periods else "",
            last_period=periods[-1] if periods else "",
            n_periods=len(periods),
            # The release time, in Irish local time as the service writes it.
            released=api_datetime(data.get("RlsLiveDatetimeFrom")),
            copyright=str(data.get("CprValue") or ""),
            official=data.get("MtrOfficialFlag"),
            archived=data.get("RlsArchiveFlag"),
            experimental=data.get("RlsExperimentalFlag"),
            classifications=tuple(
                str(c.get("ClsValue") or "")
                for c in data.get("classification") or []
                if isinstance(c, dict)
            ),
            raw=data,
        )


@dataclass(frozen=True, slots=True)
class RecentTable:
    """This class describes a table released or revised since a date (``ReadCollection``)."""

    code: str
    label: str
    updated: dt.datetime | None
    dimensions: dict[str, str]
    time_dimension: str
    periods: tuple[str, ...]
    copyright: str
    exceptional: bool | None
    href: str
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RecentTable:
        """
        This method builds a :class:`RecentTable` from one collection item.

        Args:
            data: One ``link.item`` entry of the collection.

        Returns:
            The parsed entry. ``dimensions`` maps each dimension id to its
            label; only the time dimension lists its categories.
        """
        ext = data.get("extension") or {}
        body = data.get("dimension") or {}
        ids = [str(i) for i in data.get("id") or list(body)]
        time_id = next((i for i in ids if frequency_of(i)), "")
        time_body = (body.get(time_id) or {}).get("category") or {}
        return cls(
            code=str(ext.get("matrix") or ""),
            label=str(data.get("label") or ""),
            updated=api_datetime(data.get("updated")),
            dimensions={i: str((body.get(i) or {}).get("label") or i) for i in ids},
            time_dimension=time_id,
            periods=tuple(str(p) for p in time_body.get("index") or []),
            copyright=str((ext.get("copyright") or {}).get("name") or ""),
            exceptional=ext.get("exceptional"),
            href=str(data.get("href") or ""),
            raw=data,
        )
