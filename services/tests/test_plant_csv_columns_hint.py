"""The plant import screen lists the CSV columns entity-manager reads, with their units.

The units of the plant dimensions are only stated there (no form asks for them), so the
hint must name every column plant_batch reads and give the SDM AgriPlant unit of each one.
"""
import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLANT_BATCH = ROOT / "services" / "entity-manager" / "plant_batch.py"
LOCALES = ROOT / "apps" / "host" / "public" / "locales"
UNITS = {"height": "m", "trunkPerimeter": "cm", "trunkPerimeterHeight": "m", "crownDiameter": "m"}


def _tuple(name: str) -> tuple[str, ...]:
    m = re.search(rf"^{name} = \(([^)]*)\)", PLANT_BATCH.read_text(), re.M)
    assert m, name
    return tuple(re.findall(r'"([^"]+)"', m.group(1)))


@pytest.mark.parametrize("lang", ["es", "en", "ca", "eu", "fr", "pt"])
def test_hint_names_every_csv_column_with_its_unit(lang):
    hint = json.loads((LOCALES / lang / "common.json").read_text())["wizard"]["plants"]["file_columns"]
    numeric = _tuple("_NUMERIC")
    assert set(numeric) == set(UNITS)
    for col in _tuple("_TEXT") + _tuple("_INT") + ("plantStatus", "datePlanted"):
        assert re.search(rf"\b{col}\b", hint), (lang, col)
    for col in numeric:
        assert f"{col} ({UNITS[col]})" in hint, (lang, col)
