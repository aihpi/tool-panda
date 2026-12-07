"""The chat tool, exercised without the RAG template: its `tools` package is stubbed."""

import asyncio
import importlib.util
import json
import shutil
import sqlite3
import sys
import types
from dataclasses import dataclass, field

import pytest

from panda_db import config
from panda_db.config import ProductLine
from panda_db.db import connect, create

_REGISTRY: dict = {}


def _load_tool(db_path) -> dict:
    """Import the tool file as the template does, with PANDA_DB_PATH set; returns {name: (build_schema, handler)}."""
    tools, base = types.ModuleType("tools"), types.ModuleType("tools.base")
    tools.register_tool = lambda tool_id, *, build_schema: (lambda fn: _REGISTRY.__setitem__(tool_id, (build_schema, fn)) or fn)

    @dataclass
    class ToolResult:
        payload: dict
        results: list = field(default_factory=list)
        step_output: object = None

    base.ToolResult, base.ToolContext, tools.base = ToolResult, type("ToolContext", (), {}), base
    sys.modules["tools"], sys.modules["tools.base"] = tools, base
    _REGISTRY.clear()
    import os
    os.environ["PANDA_DB_PATH"] = str(db_path)
    spec = importlib.util.spec_from_file_location("panda_tool", config.REPO_ROOT / "chainlit_tool" / "panda_db.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return dict(_REGISTRY), module


def _schema(registry, name, language="en"):
    cfg = types.SimpleNamespace(language=language, tools=types.SimpleNamespace(descriptions={}))
    return registry[name][0](cfg)


def _run(registry, name, args):
    return asyncio.run(registry[name][1](dict(args), None)).payload


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    """The live beads data built into a folder laid out like the data folder: the tool finds the line next to the db."""
    root = tmp_path_factory.mktemp("tool") / "product_literature"
    (root / "beads").mkdir(parents=True)
    shutil.copy(ProductLine("beads").definition, root / "beads" / "catalogue.yaml")
    create([ProductLine("beads")], root / "product_literature.db")
    return root / "product_literature.db"


def test_the_database_is_opened_read_only(db_path):
    registry, module = _load_tool(db_path)
    with pytest.raises(sqlite3.OperationalError):
        sqlite3.connect(f"file:{db_path}?mode=ro", uri=True).execute("CREATE TABLE t (x)")
    assert "mode=ro" in open(module.__file__, encoding="utf-8").read()


def test_every_service_that_loads_the_tool_knows_the_database():
    import yaml

    compose = yaml.safe_load((config.REPO_ROOT / "docker-compose.panda.yml").read_text(encoding="utf-8"))
    paths = {name: (s.get("environment") or {}).get("PANDA_DB_PATH") for name, s in compose["services"].items()}
    assert set(paths.values()) == {"/panda-data/product_literature/product_literature.db"}, paths


# ---------------------------------------------------------------------------
# Understanding the question
# ---------------------------------------------------------------------------

_THREE = ("beads", "slides", "plates")


@pytest.fixture(scope="module")
def three_lines_db(tmp_path_factory):
    """beads, slides and plates of the live data folder with the repository definitions, built once.
    The data folder's definitions may predate line words, so the repository copies are used."""
    if not all(ProductLine(n).folder.is_dir() for n in _THREE):
        pytest.skip("needs product_literature/slides and plates in the data folder")
    data = tmp_path_factory.mktemp("three")
    for name in _THREE:
        live, line = ProductLine(name), ProductLine(name, data=data)
        line.folder.mkdir(parents=True)
        shutil.copy(config.REPO_ROOT / "catalogues" / f"{name}.yaml", line.definition)
        for csv in live.folder.glob("*.csv"):
            shutil.copy(csv, line.folder)
        for folder in (live.build_dir, live.human_extracted_dir):
            if folder.is_dir():
                shutil.copytree(folder, line.folder / folder.name)
    path = data / "product_literature" / "product_literature.db"
    create([ProductLine(n, data=data) for n in _THREE], path)
    return path


@pytest.fixture(scope="module")
def understand(three_lines_db):
    _, tool = _load_tool(three_lines_db)
    conn = tool._connect(str(three_lines_db))
    try:
        defs = tool._definitions(conn)
    finally:
        conn.close()
    return lambda text, line=None: tool._understand(defs, text, line)


_BOTH = {"surface": ["Epoxy", "NHS"]}


@pytest.mark.parametrize("text, line, lines", [
    ("3D-Epoxy slides", None, {"slides": {"surface": ["Epoxy"], "dimensionality": ["3D"]}}),
    ("PolyAn-Deckgläser", None, {"slides": {"format": ["Coverslip"]}}),
    ("Streptavidin-beschichtete Beads", None, {"beads": {"surface": ["Streptavidin"]}}),
    ("NHS-Mikroplatten", None, {"plates": {"surface": ["NHS"]}}),
    ("PolyAn Red4 6,5 µm", None, {"beads": {"dye": ["PolyAn Red4"], "diameter": ["6.5 µm"]}}),
    ("500nm beads", None, {"beads": {"diameter": ["475-525 nm"]}}),  # inside 451-500 too; the closest midpoint wins, as in extract
    ("PS plate", None, {"plates": {"substrate": ["PS plate"]}}),  # longer than the line word "plate" in it
    ("3D-Carboxy beads", None, {"beads": {"surface": ["3D-Carboxy"]}}),  # "Carboxy" inside it is no second value
    ("dreidimensionale Epoxy-Slides", None, {"slides": {"surface": ["Epoxy"], "dimensionality": ["3D"]}}),
    ("zweidimensionale NHS-Mikrotiterplatten", None, {"plates": {"dimensionality": ["2D"], "surface": ["NHS"]}}),
    ("NHS-Objektträgern", None, {"slides": {"surface": ["NHS"]}}),
    ("PolyAn-Deckgläschen", None, {"slides": {"format": ["Coverslip"]}}),
    ("NHS", None, {"slides": {"surface": ["NHS"]}, "plates": {"surface": ["NHS"]}}),  # a value of two lines: both
    ("Epoxy and NHS slides", None, {"slides": _BOTH}),  # every value of an attribute counts
    ("Epoxy, NHS", None, {"slides": _BOTH, "plates": _BOTH}),
    ("Epoxid oder Epoxy slides", None, {"slides": {"surface": ["Epoxy"]}}),  # each value once
    ("6 µm und 10 µm beads", None, {"beads": {"diameter": ["6 µm", "10 µm"]}}),
    ("Mikroplatten", None, {"plates": {}}),  # a line word selects its line and never sets a property
    ("Mikrotiterplatte", None, {"plates": {}}),
    ("slides", None, {"slides": {}}),
    ("glass slides", None, {"slides": {}}),
    ("microparticles", None, {"beads": {}}),
    ("NHS", "plates", {"plates": {"surface": ["NHS"]}}),  # the line argument restricts
    (None, "plates", {"plates": {}}),
    (None, None, {n: {} for n in _THREE}),  # no description: every line
    ("Epoxy beads", None, {"beads": {}}),
    ("Mikroskopie", None, {}),
    ("Mikroskopie beads", None, {"beads": {}}),  # the line argument names its line like a line word
    ("Mikroskopie", "beads", {"beads": {}}),
])
def test_everyday_wording_is_understood(understand, text, line, lines):
    assert understand(text, line)["lines"] == lines


@pytest.mark.parametrize("text, line, key, expected", [
    ("Epoxy and NHS slides", None, "not_understood", ["and"]),
    ("Mikroplatten", None, "line_only", ["plates"]),
    ("Epoxy beads", None, "not_understood", ["Epoxy"]),
    ("Epoxy beads", None, "elsewhere", {"Epoxy": ["plates", "slides"]}),
    ("PolyAn beads", None, "elsewhere", {}),  # a vendor word names nothing
    ("Mikroskopie beads", None, "elsewhere", {}),  # a word no line knows stays only in not_understood
    ("Mikroskopie", None, "not_understood", ["Mikroskopie"]),
    ("Streptavidin-beschichtete Beads", None, "not_understood", ["beschichtete"]),
    ("Streptavidin beads 100 µm", None, "not_understood", ["100 µm"]),  # a size the catalogue lacks, as written
    ("Mikroskopie beads", None, "not_understood", ["Mikroskopie"]),
    ("Mikroskopie", "beads", "not_understood", ["Mikroskopie"]),
    ("Mikroskopie beads", None, "line_only", ["beads"]),
    ("Mikroskopie", "beads", "line_only", ["beads"]),
])
def test_what_names_nothing_is_reported(understand, text, line, key, expected):
    assert understand(text, line)[key] == expected


def test_the_tool_and_the_extractor_agree(three_lines_db, understand):
    from panda_db import extract

    data, compared = three_lines_db.parent.parent, 0
    catalogs = {name: ProductLine(name, data=data).catalog for name in _THREE}
    # A wording that is a line word differs on purpose: the question "slides" selects the line, sets no format.
    line_words = {w for c in catalogs.values() for w in c.line_words}
    for name, catalog in catalogs.items():
        for attr in catalog.attributes.values():
            if attr.kind not in ("text", "diameter"):
                continue
            for wording in {*catalog.values(attr.name), *attr.synonyms}:
                if wording.lower() in line_words:
                    continue
                expected = (extract._find(attr, wording, catalog) or {}).get("catalog")
                found = understand(wording, name)["lines"].get(name, {}).get(attr.name) or [None]
                assert found[0] == expected, (name, attr.name, wording)  # the extractor returns one value
                compared += 1
    assert compared > 100


# ---------------------------------------------------------------------------
# find_papers
# ---------------------------------------------------------------------------

def _find(db, **args) -> dict:
    registry, _ = _load_tool(db)
    return _run(registry, "find_papers", args)


def _rows(found, tier=None) -> list[dict]:
    return [r for name, rows in found["tiers"].items() if tier in (None, name) for r in rows]


def _papers(found, tier=None) -> set[str]:
    return {r["paper"] for r in _rows(found, tier)}


def _stored_as(db, line, attribute, value) -> set[str]:
    """Papers with a mention whose stored catalogue value is `value`, labelled as the tool labels them."""
    return {" ".join(str(x) for x in (a, y) if x) or t for a, y, t in connect(db).execute(
        "SELECT p.first_author, p.year, p.title FROM paper p JOIN mention m ON m.paper_id = p.id "
        "JOIN mention_value v ON v.mention_id = m.id WHERE m.product_line = ? AND v.attribute = ? AND v.catalog = ?",
        (line, attribute, value))}


def test_find_papers_routes_full_text_to_search(three_lines_db):
    registry, _ = _load_tool(three_lines_db)
    description = _panda_yaml()["tools"]["descriptions"]["find_papers"]
    assert "rag_retrieve" in description and "document" in description
    cfg = types.SimpleNamespace(language="en", tools=types.SimpleNamespace(descriptions={"find_papers": description}))
    assert registry["find_papers"][0](cfg)["function"]["description"] == description, "panda.yaml is the one copy"


def test_3d_epoxy_slides_finds_all_fourteen(three_lines_db):
    found = _find(three_lines_db, product="3D-Epoxy slides")
    assert found["understood"] == {"slides": {"surface": ["Epoxy"], "dimensionality": ["3D"]}}
    assert {"Gerdtsson 2016", "Osman 2025"} <= _papers(found, "stated")
    assert found["totals"]["stated"] + found["totals"]["from_product"] == 14, "tiers 1 and 2 are the papers that used it"
    assert all(r["matched"] == {"surface": "Epoxy"} and r["not_stated"] == ["dimensionality"]
               for r in _rows(found, "partly")), "Epoxy slides without a stated dimensionality are possible, not used"
    assert {r["line"] for r in _rows(found)} == {"slides"}


def test_a_product_number_separates_printed_from_possible(three_lines_db):
    found = _find(three_lines_db, product_number="104 00 201", limit=10_000)
    printed, possible = _papers(found, "printed"), _rows(found, "possible")
    assert printed == {"Osman 2025", "Warmt 2021"}
    assert not printed & {r["paper"] for r in possible}
    assert len(possible) == 32 == found["totals"]["possible"]
    sizes = [r["candidate_count"] for r in possible]
    assert sizes == sorted(sizes) and not any("candidate_count" in r for r in _rows(found, "printed"))
    assert all({"number_printed", "matched", "not_stated"}.isdisjoint(r) for r in _rows(found, "printed") + possible), \
        "in a number search these are empty or repeat the tier"
    step = _step(three_lines_db, "find_papers", product_number="104 00 201")
    assert "not_stated" not in step and "number_printed" not in step and "candidate_count" in step
    assert {"number_printed", "matched", "not_stated"} <= set(_rows(_find(three_lines_db, product="3D-Epoxy slides"), "stated")[0])


def test_a_product_number_of_another_line_is_refused(three_lines_db):
    found = _find(three_lines_db, product_number="104 00 201", line="beads")
    assert "slides" in found["error"] and "tiers" not in found


def test_streptavidin_beads_stay_in_beads(three_lines_db):
    found = _find(three_lines_db, product="Streptavidin beads")
    assert list(found["understood"]) == ["beads"]
    assert found["totals"]["stated"] == 19
    assert {r["line"] for r in _rows(found)} == {"beads"}


def test_mtz_is_only_roy(three_lines_db):
    found = _find(three_lines_db, product="MTZ")
    assert _papers(found) == {"Roy 2026"}


def test_nothing_understood_returns_no_papers(three_lines_db):
    found = _find(three_lines_db, product="Mikroskopie")
    assert "error" in found and "tiers" not in found
    assert found["not_understood"] == ["Mikroskopie"] and "rag_retrieve" in found["error"]
    assert all(0 < len(values) <= 3 for attrs in found["attributes"].values() for values in attrs.values())
    assert "surface" in found["attributes"]["slides"]


def test_unknown_words_without_a_property_never_give_the_whole_line(three_lines_db):
    for found, line in ((_find(three_lines_db, product="Mikroskopie", line="slides"), "slides"),
                        (_find(three_lines_db, product="Mikroskopie beads"), "beads")):
        assert "Mikroskopie" in found["error"] and "rag_retrieve" in found["error"] and "tiers" not in found
        assert list(found["attributes"]) == [line], "the searched line's properties"




def test_a_property_with_unknown_words_still_finds_papers(three_lines_db):
    found = _find(three_lines_db, product="Streptavidin Mikroskopie beads")
    assert "error" not in found and found["not_understood"] == ["Mikroskopie"]
    assert found["totals"]["stated"] == 19
    assert "Not used as a filter: Mikroskopie." in found["note"]
    assert "Not used as a filter" not in _find(three_lines_db, product="Streptavidin beads")["note"]


@pytest.mark.parametrize("tool, args", [("find_papers", {}), ("count_papers", {"group_by": "year"}),
                                        ("lookup_product", {})])
def test_a_size_the_catalogue_lacks_is_named_as_not_used(three_lines_db, tool, args):
    registry, _ = _load_tool(three_lines_db)
    found = _run(registry, tool, {**args, "product": "Streptavidin beads 100 µm"})
    assert found["not_understood"] == ["100 µm"] and "Not used as a filter: 100 µm." in found["note"]


def test_a_named_line_without_a_property_next_to_one_with_values_is_refused(three_lines_db):
    for found in (_find(three_lines_db, product="NHS slides and beads"),
                  _count(three_lines_db, group_by="line", product="NHS beads and slides")):
        assert "beads: no property understood" in found["error"] and "tiers" not in found and "counts" not in found
    assert "error" not in _find(three_lines_db, product="Streptavidin beads and slides")
    assert _find(three_lines_db, product="slides and beads")["error"].startswith("not understood: and"), "Task 4 ruling"


def test_dreidimensional_is_3d(three_lines_db):
    assert _find(three_lines_db, product="dreidimensionale Epoxy-Slides")["totals"] == \
        _find(three_lines_db, product="3D-Epoxy slides")["totals"]


@pytest.mark.parametrize("args, ok", [
    ({"product": "NHS", "year_from": ""}, True), ({"product": "NHS", "year_to": "", "limit": ""}, True),
    ({"product": "NHS", "year_from": "seit 2020"}, False), ({"product": "NHS", "limit": "zwei"}, False),
    ({"product": ["NHS", "Epoxy"]}, False), ({"product": "NHS", "line": ["slides"]}, False)])
def test_bad_arguments_never_crash_a_turn(three_lines_db, args, ok):
    found = _find(three_lines_db, **args)
    assert ("error" not in found) == ok
    if ok:
        assert found["totals"] == _find(three_lines_db, product="NHS")["totals"], "an empty string is no filter"


def test_a_word_of_another_line_is_refused(three_lines_db):
    found = _find(three_lines_db, product="Epoxy beads")
    assert "Epoxy" in found["error"] and "slides" in found["error"] and "tiers" not in found


def test_vendor_words_name_nothing_and_never_block(three_lines_db):
    found = _find(three_lines_db, product="PolyAn beads")
    assert "error" not in found and found["not_understood"] == []
    assert found["understood"] == {"beads": {}} and found["totals"]["stated"] == 78, "the whole bead line"
    found = _find(three_lines_db, product="PolyAn-Deckgläser")
    assert found["understood"] == {"slides": {"format": ["Coverslip"]}} and found["not_understood"] == []


def test_a_line_word_alone_means_the_whole_line(three_lines_db):
    found = _find(three_lines_db, product="Mikroplatten")
    assert found["understood"] == {"plates": {}} and found["totals"]["stated"] == 5


def test_an_unknown_line_is_refused(three_lines_db):
    found = _find(three_lines_db, product="NHS", line="widgets")
    assert all(name in found["error"] for name in _THREE) and "tiers" not in found


def test_unknown_product_number_is_named(three_lines_db):
    found = _find(three_lines_db, product_number="106 12 345")
    assert "106 12 345" in found["error"] and "tiers" not in found


def test_values_of_two_lines_are_reported_per_line(three_lines_db):
    found = _find(three_lines_db, product="NHS")
    assert set(found["understood"]) == {"slides", "plates"}
    assert {r["line"] for r in _rows(found)} == {"slides", "plates"}
    both = _find(three_lines_db, product="NHS slides and plates")
    assert set(both["understood"]) == {"slides", "plates"} and _papers(both) == _papers(found)


def test_carboxy_beads_include_3d_carboxy(three_lines_db):
    found = _find(three_lines_db, product="Carboxy beads")
    stated = _papers(found, "stated")
    assert _stored_as(three_lines_db, "beads", "surface", "3D-Carboxy") <= stated
    assert _stored_as(three_lines_db, "beads", "surface", "Carboxy") <= stated


def test_3d_carboxy_puts_undecided_mentions_in_partly(three_lines_db):
    found = _find(three_lines_db, product="3D-Carboxy beads")
    three_d = _stored_as(three_lines_db, "beads", "surface", "3D-Carboxy")
    assert three_d <= _papers(found, "stated")
    partly = _rows(found, "partly")
    assert partly and _papers(found, "partly") <= _stored_as(three_lines_db, "beads", "surface", "Carboxy") - three_d
    assert all(r["matched"] == {"surface": "Carboxy"} and r["not_stated"] for r in partly)
    assert "Atiyas 2025" in _papers(found, "from_product"), "prints 105-12-011, a 3D-Carboxy product"
    assert all(r["matched"] == {"surface": "3D-Carboxy"} and r["not_stated"] == ["surface"]
               for r in _rows(found, "from_product")), "from_product shows the product's value"


def test_a_result_is_cut_at_the_default(three_lines_db):
    _, tool = _load_tool(three_lines_db)
    found, everything = _find(three_lines_db), _find(three_lines_db, limit=10_000)
    assert found["listed"] == tool._LIMIT == len(_rows(found)) < sum(found["totals"].values())
    assert _rows(found) == _rows(everything)[:tool._LIMIT], "the first rows of the ranked list"
    assert found["totals"] == everything["totals"], "the totals count every paper"
    assert found["total"] == sum(found["totals"].values()) == everything["listed"], \
        "one number for the total: the model read listed as the total when it had to add the tiers (run 8, Q26)"


def test_limit_sets_the_rows(three_lines_db):
    assert len(_rows(_find(three_lines_db, limit=5))) == 5
    everything = _find(three_lines_db, limit=10_000)
    assert everything["listed"] == len(_rows(everything)) == sum(everything["totals"].values())


@pytest.mark.parametrize("limit", [0, -3, ""])
def test_limit_below_one_or_empty_is_the_default(three_lines_db, limit):
    _, tool = _load_tool(three_lines_db)
    found = _find(three_lines_db, limit=limit)
    assert found["listed"] == len(_rows(found)) == min(tool._LIMIT, sum(found["totals"].values()))


def test_limit_in_words_is_invalid(three_lines_db):
    assert "limit" in _find(three_lines_db, product="NHS", limit="zwanzig")["error"]


def test_every_listed_row_has_page_and_quote(three_lines_db):
    for args in ({}, {"limit": 50}):
        rows = _rows(_find(three_lines_db, product="slides", **args))
        assert len(rows) > 10 and all("page" in r and r["quote"] for r in rows), "the row shape never depends on the size"


def test_the_step_shows_listed_of_total_per_tier(three_lines_db):
    totals = _find(three_lines_db, product="3D-Epoxy slides", limit=10_000)["totals"]
    first, second = [t for t, n in totals.items() if n][:2]
    step = _step(three_lines_db, "find_papers", product="3D-Epoxy slides", limit=totals[first])
    assert f"**{first}**: {totals[first]} of {totals[first]}" in step
    assert f"**{second}**: 0 of {totals[second]}" in step, "a tier cut to nothing stays visible"


def test_page_is_gone_and_limit_has_a_default(three_lines_db):
    registry, tool = _load_tool(three_lines_db)
    for name in _FOUR:
        props = _schema(registry, name)["function"]["parameters"]["properties"]
        assert "page" not in props
        assert ("limit" in props) == (name in ("find_papers", "lookup_product")), name
        assert props.get("limit", {"default": tool._LIMIT})["default"] == tool._LIMIT


def test_candidates_are_cut_and_counted(three_lines_db, monkeypatch):
    registry, tool = _load_tool(three_lines_db)
    monkeypatch.setattr(tool, "_LIMIT", 2)
    result = asyncio.run(registry["describe_paper"][1]({"paper": "protein"}, None))
    assert result.payload["listed"] == len(result.payload["candidates"]) == 2 < result.payload["matches"]
    assert f"2 of {result.payload['matches']} papers" in result.step_output


def test_lookup_values_cover_every_matching_product(three_lines_db):
    found = _lookup(three_lines_db, product="slides")["lines"]["slides"]
    conn = sqlite3.connect(three_lines_db)
    surfaces = dict(conn.execute("SELECT v.value, count(*) FROM product p JOIN product_value v ON v.product_id = p.id "
                                 "WHERE p.product_line = 'slides' AND v.attribute = 'surface' GROUP BY 1"))
    conn.close()
    assert found["listed"] == len(found["products"]) < found["total"]
    assert found["values"]["surface"] == surfaces, "the overview is never cut"
    assert "every value of the matching products" in _panda_yaml()["tools"]["descriptions"]["lookup_product"]
    step = _step(three_lines_db, "lookup_product", product="slides")
    assert f"**slides**: {found['listed']} of {found['total']} products" in step and all(s in step for s in surfaces)


def test_lookup_cuts_per_line(three_lines_db):
    lines = _lookup(three_lines_db, product="Carboxy", limit=5)["lines"]
    assert len(lines) > 1 and all(len(r["products"]) == r["listed"] == min(5, r["total"]) for r in lines.values()), \
        "a cut across lines would drop whole lines"


def test_the_line_choices_come_from_the_database(three_lines_db, tmp_path):
    db = tmp_path / "product_literature.db"
    shutil.copy(three_lines_db, db)
    (tmp_path / "extra").mkdir()
    (tmp_path / "extra" / "catalogue.yaml").write_text("line: extra\n", encoding="utf-8")
    registry, _ = _load_tool(db)
    lines = _schema(registry, "find_papers")["function"]["parameters"]["properties"]["line"]["enum"]
    assert lines == ["beads", "plates", "slides"], "a definition whose CSV is missing is not in the database"


def test_function_words_and_whole_wordings_are_not_reported_as_unused(three_lines_db):
    assert _find(three_lines_db, product="Streptavidin-Beads mit 6,5 µm")["not_understood"] == []
    assert _find(three_lines_db, product="3D-Epoxy-Objektträger aus Glas")["not_understood"] == []
    wells = _count(three_lines_db, group_by="year", product="96-Well-Platten")
    assert wells["understood"] == {"plates": {"wells": ["96"]}} and wells["not_understood"] == []
    assert _find(three_lines_db, product="NHS slides with Blubber")["not_understood"] == ["Blubber"], "an unknown word is still named"


def test_the_step_tables_number_their_rows(three_lines_db):
    lines = [l for l in _step(three_lines_db, "find_papers", product="slides", limit=3).splitlines() if l.startswith("| ")]
    assert lines[0].startswith("| # | paper |")
    assert [l.split("|")[1].strip() for l in lines[2:]] == ["1", "2", "3"], "each table counts from 1, up to k of k of n"
    assert _step(three_lines_db, "count_papers", group_by="year", line="slides").startswith("| # | line |")
    assert "#" not in json.dumps(_find(three_lines_db, product="slides", limit=3)["tiers"]), "the numbers are for the user only"


def test_counts_are_never_cut(three_lines_db):
    counts = _count(three_lines_db, group_by="journal")["counts"]
    conn = sqlite3.connect(three_lines_db)
    for line, keys in counts.items():
        journals = {j or "unknown" for (j,) in conn.execute(
            "SELECT DISTINCT p.journal FROM paper p JOIN mention m ON m.paper_id = p.id WHERE m.product_line = ?", (line,))}
        assert set(keys) == journals, line
    conn.close()




def test_years_filter_and_order_newest_first(three_lines_db):
    rows = _rows(_find(three_lines_db, year_from=2025))
    years = [int(r["paper"].split()[-1]) for r in rows]
    assert years and min(years) >= 2025 and years == sorted(years, reverse=True) and years[0] == 2026
    assert {int(r["paper"].split()[-1]) for r in _rows(_find(three_lines_db, year_to=2016))} <= set(range(2016 + 1))


def test_rows_carry_the_index_file_name(three_lines_db):
    rows = _rows(_find(three_lines_db, product="slides"))
    assert rows and all(r["file"].endswith(".pdf") for r in rows)




# ---------------------------------------------------------------------------
# describe_paper
# ---------------------------------------------------------------------------

def _describe(db, paper) -> dict:
    registry, _ = _load_tool(db)
    return _run(registry, "describe_paper", {"paper": paper})


def test_describe_warmt_2021(three_lines_db):
    found = _describe(three_lines_db, "Warmt et al. (2021)")
    assert found["matches"] == 1 and "candidates" not in found
    paper = found["paper"]
    assert paper["year"] == 2021 and paper["file"].endswith(".pdf") and paper["doi"]
    slides = [m for m in paper["mentions"] if m["number_printed"] and m["line"] == "slides"]
    assert slides, "the slides mention with the printed product number"
    m = slides[0]
    assert m["values"]["product_number"][0]["raw"] == "104 00 201"
    assert m["values"]["surface"][0]["catalog"] == "Epoxy" and m["values"]["dimensionality"][0]["catalog"] == "3D"
    assert m["source"] and m["page"] and m["quote"] and "candidate_count" in m


def test_an_ambiguous_reference_lists_candidates(three_lines_db):
    found = _describe(three_lines_db, "Warmt")
    assert "paper" not in found and found["matches"] == len(found["candidates"]) >= 3
    assert {"Warmt 2021", "Warmt 2022", "Warmt 2023"} <= {c["paper"] for c in found["candidates"]}
    assert all(c["file"] is None or c["file"].endswith(".pdf") for c in found["candidates"])


def test_a_doi_finds_the_paper(three_lines_db):
    doi = connect(three_lines_db).execute(
        "SELECT doi FROM paper WHERE first_author = 'Warmt' AND year = 2021 AND doi IS NOT NULL").fetchone()[0]
    for written in (doi, doi.upper(), f"https://doi.org/{doi}"):
        found = _describe(three_lines_db, written)
        assert found["matches"] == 1 and found["paper"]["doi"] == doi and found["paper"]["year"] == 2021


@pytest.mark.parametrize("written, author, year", [
    ("Di Natale 2024", "Di Natale", 2024), ("Murali Mahadevan 2026", "Murali Mahadevan", 2026),
    ("Leviatan Ben-Arye", "Leviatan Ben-Arye", 2017), ("Kleine-Brüggeney 2021", "Kleine\u2010Brüggeney", 2021),
    ("Röckendorf 2024", "Röckendorf", 2024), ("Rockendorf 2024", "Röckendorf", 2024),
    ("Roeckendorf 2024", "Röckendorf", 2024), ("das Paper von Warmt 2021", "Warmt", 2021)])
def test_describe_finds_the_first_author_however_written(three_lines_db, written, author, year):
    doi = connect(three_lines_db).execute(
        "SELECT doi FROM paper WHERE first_author = ? AND year = ?", (author, year)).fetchone()[0]
    found = _describe(three_lines_db, written)
    assert found["matches"] == 1 and found["paper"]["doi"] == doi


def test_a_value_without_catalogue_match_shows_as_written_in_the_step(three_lines_db):
    step = _step(three_lines_db, "describe_paper", paper="Abdukhakimova 2021")
    assert "dye: Red 550" in step and "None" not in step


def test_an_unknown_paper_says_so(three_lines_db):
    found = _describe(three_lines_db, "Nobody 1999")
    assert found["matches"] == 0 and found["message"] and "paper" not in found and "candidates" not in found


def test_a_year_nobody_has_gives_candidates_not_the_wrong_paper(three_lines_db):
    found = _describe(three_lines_db, "Warmt 2019")
    assert "paper" not in found and "2019" in found["message"]
    assert {"Warmt 2021", "Warmt 2022", "Warmt 2023"} <= {c["paper"] for c in found["candidates"]}


def test_title_words_tell_apart_papers_of_one_author_and_year(three_lines_db, tmp_path):
    db = tmp_path / "twins.db"
    shutil.copy(three_lines_db, db)
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO paper (doi, title, year, first_author) "
                     "SELECT '10.0/zebra', 'Zebra striping of beads', year, first_author FROM paper "
                     "WHERE first_author = 'Warmt' AND year = 2021")
    both = _describe(db, "Warmt 2021")
    assert "paper" not in both and both["matches"] == 2 and "title words" in both["message"]
    assert _describe(db, "Warmt 2021 zebra")["paper"]["title"] == "Zebra striping of beads"
    assert _describe(db, "Warmt zebra")["paper"]["title"] == "Zebra striping of beads"


# ---------------------------------------------------------------------------
# count_papers and lookup_product
# ---------------------------------------------------------------------------

def _count(db, **args) -> dict:
    registry, _ = _load_tool(db)
    return _run(registry, "count_papers", args)


def _lookup(db, **args) -> dict:
    registry, _ = _load_tool(db)
    return _run(registry, "lookup_product", args)


def test_count_per_year_and_line(three_lines_db):
    slides = _count(three_lines_db, group_by="year", line="slides")
    assert slides["counts"]["slides"]["2021"] == 16
    assert _count(three_lines_db, group_by="year", line="plates")["counts"]["plates"]["2019"] == 1
    per_line = _count(three_lines_db, group_by="line")["counts"]
    assert set(per_line) == {"beads", "slides", "plates"} and per_line["slides"]["slides"] == slides["total"]["slides"]


def test_count_by_dimensionality_uses_stated_values(three_lines_db):
    counts = _count(three_lines_db, group_by="dimensionality", line="slides")["counts"]["slides"]
    assert counts == {"3D": 29, "2D": 22}


def test_count_needs_group_by_and_reads_any_case(three_lines_db):
    registry, _ = _load_tool(three_lines_db)
    assert _schema(registry, "count_papers")["function"]["parameters"]["required"] == ["group_by"]
    assert _count(three_lines_db, group_by=" Surface ", line="Slides ") == _count(three_lines_db, group_by="surface", line="slides")
    assert "error" not in _find(three_lines_db, product="NHS", line="Slides")


def test_count_gives_the_distinct_papers_across_lines(three_lines_db):
    found = _count(three_lines_db, group_by="line", product="NHS")
    totals = _find(three_lines_db, product="NHS")["totals"]
    assert found["papers"] == totals["stated"] + totals["from_product"] and set(found["total"]) == {"slides", "plates"}


def test_count_rejects_an_unknown_group(three_lines_db):
    found = _count(three_lines_db, group_by="colour")
    assert "error" in found and all(k in found["error"] for k in ("year", "journal", "line", "dimensionality"))


def test_count_by_a_product_number_never_counts_possible_papers(three_lines_db):
    printed = _find(three_lines_db, product_number="104 00 201")
    found = _count(three_lines_db, group_by="year", product_number="104 00 201")
    assert sum(found["counts"]["slides"].values()) == printed["totals"]["printed"] == found["total"]["slides"]
    assert found["possible_total"]["slides"] == printed["totals"]["possible"]


def test_count_keeps_partly_papers_out_of_the_groups(three_lines_db):
    found = _count(three_lines_db, group_by="year", product="3D-Carboxy beads")
    stated = _find(three_lines_db, product="3D-Carboxy beads")["totals"]
    assert found["partly_total"]["beads"] == stated["partly"] and found["total"]["beads"] == stated["stated"] + stated["from_product"]


def test_lookup_a_product_number(three_lines_db):
    found = _lookup(three_lines_db, product_number="10512011")
    assert found["product"]["line"] == "beads" and found["product"]["title"].startswith("11µm, 3D-Carboxy, dual color encoded PMMA Beads")
    assert "error" in _lookup(three_lines_db, product_number="106 12 345")


def test_lookup_by_description(three_lines_db):
    found = _lookup(three_lines_db, product="3D-NHS slides")["lines"]["slides"]
    assert found["understood"] == {"surface": ["NHS"], "dimensionality": ["3D"]}
    assert 0 < len(found["products"]) <= 20 and found["total"] >= len(found["products"])
    conn = connect(three_lines_db)
    for p in found["products"]:
        values = {(a, v) for a, v in conn.execute("SELECT attribute, value FROM product_value WHERE product_id = ?", (p["id"],))}
        assert {("surface", "NHS"), ("dimensionality", "3D")} <= values


def test_count_names_the_lines_without_the_property(three_lines_db):
    found = _count(three_lines_db, group_by="diameter")
    assert list(found["counts"]) == ["beads"] and "plates and slides have no property diameter; only beads is counted" in found["note"]


def test_count_by_a_property_no_searched_line_has_is_an_error(three_lines_db):
    found = _count(three_lines_db, group_by="diameter", line="slides")
    assert "error" in found and "dimensionality" in found["error"] and "diameter" not in found["error"].split("valid:")[1]


def test_count_unions_the_values_of_a_papers_mentions(three_lines_db):
    found = _count(three_lines_db, group_by="diameter", line="beads")
    conn = connect(three_lines_db)
    # papers whose beads mentions state two different diameters: each counts under both
    multi = conn.execute(
        "SELECT COUNT(*) FROM (SELECT m.paper_id FROM mention m JOIN mention_value v ON v.mention_id = m.id "
        "WHERE m.product_line = 'beads' AND v.attribute = 'diameter' AND v.catalog IS NOT NULL "
        "GROUP BY m.paper_id HAVING COUNT(DISTINCT v.catalog) > 1)").fetchone()[0]
    assert multi > 0
    distinct = conn.execute(
        "SELECT COUNT(*) FROM (SELECT DISTINCT m.paper_id, v.catalog FROM mention m JOIN mention_value v ON v.mention_id = m.id "
        "WHERE m.product_line = 'beads' AND v.attribute = 'diameter' AND v.catalog IS NOT NULL)").fetchone()[0]
    papers = conn.execute(
        "SELECT COUNT(DISTINCT m.paper_id) FROM mention m JOIN mention_value v ON v.mention_id = m.id "
        "WHERE m.product_line = 'beads' AND v.attribute = 'diameter' AND v.catalog IS NOT NULL").fetchone()[0]
    assert sum(found["counts"]["beads"].values()) == distinct == papers + conn.execute(
        "SELECT SUM(n - 1) FROM (SELECT COUNT(DISTINCT v.catalog) n FROM mention m JOIN mention_value v ON v.mention_id = m.id "
        "WHERE m.product_line = 'beads' AND v.attribute = 'diameter' AND v.catalog IS NOT NULL GROUP BY m.paper_id)").fetchone()[0]


# ---------------------------------------------------------------------------
# The chat: panda.yaml enables exactly the registered tools
# ---------------------------------------------------------------------------

_FOUR = {"find_papers", "describe_paper", "count_papers", "lookup_product"}
_TEMPLATE_TOOLS = {"search", "list_documents", "fetch_document", "expand_context", "verify_claim"}


def _panda_yaml() -> dict:
    import yaml

    return yaml.safe_load((config.REPO_ROOT / "chainlit_tool" / "panda.yaml").read_text(encoding="utf-8"))


def test_the_chat_enables_exactly_the_registered_tools(three_lines_db):
    registry, _ = _load_tool(three_lines_db)
    tools = _panda_yaml()["tools"]
    assert set(tools["enabled"]) == _TEMPLATE_TOOLS | _FOUR
    assert _FOUR <= set(registry)
    assert set(tools["descriptions"]) == set(tools["enabled"]) - {"search"}


def test_no_tool_per_line_is_registered(three_lines_db):
    registry, _ = _load_tool(three_lines_db)
    assert set(registry) == _FOUR
    assert not any(name.startswith("search_") for name in registry)


def test_the_starter_questions_ask_about_things_that_exist(three_lines_db):
    assert _describe(three_lines_db, "Warmt et al. (2021)")["matches"] == 1
    assert _lookup(three_lines_db, product_number="104 00 201")["product"]["title"]
    questions = _panda_yaml()["prompt"]["starter_questions"]
    assert len(questions["de"]) == len(questions["en"]) == 5


@pytest.mark.parametrize("change, needles", [
    ("DROP TABLE line_word", ("older than the tool", "make update")),
    ("DELETE FROM line_word", ("definitions predate the tool", "make check", "differs", "make update"))])
@pytest.mark.parametrize("name, args", [
    ("find_papers", {"product": "epoxy"}), ("describe_paper", {"paper": "Warmt"}),
    ("count_papers", {"group_by": "year"}), ("lookup_product", {"product": "epoxy"})])
def test_a_database_older_than_the_tool_says_what_to_run(db_path, tmp_path, name, args, change, needles):
    old = tmp_path / "old.db"
    shutil.copy(db_path, old)
    conn = sqlite3.connect(old)
    conn.execute(change)
    conn.commit()
    conn.close()
    registry, _ = _load_tool(old)
    error = _run(registry, name, args)["error"]
    assert all(n in error for n in needles), error


def _step(db, name, **args):
    registry, _ = _load_tool(db)
    return asyncio.run(registry[name][1](dict(args), None)).step_output


def test_describe_paper_shows_its_mentions_in_the_step(three_lines_db):
    step = _step(three_lines_db, "describe_paper", paper="Warmt et al. (2021)")
    quote = _describe(three_lines_db, "Warmt et al. (2021)")["paper"]["mentions"][0]["quote"]
    assert quote[:30] in step
    assert "Warmt 2022" in _step(three_lines_db, "describe_paper", paper="Warmt")


def test_count_papers_shows_the_counts_in_the_step(three_lines_db):
    step = _step(three_lines_db, "count_papers", group_by="year", line="slides")
    assert "| slides | 2021 | 16 |" in step


def test_lookup_product_shows_the_product_in_the_step(three_lines_db):
    title = _lookup(three_lines_db, product_number="104 00 201")["product"]["title"]
    assert title in _step(three_lines_db, "lookup_product", product_number="104 00 201")
    assert "products" in _step(three_lines_db, "lookup_product", product="3D-Epoxy slides")


def test_the_step_tables_link_the_doi_and_leave_out_the_file(three_lines_db):
    row = next(r for rs in _find(three_lines_db, product="3D-Epoxy slides")["tiers"].values() for r in rs)
    assert row["file"] and row["doi"], "the model keeps the file for rag_retrieve"
    for step in (_step(three_lines_db, "find_papers", product="3D-Epoxy slides"), _step(three_lines_db, "describe_paper", paper="Warmt")):
        assert "| file |" not in step and ".pdf" not in step, "a file name tells the user nothing"
        assert "](https://doi.org/10." in step
    _, module = _load_tool(three_lines_db)
    assert module._doi_link("10.1016/S0022-2836(05)80360-2") == "[10.1016/S0022-2836(05)80360-2](https://doi.org/10.1016/S0022-2836%2805%2980360-2)"
    assert module._doi_link(None) is None


def test_a_printed_number_in_no_catalogue_finds_the_papers_that_print_it(three_lines_db):
    found = _find(three_lines_db, product_number="10670009")
    assert found["totals"] == {"printed": found["totals"]["printed"], "possible": 0} and found["totals"]["printed"] >= 1
    assert "in no current PolyAn catalogue; the papers print it" in found["note"]
    assert _find(three_lines_db, product_number="10670009", line="slides")["error"]
    assert _count(three_lines_db, group_by="year", product_number="10670009")["total"]["beads"] == found["totals"]["printed"]


def test_an_unknown_number_nobody_prints_is_still_an_error(three_lines_db):
    assert "in no PolyAn catalogue" in _find(three_lines_db, product_number="99999999")["error"]


def test_lookup_of_an_unlisted_printed_number_points_to_find_papers(three_lines_db):
    error = _lookup(three_lines_db, product_number="10670009")["error"]
    assert "find_papers" in error and "papers print it" in error


# ---------------------------------------------------------------------------
# The full-text tool is called rag_retrieve; the chat uses a fixed system prompt
# ---------------------------------------------------------------------------

def test_find_papers_has_no_topic_and_names_the_fulltext_tool(three_lines_db):
    registry, _ = _load_tool(three_lines_db)
    schema = registry["find_papers"][0](types.SimpleNamespace(language="de", tools=types.SimpleNamespace(descriptions={})))
    assert "topic" not in schema["function"]["parameters"]["properties"], "an argument that filters nothing reads as a filter"
    assert "rag_retrieve" in _run(registry, "find_papers", {"product": "Mikroskopie"})["error"]
    cfg = types.SimpleNamespace(language="de", tools=types.SimpleNamespace(descriptions={}), tool=types.SimpleNamespace(name="my_search"))
    registry["find_papers"][0](cfg)
    assert "my_search" in _run(registry, "find_papers", {"product": "Mikroskopie"})["error"]
    registry["find_papers"][0](types.SimpleNamespace(language="de", tools=types.SimpleNamespace(descriptions={})))


def test_no_model_facing_text_names_a_tool_search():
    import re

    text = (config.REPO_ROOT / "chainlit_tool" / "panda.yaml").read_text(encoding="utf-8")
    descriptions = _panda_yaml()["tools"]["descriptions"]
    prompt = _system_prompt()
    source = (config.REPO_ROOT / "chainlit_tool" / "panda_db.py").read_text(encoding="utf-8")
    for body in [*descriptions.values(), prompt, source]:
        assert not re.search(r"`search`|\bsearch '|then search\b|call search\b", body), "the tool is rag_retrieve"
    assert "enabled: [search," in text


def _system_prompt() -> str:
    path = config.REPO_ROOT / "chainlit_tool" / _panda_yaml()["prompt"]["system_prompt_path"]
    assert path.is_file()
    return path.read_text(encoding="utf-8")


def test_the_fixed_system_prompt_routes_between_the_tools():
    prompt = _system_prompt()
    assert all(name in prompt for name in _FOUR | {"rag_retrieve"})
    assert "Always call the retrieval tool first" not in prompt and "zwingend zuerst" not in prompt
    assert "Anschlussfragen:" in prompt and "–" not in prompt and "—" not in prompt
    assert "Not used as a filter" in prompt, "the prompt tells the model to report the words the tool did not filter by"
    assert "language of the question (German or English), including the follow-up questions" in prompt
    assert "passage from `rag_retrieve`" in prompt and "database tools have no passage, so they get no token" in prompt, "passages carry the Source token, database results none: the source panel shows passages only"
    assert "author and year" not in prompt, "an author-year format in the prompt gets copied onto passages"
    assert "address the user with du, never Sie" in prompt and "exactly as the tools output them" in prompt
    assert '("' not in prompt, "no sentence for the model to copy: it continues in that sentence's language"
    assert "in the user's voice" in prompt and "sends it as the user's message" in prompt, "a clicked follow-up is the user's next message"
    assert "both numbers" in prompt and "`listed`" in prompt, "a cut list is reported with its total"
    assert "larger `limit`" not in prompt and "pass `limit`" not in prompt.lower(), "naming a call makes the model make it (run 7)"


def test_the_properties_belong_in_product(three_lines_db):
    descriptions = _panda_yaml()["tools"]["descriptions"]
    registry, _ = _load_tool(three_lines_db)
    for name in ("find_papers", "count_papers"):
        assert "line alone" not in descriptions[name], \
            "naming the line-only call made the model use it for property questions (run 16)"
        product = _schema(registry, name)["function"]["parameters"]["properties"]["product"]["description"]
        assert "also when line is set" in product, "the model passed line: slides and dropped 'amino'"
    assert _panda_yaml()["prompt"]["auto_generate"] is False, "a missing prompt file never falls back to a generated one"


def test_model_facing_text_is_english():
    import re

    german = re.compile(r"\b(der|die|das|und|nicht|ist|mit|ein|eine|oder|nutze|frage)\b", re.IGNORECASE)
    for body in [_system_prompt(), *_panda_yaml()["tools"]["descriptions"].values()]:
        assert not german.findall(body), "a German prompt pulls English questions into German answers"


def test_the_prompts_citation_token_is_the_one_the_template_parses():
    import re

    prompt = _system_prompt()
    assert "citation" not in _panda_yaml() and "Source N: <section> (S.<page>)" in prompt and "Quelle N" not in prompt
    # the template's citation_token_regex for token_word "Source" (citations.py), copied: the template is not importable here
    regex = re.compile(r"Source\s+(\d+)\s*:\s*(.+?)\s*\((?:p\.|S\.|Seite|page)\s*([\d–\-]+)\)", re.IGNORECASE)
    example = re.search(r"e\.g\. (Source 1:[^)]*\))", prompt).group(1)
    assert regex.fullmatch(example)
