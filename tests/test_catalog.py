"""The catalogue invariants the extractor is allowed to rely on.

These are not tautologies about the loader: each one asserts a measured
property of the real beads catalogue and its definition that some later
decision depends on. If the catalogue is reissued and one of these breaks,
the extractor's assumptions have silently stopped holding, and that should
be loud. The last test covers the other direction: a definition that does
not fit the CSV is refused with the problem named.
"""

import pytest

from panda_db.config import ProductLine
from panda_db.catalog import Catalog, parse_diameter


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return ProductLine("beads").catalog


def test_every_id_is_a_distinct_eight_digit_string(catalog):
    assert len(catalog.products) == 870 == len(catalog.by_id)
    assert catalog.id_length == 8 and all(p.id.isdigit() for p in catalog.products)


def test_the_definition_declares_the_beads_attributes(catalog):
    assert list(catalog.attributes) == ["product_number", "diameter", "dye", "surface", "format", "spectra", "lifetime"]
    assert [a.name for a in catalog.primary] == ["product_number", "diameter", "dye", "surface"]
    assert catalog.vendor_words == ("PolyAn",)


def test_closed_vocabulary_sizes(catalog):
    assert catalog.values("format") == ["Microparticles", "Submicron particles"]
    assert len(catalog.values("surface")) == 15  # the CSV's 16 distinct cells include the blank
    assert len(catalog.values("dye")) == 16
    assert len(catalog.values("diameter")) == 25
    assert catalog.values("product_number")[0] == "10500002"


def test_eleven_products_have_no_surface_modification(catalog):
    """Blank on the multiplex kits, legitimately -- not missing data."""
    assert len([p for p in catalog.products if p.values["surface"] == ""]) == 11


def test_diameters_split_into_micron_points_and_submicron_ranges(catalog):
    micron = [d for d in catalog.diameters.values() if d.low_nm == d.high_nm]
    submicron = [d for d in catalog.diameters.values() if d.low_nm != d.high_nm]
    assert len(micron) == 14
    assert len(submicron) == 11
    assert catalog.diameters["8.5 µm"].low_nm == 8500
    assert (catalog.diameters["351-400 nm"].low_nm, catalog.diameters["351-400 nm"].high_nm) == (351, 400)
    # values() sorts sizes by nanometres, not alphabetically
    assert catalog.values("diameter")[0] == "100-150 nm" and catalog.values("diameter")[-1] == "37 µm"


def test_id_prefix_determines_format(catalog):
    """1xx is micron, 2xx submicron: the prefix the rule extractor trusts a product number by."""
    formats: dict[str, set[str]] = {}
    for p in catalog.products:
        formats.setdefault(p.id[:3], set()).add(p.values["format"])
    assert all(len(v) == 1 for v in formats.values())
    assert all((v == {"Microparticles"}) == prefix.startswith("1") for prefix, v in formats.items())


def test_a_complete_attribute_triple_usually_pins_one_product(catalog):
    triples = {(p.values["surface"], p.values["diameter"], p.values["dye"]) for p in catalog.products}
    assert len(triples) == 823


def test_three_surface_families_cannot_be_separated_from_text(catalog):
    """A paper writing 'carboxylated' cannot say which variant it used, and the
    same holds for aldehyde and azide."""
    families = {s.removeprefix("3D-") for s in catalog.values("surface")}
    ambiguous = {f for f in families if len(catalog.variants("surface", f)) > 1}
    assert ambiguous == {"Aldehyde", "Azide", "Carboxy"}
    three_d_only = {f for f in families if catalog.variants("surface", f) == (f"3D-{f}",)}
    assert three_d_only == {"Alkyne", "DBCO", "MTZ"}
    # an attribute without variant_prefix has no variants
    assert catalog.variants("dye", "PolyAn Red4") == ("PolyAn Red4",)


def test_matching_returns_a_candidate_set_not_a_single_sku(catalog):
    """Evidence identifies a slice of the catalogue; how big is the answer."""
    one_attribute = catalog.matching(dye="PolyAn Red4")
    full_triple = catalog.matching(surface="Streptavidin", diameter="8.5 µm", dye="PolyAn Red4")
    assert len(full_triple) < len(one_attribute)
    assert all(p.values["dye"] == "PolyAn Red4" for p in one_attribute)


def test_parse_diameter_rejects_what_it_cannot_represent():
    assert parse_diameter("2 µm").low_nm == 2000
    assert parse_diameter("100-150 nm").high_nm == 150
    with pytest.raises(ValueError):
        parse_diameter("4.6 micrometres")


def test_a_definition_that_does_not_fit_the_csv_is_refused(tmp_path):
    """Every load-time check names the attribute and the problem."""
    csv_path = ProductLine("beads").folder / "PolyAn_Katalog_Bead-Produkte.csv"
    cases = {
        "surface: {kind: text, column: Surface modification, synonyms: {sav: Streptavidine}}": "synonym value",
        "surface: {kind: text, column: Coating}": "column 'Coating'",
        "Surface: {kind: text, column: Surface modification}": "must match",
        "surface: {kind: colour, column: Surface modification}": "unknown kind",
        "surface: {kind: text}": "needs a column",
        "product_number: {kind: product_number, pattern: '(', prefix: 3}": "does not compile",
        "product_number: {kind: product_number, prefix: 3}": "needs a pattern",
        "surface: {kind: text, column: Surface modification, pattern: 'Strept'}": "one group",
        "surface: {kind: text, column: Surface modification, variant_prefix: 3D-}\n  dye: {kind: text, column: Dye / Color, variant_prefix: 3D-}": "one attribute",
    }
    for attribute, message in cases.items():
        path = tmp_path / "catalogue.yaml"
        path.write_text(
            f"name: t\nvendor_words: [PolyAn]\ncatalog: {csv_path}\nid_column: ID\ntitle_column: Title\n"
            f"attributes:\n  {attribute}\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match=message):
            Catalog.load(path)
    path.write_text("name: t\nattributes: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing catalog, id_column"):
        Catalog.load(path)
    with pytest.raises(ValueError, match="no catalogue definition"):
        Catalog.load(tmp_path / "nowhere.yaml")
    path.write_text("name: t\ncatalog: nowhere.csv\nid_column: ID\ntitle_column: Title\n"
                    "attributes:\n  dye: {kind: text, column: Dye / Color}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="names nowhere.csv"):
        Catalog.load(path)
    path.write_text("name: t\ncatalog: x.csv\nid_column: ID\ntitle_column: Title\nattributes: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="at least one attribute"):
        Catalog.load(path)


def test_a_product_id_twice_in_the_csv_is_named(tmp_path):
    from tests.conftest import _WIDGETS_YAML

    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML, encoding="utf-8")
    (tmp_path / "widgets.csv").write_text("ID;Title;Color\n90000001;A;Red\n90000001;B;Blue\n", encoding="utf-8")
    with pytest.raises(ValueError, match="twice.*90000001"):
        Catalog.load(tmp_path / "catalogue.yaml")


def test_an_id_written_with_spaces_matches_the_digits_a_paper_gives(tmp_path):
    """Slide and plate CSVs write `006 95 251`; extraction reduces a printed number to its digits."""
    from tests.conftest import _WIDGETS_YAML

    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML, encoding="utf-8")
    (tmp_path / "widgets.csv").write_text("ID;Title;Color\n900 00 001;A;Red\n900 00 002;B;Blue\n", encoding="utf-8")
    catalog = Catalog.load(tmp_path / "catalogue.yaml")
    assert sorted(catalog.by_id) == ["90000001", "90000002"] and catalog.id_length == 8


def test_a_pattern_cuts_two_properties_out_of_one_column(tmp_path):
    """Slides write `3D-Epoxy` in one cell; PolyAn searches surface and dimensionality separately."""
    (tmp_path / "catalogue.yaml").write_text(
        "name: t\nvendor_words: [PolyAn]\ncatalog: t.csv\nid_column: ID\ntitle_column: Title\nattributes:\n"
        "  surface: {kind: text, column: Surface, pattern: '^(?:[23]D-)?(.+)$'}\n"
        "  dimensionality: {kind: text, column: Surface, pattern: '^([23]D)-'}\n", encoding="utf-8")
    (tmp_path / "t.csv").write_text(
        "ID;Title;Surface\n00000001;A;3D-Epoxy\n00000002;B;2D-Epoxy\n00000003;C;OTCS\n", encoding="utf-8")
    catalog = Catalog.load(tmp_path / "catalogue.yaml")
    assert catalog.values("surface") == ["Epoxy", "OTCS"] and catalog.values("dimensionality") == ["2D", "3D"]
    assert [p.id for p in catalog.matching(surface="Epoxy")] == ["00000001", "00000002"]
    assert [p.id for p in catalog.matching(surface="Epoxy", dimensionality="3D")] == ["00000001"]
    assert catalog.by_id["00000003"].values == {"surface": "OTCS", "dimensionality": ""}


@pytest.mark.parametrize("name", ["slides", "plates"])
def test_the_repository_definition_fits_the_line_csv(name, tmp_path):
    """The surface loses its 2D-/3D- prefix to dimensionality, for every product of the line."""
    import shutil
    from panda_db import config

    line = ProductLine(name)
    if not line.folder.is_dir():
        pytest.skip(f"no {name} CSV in the data folder")
    shutil.copy(config.REPO_ROOT / "catalogues" / f"{name}.yaml", tmp_path / "catalogue.yaml")
    for csv_file in line.folder.glob("*.csv"):
        shutil.copy(csv_file, tmp_path)
    catalog = Catalog.load(tmp_path / "catalogue.yaml")
    for p in catalog.products:
        assert not p.values["surface"].startswith(("2D-", "3D-")), p.id
        assert p.values["dimensionality"] in ("", "2D", "3D"), p.id
    assert catalog.values("dimensionality") == ["2D", "3D"] and catalog.mention_noun == "product"


def test_a_pattern_whose_group_may_stay_empty_gives_no_value(tmp_path):
    (tmp_path / "catalogue.yaml").write_text(
        "name: t\nvendor_words: [PolyAn]\ncatalog: t.csv\nid_column: ID\ntitle_column: Title\nattributes:\n"
        "  dimensionality: {kind: text, column: Surface, pattern: '^(?:([23]D)-)?'}\n", encoding="utf-8")
    (tmp_path / "t.csv").write_text("ID;Title;Surface\n00000001;A;3D-Epoxy\n00000002;B;OTCS\n", encoding="utf-8")
    catalog = Catalog.load(tmp_path / "catalogue.yaml")
    assert [p.values["dimensionality"] for p in catalog.products] == ["3D", ""]


def test_slide_synonyms_do_not_read_a_probe_as_the_surface(tmp_path):
    """Microarray papers print "amine-modified oligonucleotides" next to the slide; only the slide's surface counts."""
    import shutil
    from panda_db import config
    from panda_db.extract import _find

    line = ProductLine("slides")
    if not line.folder.is_dir():
        pytest.skip("no slides CSV in the data folder")
    shutil.copy(config.REPO_ROOT / "catalogues" / "slides.yaml", tmp_path / "catalogue.yaml")
    shutil.copy(next(line.folder.glob("*.csv")), tmp_path)
    slides = Catalog.load(tmp_path / "catalogue.yaml")
    surface = slides.attributes["surface"]
    assert _find(surface, "3D-Epoxy slides (PolyAn) were spotted with amine-modified oligonucleotides", slides)["catalog"] == "Epoxy"
    assert _find(surface, "glass slides functionalized with 2D-Amine (PolyAn GmbH)", slides)["catalog"] == "Amino"


def _live(name, tmp_path):
    """The repository definition next to the live CSV; skips when the data folder lacks the line."""
    import shutil
    from panda_db import config

    line = ProductLine(name)
    if not line.folder.is_dir():
        pytest.skip(f"no {name} CSV in the data folder")
    shutil.copy(config.REPO_ROOT / "catalogues" / f"{name}.yaml", tmp_path / "catalogue.yaml")
    shutil.copy(next(line.folder.glob("*.csv")), tmp_path)
    return Catalog.load(tmp_path / "catalogue.yaml")


def test_line_words_are_loaded_lower_case(tmp_path):
    from tests.conftest import _WIDGETS_YAML

    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML + "line_words: [Widget, widgets]\n", encoding="utf-8")
    (tmp_path / "widgets.csv").write_text("ID;Title;Color\n90000001;A;Red\n", encoding="utf-8")
    assert Catalog.load(tmp_path / "catalogue.yaml").line_words == ("widget", "widgets")
    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML + "line_words: widget\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line_words"):
        Catalog.load(tmp_path / "catalogue.yaml")
    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML, encoding="utf-8")
    assert Catalog.load(tmp_path / "catalogue.yaml").line_words == ()
    for bad in ('["widget", " "]', "[Widget, widget]"):  # an empty word matches anywhere; a word twice fails make update
        (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML + f"line_words: {bad}\n", encoding="utf-8")
        with pytest.raises(ValueError, match="line_words"):
            Catalog.load(tmp_path / "catalogue.yaml")


@pytest.mark.parametrize("name, words", [("beads", {"beads", "perlen"}),
                                         ("slides", {"slides", "objektträger", "objektträgern"}),
                                         ("plates", {"microplates", "mikroplatten", "mikrotiterplatte", "mikrotiterplatten"})])
def test_the_repository_definitions_name_their_line_words(name, words, tmp_path):
    assert words <= set(_live(name, tmp_path).line_words)


def test_german_synonyms_reach_catalogue_values(tmp_path):
    from panda_db.extract import _find

    (tmp_path / "s").mkdir()
    (tmp_path / "p").mkdir()
    slides = _live("slides", tmp_path / "s")
    a = slides.attributes
    assert _find(a["format"], "PolyAn-Deckgläser", slides)["catalog"] == "Coverslip"
    assert _find(a["substrate"], "Glas-Slides", slides)["catalog"] == "Glass"
    assert _find(a["surface"], "Epoxid-Oberflächen", slides)["catalog"] == "Epoxy"
    assert _find(a["surface"], "Aldehyd-Oberflächen", slides)["catalog"] == "Aldehyde"
    assert _find(a["surface"], "Azid-Oberflächen", slides)["catalog"] == "Azide"
    assert _find(a["format"], "PolyAn-Deckgläschen", slides)["catalog"] == "Coverslip"
    assert _find(a["dimensionality"], "dreidimensionale Oberflächen", slides)["catalog"] == "3D"
    assert _find(a["dimensionality"], "zweidimensionalen Oberflächen", slides)["catalog"] == "2D"
    plates = _live("plates", tmp_path / "p")
    b = plates.attributes
    assert _find(b["surface"], "Azid-Oberflächen", plates)["catalog"] == "Azide"
    assert _find(b["dimensionality"], "dreidimensional", plates)["catalog"] == "3D"
    assert _find(b["well_format"], "Flachboden", plates)["catalog"] == "flat bottom"
    assert _find(b["well_format"], "U-Boden", plates)["catalog"] == "U-bottom"
