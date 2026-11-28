from __future__ import annotations

import json
from pathlib import Path

import pytest

from sa_home_node.metrics import panels

FIXTURES = Path(__file__).parent.parent / "fixtures" / "metrics"
GOLDEN = json.loads((FIXTURES / "dashboards" / "panel-helpers.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", GOLDEN["grid_pos"], ids=lambda case: f"{case['x']},{case['y']},{case['w']},{case['h']}")
def test_grid_pos(case):
    result = panels.grid_pos(case["x"], case["y"], case["w"], case["h"])
    assert result == case["result"]


@pytest.mark.parametrize("case", GOLDEN["row"], ids=lambda case: case["title"])
def test_row(case):
    result = panels.row(case["title"], case["y"])
    assert result == case["result"]


def test_row_key_order():
    assert list(panels.row("x", 0)) == ["type", "title", "collapsed", "gridPos", "panels"]


@pytest.mark.parametrize("case", GOLDEN["table_panel"], ids=lambda case: case["title"])
def test_table_panel(case):
    kwargs = {}
    if "transformations" in case:
        kwargs["transformations"] = case["transformations"]
    if "overrides" in case:
        kwargs["overrides"] = case["overrides"]
    result = panels.table_panel(case["title"], case["targets"], case["position"], **kwargs)
    assert result == case["result"]
