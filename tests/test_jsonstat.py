"""This module tests the JSON-stat to tidy conversion."""

from __future__ import annotations  # For postponed evaluation of annotations

import pandas as pd  # For expected timestamps
import pytest  # For approximate values and raises checks

from cso.jsonstat import (
    dims_of,  # For the tidy columns under test
    to_tidy,  # For the conversion under test
    values_of,  # For the value reader under test
)
from cso.models import TableInfo  # For the table's metadata
from tests.conftest import load  # For loading recorded answers


def test_full_table_with_gaps():
    """This function checks that the services index has 4 x 5 x 12 cells and nulls become NaN."""
    frame = to_tidy(load("dataset_msa03")["result"])

    assert frame.columns.tolist() == [
        "date",
        "table",
        "statistic",
        "statistic_label",
        "nace_rev_2_sector",
        "nace_rev_2_sector_label",
        "period",
        "value",
        "unit",
    ]
    assert len(frame) == 240
    assert frame["value"].isna().sum() == 110
    first = frame.iloc[0]
    assert first["date"] == pd.Timestamp("2021-01-01")
    assert first["statistic"] == "MSA03C01"
    assert first["nace_rev_2_sector"] == "-"
    assert first["value"] == pytest.approx(100.0)
    assert first["unit"] == "Base 2021=100"
    assert str(frame["date"].dtype) == "datetime64[ns]"


def test_row_major_order():
    """This function checks that the last dimension varies fastest: values land on the right cells."""
    meta = TableInfo.from_dict(load("metadata_cpm01")["result"])
    frame = to_tidy(load("dataset_cpm01_slice")["result"], meta)
    pick = frame.set_index(["statistic", "commodity_group", "period"])["value"]

    assert pick["CPM01C08", "-", "202507"] == pytest.approx(103.2)
    assert pick["CPM01C08", "01", "202507"] == pytest.approx(105.7)
    assert pick["CPM01C07", "-", "202512"] == pytest.approx(2.8)
    assert pick["CPM01C07", "01", "202512"] == pytest.approx(4.1)
    labels = frame.set_index("commodity_group")["commodity_group_label"].to_dict()
    assert labels == {"-": "All items", "01": "Food and non-alcoholic beverages"}


def test_sparse_and_text_values():
    """This function checks that an object of values is sparse; a text such as '..' is missing."""
    assert values_of({"value": {"1": 2.5, "2": ".."}}, 3) == [None, 2.5, None]
    assert values_of({}, 2) == [None, None]
    assert values_of({"value": [1, None, True, "nan"]}, 4) == [1.0, None, None, None]


def test_value_count_must_match():
    """This function checks that a dense array of the wrong length is an error."""
    with pytest.raises(ValueError, match="2 values for 3 cells"):
        values_of({"value": [1, 2]}, 3)


def test_empty_dataset():
    """This function checks that a dimension without categories gives an empty tidy frame."""
    dataset = load("dataset_msa03")["result"]
    dataset["dimension"]["STATISTIC"]["category"]["index"] = []
    dataset["dimension"]["STATISTIC"]["category"]["label"] = {}
    frame = to_tidy(dataset)
    assert frame.empty
    assert "nace_rev_2_sector_label" in frame.columns


def test_without_statistic_or_time():
    """This function checks that a table with only a classification still converts."""
    dataset = {
        "id": ["C1"],
        "dimension": {
            "C1": {
                "label": "Sex",
                "category": {
                    "index": ["1", "2"],
                    "label": {"1": "Male", "2": "Female"},
                },
            }
        },
        "extension": {"matrix": "X1"},
        "value": [3, 4],
    }
    info = TableInfo.from_dict(dataset)
    assert dims_of(info) == ["table", "sex", "sex_label", "period"]
    frame = to_tidy(dataset)
    assert frame["sex_label"].tolist() == ["Male", "Female"]
    assert frame["period"].isna().all()
    assert frame["unit"].isna().all()
