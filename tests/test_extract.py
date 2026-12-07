"""Spot-checks for the deterministic extraction pipeline.

These five cases were chosen because the expected product can be verified
without ambiguity: either the paper cites an explicit product number, or all
three attributes (diameter, dye, surface) narrow the catalog to a single product.
"""

import pytest

from panda_db.catalog import Catalog
from panda_db.config import ProductLine
from panda_db.extract import extract
from tests.conftest import needs_docling

pytestmark = needs_docling


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return ProductLine("beads").catalog


def _all_candidates(result: dict) -> set[str]:
    return {pid for pop in result["populations"] for pid in pop["candidate_products"]}


def test_atiyas_product_number(catalog):
    """Paper cites '105-12-011', which normalises to '10512011'."""
    result = extract("Atiyas_2025_MicrosysNanoengs", ProductLine("beads"))
    assert "10512011" in _all_candidates(result)


def test_bergmann_attribute_match(catalog):
    """Paper has two bead sizes (2 µm and 20 µm), both Blue, both unmodified."""
    result = extract("Bergmann_2021_Insects", ProductLine("beads"))
    cands = _all_candidates(result)
    assert "10589002" in cands   # 2 µm Blue unmodified
    assert "10589020" in cands   # 20 µm Blue unmodified


def test_kage_surface_found(catalog):
    """Paper uses Protein A/G beads; at least one population must detect that surface."""
    result = extract("Kage_2020_SciReports_2", ProductLine("beads"))
    assert any(
        pop["surface"] and pop["surface"]["catalog"] == "Protein A/G"
        for pop in result["populations"]
    )


def test_lin_product_number(catalog):
    """Paper cites '11000006' (FLT A lifetime beads)."""
    result = extract("Lin_2024_SciReports", ProductLine("beads"))
    assert "11000006" in _all_candidates(result)


def test_egia_product_number(catalog):
    """Paper cites '10652009'; that ID exists in the catalog."""
    result = extract("Egia-Mendikute_2021_CommunBiology", ProductLine("beads"))
    assert "10652009" in _all_candidates(result)


def test_halfway_between_two_sizes_rounds_up(catalog):
    """PolyAn's size class is the diameter rounded to whole µm, so 11.5 is 12."""
    from panda_db.extract import _find_diameter

    assert _find_diameter("beads of 11.5 μm", catalog)["catalog"] == "12 µm"
    assert _find_diameter("beads of 11.4 μm", catalog)["catalog"] == "11 µm"


def test_text_values_are_found_by_synonym_or_catalogue_spelling_longest_first(catalog):
    """One rule for every text attribute: synonyms and the catalogue's own spellings
    are one list, longest wording first, so a new CSV value works without a
    definition change and "3D-Aldehyde" beats "aldehyde"."""
    from panda_db.extract import _find

    surface = catalog.attributes["surface"]
    assert _find(surface, "3D-Aldehyde beads (PolyAn)", catalog)["catalog"] == "3D-Aldehyde"
    assert _find(surface, "Streptavidin-coated PolyAn beads", catalog)["catalog"] == "Streptavidin"
    # the price of one rule: a catalogue cell that reads like prose is a wording too
    assert _find(surface, "beads showed low aggregation", catalog)["catalog"] == "Low Aggregation"
    dye = catalog.attributes["dye"]
    assert _find(dye, "labelled with Red4", catalog)["catalog"] == "PolyAn Red4"  # strip_prefix shorthand


def test_docling_gap_in_unit_is_a_diameter_but_micromolar_is_not(catalog):
    """Docling renders "9 µ m"; "10 µM" is a concentration, with or without the gap."""
    from panda_db.extract import _find_diameter

    assert _find_diameter("beads of 9 µ m", catalog)["catalog"] == "9 µm"
    assert _find_diameter("incubated with 10 µM biotin", catalog) is None
    assert _find_diameter("incubated with 10 µ M biotin", catalog) is None


def test_extract_all_skips_existing_output_unless_forced(tmp_path, monkeypatch):
    from panda_db import extract as m

    line = ProductLine("beads", data=tmp_path)
    line.docling_dir.mkdir(parents=True)
    line.extracted_dir.mkdir(parents=True)
    for stem in ("done", "new"):
        (line.docling_dir / f"{stem}.json").write_text("{}")
    (line.extracted_dir / "done.json").write_text('{"document": "done", "populations": []}')
    ran = []
    monkeypatch.setattr(m, "extract", lambda stem, line: ran.append(stem) or {"document": stem, "populations": []})

    m.extract_all(line)
    assert ran == ["new"]
    m.extract_all(line, force=True)
    assert ran == ["new", "done", "new"]


def test_a_value_ending_in_a_bracket_or_a_sign_is_found(tmp_path):
    """Slides have `NHS (hydrophilic)`, plates `µClear®`: a word boundary after `)` needs a letter to follow."""
    from panda_db.extract import _find
    from tests.conftest import _WIDGETS_YAML

    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML, encoding="utf-8")
    (tmp_path / "widgets.csv").write_text("ID;Title;Color\n90000001;A;Red (dark)\n90000002;B;Blue®\n90000003;C;Red\n", encoding="utf-8")
    widgets = Catalog.load(tmp_path / "catalogue.yaml")
    color = widgets.attributes["color"]
    assert _find(color, "PolyAn Red (dark) widgets were used", widgets)["catalog"] == "Red (dark)"
    assert _find(color, "a Blue® widget (PolyAn)", widgets)["catalog"] == "Blue®"
    assert _find(color, "PolyAn Redwood widgets", widgets) is None, "still whole words"


def test_a_number_value_is_not_read_from_a_decimal(tmp_path):
    """Plates have wells `96`: "r = 0.96" next to PolyAn is no 96-well plate."""
    from panda_db.extract import _find
    from tests.conftest import _WIDGETS_YAML

    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML, encoding="utf-8")
    (tmp_path / "widgets.csv").write_text("ID;Title;Color\n90000001;A;96\n", encoding="utf-8")
    widgets = Catalog.load(tmp_path / "catalogue.yaml")
    color = widgets.attributes["color"]
    assert _find(color, "PolyAn widgets; r = 0.96 between replicates", widgets) is None
    assert _find(color, "96-well widgets (PolyAn)", widgets)["catalog"] == "96"
