"""
This module describes PxStat time codes: what they look like and the date each one stands for.

A PxStat table has one time dimension, named ``TLIST(<frequency>)``, whose
category codes spell the period compactly. The ones seen on the CSO's
service (2026-12-11 and 2026-12-23):

==============  ===============  =================================
Dimension       Code             Meaning
==============  ===============  =================================
``TLIST(A1)``   ``2025``         the calendar year 2025
``TLIST(A1)``   ``2025-2026``    a year spanning two calendar years
                                 (academic or financial year)
``TLIST(Q1)``   ``2026Q3``       the third quarter of 2026
``TLIST(Q1)``   ``20263``        the third quarter of 2026
``TLIST(M1)``   ``202610``       October 2026
``TLIST(M1)``   ``2022M1``       January 2022
``TLIST(W1)``   ``2026W49``      ISO week 49 of 2026
``TLIST(D1)``   ``2010M01D01``   1 January 2010
==============  ===============  =================================

PxStat also defines half-years; their codes (``2026H1``) and undivided days
(``20261211``) are read too. A five-digit code does not say what its last
digit counts, so it is read as a quarter only when the time dimension is
quarterly. :func:`period_date` dates every period by its first day, the same
rule the author's other wrappers use.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the dates time codes stand for
import re  # For the time code patterns
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For the Timestamp of a period

if TYPE_CHECKING:
    from collections.abc import Callable  # For the date-builder type hints

__all__ = ["FREQUENCIES", "frequency_of", "period_date"]

#: The frequency codes inside ``TLIST(...)`` and their names.
FREQUENCIES = {
    "A1": "annual",
    "H1": "half-yearly",
    "Q1": "quarterly",
    "M1": "monthly",
    "W1": "weekly",
    "D1": "daily",
}

# The name of a time dimension, such as ``TLIST(M1)``.
_TLIST = re.compile(r"^TLIST\((\w+)\)$", re.IGNORECASE)

# A quarter without its Q (20263), read only in a quarterly time dimension.
_BARE_QUARTER = re.compile(r"^(\d{4})([1-4])$")

# One pattern per code shape, with how its groups (all digits) give the
# period's first day.
_SHAPES: tuple[tuple[re.Pattern[str], Callable[..., dt.date]], ...] = (
    # A year, or a year spanning two (2025-2026, 2025/26): 1 January.
    (
        re.compile(r"^(\d{4})(?:\s*[-/]\s*(?:\d{2}|\d{4}))?$"),
        lambda y: dt.date(y, 1, 1),
    ),
    # A half-year (2026H1, also S1).
    (
        re.compile(r"^(\d{4})\s*[HS]([12])$", re.IGNORECASE),
        lambda y, h: dt.date(y, 6 * h - 5, 1),
    ),
    # A quarter (2026Q3).
    (
        re.compile(r"^(\d{4})\s*Q([1-4])$", re.IGNORECASE),
        lambda y, q: dt.date(y, 3 * q - 2, 1),
    ),
    # A month (202610).
    (re.compile(r"^(\d{4})(\d{2})$"), lambda y, m: dt.date(y, m, 1)),
    # A month with its M (2026M10, also 2022M1).
    (
        re.compile(r"^(\d{4})M(\d{1,2})$", re.IGNORECASE),
        lambda y, m: dt.date(y, m, 1),
    ),
    # An ISO week (2026W49): its Monday.
    (
        re.compile(r"^(\d{4})\s*W(\d{1,2})$", re.IGNORECASE),
        lambda y, w: dt.date.fromisocalendar(y, w, 1),
    ),
    # A day (20261211).
    (re.compile(r"^(\d{4})(\d{2})(\d{2})$"), dt.date),
    # A day with its M and D (2010M01D01).
    (re.compile(r"^(\d{4})M(\d{1,2})D(\d{1,2})$", re.IGNORECASE), dt.date),
)


def frequency_of(dimension_id: str) -> str | None:
    """
    This function returns the frequency code of a time dimension's name.

    Args:
        dimension_id: A dimension id such as ``TLIST(M1)``.

    Returns:
        The code inside the parentheses (``"M1"``), or ``None`` when the id is
        not a ``TLIST(...)`` time dimension.
    """
    match = _TLIST.match(dimension_id.strip())
    return match.group(1).upper() if match else None


def _first_day(code: str) -> dt.date | None:
    """
    This function returns the first day of the period a time code spells.

    Args:
        code: The time code, stripped.

    Returns:
        The date, or ``None`` when the code has no known shape or names an
        impossible date (month 13, week 54).
    """
    for pattern, build in _SHAPES:
        if match := pattern.match(code):
            try:
                return build(*(int(g) for g in match.groups()))
            except ValueError:
                return None
    return None


def period_date(code: object, frequency: str | None = None) -> pd.Timestamp | None:
    """
    This function returns the date a PxStat time code stands for: its period's first day.

    A year (``2025``) is 1 January; a year spanning two calendar years
    (``2025-2026``) is 1 January of the first; a half-year, quarter or month
    its first day; an ISO week (``2026W49``) its Monday; a day itself.

    Args:
        code: The time code, as text (an int such as ``2025`` is read too).
        frequency: The frequency code of the table's time dimension, as
            :func:`frequency_of` returns it. Needed only for quarters spelled
            with five digits: ``20253`` is the third quarter of 2025 with
            ``"Q1"`` and has no date otherwise.

    Returns:
        The date as a :class:`pandas.Timestamp`, or ``None`` when the code
        has no known shape (the tidy frame then has ``NaT`` in ``date`` and
        keeps the raw code in ``period``).
    """
    text = str(code).strip()
    if frequency == "Q1" and (match := _BARE_QUARTER.match(text)):
        text = f"{match.group(1)}Q{match.group(2)}"
    day = _first_day(text)
    return pd.Timestamp(day) if day is not None else None
