"""Spot-checks for the deterministic extraction pipeline.

These five cases were chosen because the expected product can be verified
without ambiguity: either the paper cites an explicit product number, or all
three attributes (diameter, dye, surface) narrow the catalog to a single product.
"""

import pytest

from panda_db.catalog import Catalog
from panda_db.extract import extract
from tests.conftest import needs_docling

pytestmark = needs_docling


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load()


def _all_candidates(result: dict) -> set[str]:
    return {pid for pop in result["populations"] for pid in pop["candidate_products"]}


def test_atiyas_product_number(catalog):
    """Paper cites '105-12-011', which normalises to '10512011'."""
    result = extract("Atiyas_2025_MicrosysNanoeng_Dual-color beads", catalog)
    assert "10512011" in _all_candidates(result)


def test_bergmann_attribute_match(catalog):
    """Paper has two bead sizes (2 µm and 20 µm), both Blue, both unmodified."""
    result = extract("Bergmann_2021_Insects", catalog)
    cands = _all_candidates(result)
    assert "10589002" in cands   # 2 µm Blue unmodified
    assert "10589020" in cands   # 20 µm Blue unmodified


def test_kage_surface_found(catalog):
    """Paper uses Protein A/G beads; at least one population must detect that surface."""
    result = extract("Kage_2020_SciReports", catalog)
    assert any(
        pop["surface"] and pop["surface"]["catalog"] == "Protein A/G"
        for pop in result["populations"]
    )


def test_lin_product_number(catalog):
    """Paper cites '11000006' (FLT A lifetime beads)."""
    result = extract("Lin_2024_SciReports", catalog)
    assert "11000006" in _all_candidates(result)


def test_egia_product_number(catalog):
    """Paper cites '10652009'; that ID exists in the catalog."""
    result = extract("Egia-Mendikute_2021_CommunBiology_Red4 Multiplex SAV", catalog)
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


def test_extract_all_skips_existing_output_unless_forced(tmp_path, monkeypatch, catalog):
    from panda_db import config, extract as m

    monkeypatch.setattr(config, "DOCLING_DIR", tmp_path / "docling")
    monkeypatch.setattr(config, "EXTRACTED_DIR", tmp_path / "extracted")
    config.DOCLING_DIR.mkdir()
    config.EXTRACTED_DIR.mkdir()
    for stem in ("done", "new"):
        (config.DOCLING_DIR / f"{stem}.json").write_text("{}")
    (config.EXTRACTED_DIR / "done.json").write_text('{"document": "done", "populations": []}')
    ran = []
    monkeypatch.setattr(m, "extract", lambda stem, catalog: ran.append(stem) or {"document": stem, "populations": []})

    m.extract_all(catalog)
    assert ran == ["new"]
    m.extract_all(catalog, force=True)
    assert ran == ["new", "done", "new"]
