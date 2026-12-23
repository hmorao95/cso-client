"""This module tests the PxStat time codes."""

from __future__ import annotations  # For postponed evaluation of annotations

import pandas as pd  # For expected timestamps
import pytest  # For parametrized cases

from cso.periods import frequency_of, period_date  # For the helpers under test


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("2025", "2025-01-01"),
        (2025, "2025-01-01"),
        ("2025-2026", "2025-01-01"),
        ("2025/26", "2025-01-01"),
        ("2026H2", "2026-07-01"),
        ("2026Q3", "2026-07-01"),
        ("2026q1", "2026-01-01"),
        ("202610", "2026-10-01"),
        ("2026M10", "2026-10-01"),
        ("2026W49", "2026-11-30"),
        ("2026W01", "2025-12-29"),
        ("20261211", "2026-12-11"),
        ("2022M1", "2022-01-01"),
        ("2022M12", "2022-12-01"),
        ("2010M01D01", "2010-01-01"),
        ("2022M03D17", "2022-03-17"),
    ],
)
def test_known_codes(code, expected):
    """This function checks that each code shape is dated by its period's first day."""
    assert period_date(code) == pd.Timestamp(expected)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("20251", "2025-01-01"),
        (20253, "2025-07-01"),
        ("20254", "2025-10-01"),
        ("2025Q3", "2025-07-01"),
    ],
)
def test_quarterly_codes(code, expected):
    """This function checks that quarters are read with or without their Q in a quarterly table."""
    assert period_date(code, "Q1") == pd.Timestamp(expected)


@pytest.mark.parametrize("frequency", [None, "A1", "H1", "M1", "W1", "D1"])
def test_five_digits_are_a_quarter_only_in_a_quarterly_table(frequency):
    """This function checks that a five-digit code has no date when it may be another period."""
    assert period_date("20251", frequency) is None


@pytest.mark.parametrize(
    "code",
    [
        "202613",
        "2026W54",
        "2022W53",
        "Census 2022",
        "",
        "20261332",
        "2022M13",
        "2022M02D30",
        "20255",
    ],
)
def test_unknown_codes_are_none(code):
    """This function checks that an unknown shape or an impossible date gives None."""
    assert period_date(code) is None


@pytest.mark.parametrize(
    ("dim", "expected"),
    [
        ("TLIST(M1)", "M1"),
        ("tlist(a1)", "A1"),
        ("STATISTIC", None),
        ("C01779V03424", None),
    ],
)
def test_frequency_of(dim, expected):
    """This function checks that the code inside TLIST(...) is the frequency."""
    assert frequency_of(dim) == expected
