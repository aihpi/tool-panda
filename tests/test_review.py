"""One reading per paper: precedence, the human file, the backlog, the draft. On a temporary data folder."""

import json

import pytest

from panda_db import config, review
from panda_db.config import ProductLine
from panda_db.db import connect, create
from tests.conftest import beads_line

POP = {"page": 2, "quote": "PolyAn streptavidin beads (6.5 µm)", "vendor": "PolyAn",
       "product_number": None, "diameter": {"raw": "6.5 µm", "catalog": "6.5 µm"}, "dye": None,
       "surface": {"raw": "streptavidin", "catalog": "Streptavidin", "family": "Streptavidin", "is_3d": False},
       "candidate_products": ["10512011"], "candidate_count": 1, "source": "model"}


LINE: ProductLine
DB = None


@pytest.fixture
def data(tmp_path, monkeypatch):
    global LINE, DB
    LINE, DB = beads_line(tmp_path), tmp_path / "x.db"
    dirs = {"METADATA_DIR": LINE.metadata_dir, "EXTRACTED_DIR": LINE.extracted_dir,
            "LLM_EXTRACTED_DIR": LINE.llm_extracted_dir, "HUMAN_EXTRACTED_DIR": LINE.human_extracted_dir}
    for folder in dirs.values():
        folder.mkdir(parents=True)

    def paper(stem, model=(), rule=(), human=None, doi=None):
        (dirs["METADATA_DIR"] / f"{stem}.json").write_text(json.dumps(
            {"stem": stem, "doi": doi or f"10.1/{stem}", "title": stem, "year": 2020, "journal": None,
             "first_author": None}), encoding="utf-8")
        for attr, pops in (("LLM_EXTRACTED_DIR", model), ("EXTRACTED_DIR", rule)):
            (dirs[attr] / f"{stem}.json").write_text(json.dumps({"document": stem, "populations": list(pops)}),
                                                       encoding="utf-8")
        if human is not None:
            text = human if isinstance(human, str) else json.dumps(human)
            (dirs["HUMAN_EXTRACTED_DIR"] / f"{stem}.json").write_text(text, encoding="utf-8")
    return paper


def _mentions(stem):
    conn = connect(DB)
    return conn.execute("SELECT m.source, m.diameter_catalog, m.candidate_count, m.note, m.diameter_raw, "
                        "m.product_number_raw FROM mention_beads m "
                        "JOIN evidence e ON e.mention_id = m.id WHERE e.source_file = ?", (stem,)).fetchall()


def test_one_reading_per_paper_in_order_human_model_rule(data):
    rule = {**POP, "source": "rule"}
    data("both", model=[POP], rule=[rule, rule])
    data("rule_only", model=[], rule=[rule])
    data("neither", model=[], rule=[])
    data("finished", model=[POP], human={"reviewed_by": "AB", "populations": []})
    data("draft", model=[POP], human={"reviewed_by": None, "populations": []})
    data("blank", model=[POP], human={"reviewed_by": "  ", "populations": []})
    create([LINE], DB)
    assert [r[0] for r in _mentions("both")] == ["model"]
    assert [r[0] for r in _mentions("rule_only")] == ["rule"]
    assert _mentions("neither") == [] and _mentions("finished") == []
    assert [r[0] for r in _mentions("draft")] == ["model"], "an unfinished draft does not count yet"
    assert [r[0] for r in _mentions("blank")] == ["model"], "blank initials do not finish a review"


def test_human_values_are_kept_and_missing_catalog_values_filled(data):
    catalog = LINE.catalog
    data("p", human={"reviewed_by": "AB", "populations": [
        {"page": 1, "quote": "q", "diameter": {"raw": "6.5 µm"}, "surface": {"raw": "carboxylated"}},
        {"page": 1, "quote": "q", "diameter": {"raw": "9.6 μm", "catalog": None}, "notes": "off catalog"},
        {"page": 1, "quote": "q", "product_number": {"raw": "10512011"}},
    ]})
    create([LINE], DB)
    rows = {r[4] or r[5]: r for r in _mentions("p")}
    assert rows["6.5 µm"][1] == "6.5 µm", "raw only: catalog filled"
    assert rows["6.5 µm"][2] == len(catalog.matching(surface="Carboxy", diameter="6.5 µm")) + len(
        catalog.matching(surface="3D-Carboxy", diameter="6.5 µm")), "'carboxylated' is ambiguous: both variants"
    assert rows["9.6 μm"][1] is None and rows["9.6 μm"][3] == "off catalog", "a catalog null written by hand stays"
    assert rows["10512011"][2] == 1, "a catalog product number pins one candidate"
    assert all(r[0] == "human" for r in rows.values())


def test_broken_human_file_is_reported_and_the_machine_reading_used(data, capsys):
    data("p", model=[POP], human="{not json")
    data("q", model=[POP], human={"reviewed_by": "AB", "populations": [{"page": "3", "quote": "x"}]})
    data("typo", model=[POP], human={"reviewed_by": "AB", "populations": [
        {"page": 1, "quote": "x", "diameter": {"raw": "6.5 µm", "catalog": "6,5 µm"}}]})
    create([LINE], DB)
    out = capsys.readouterr().out
    assert "p.json: not valid JSON" in out and "q.json: population 1 needs an integer 'page'" in out
    assert "typo.json: population 1: diameter catalog value '6,5 µm' is not in the catalog" in out
    for stem in ("p", "q", "typo"):
        assert [r[0] for r in _mentions(stem)] == ["model"]


def test_finished_human_file_replaces_the_model_rows(data):
    human_pop = {"page": 4, "quote": "carboxylated 3 µm beads", "diameter": {"raw": "3 µm"},
                 "surface": {"raw": "carboxylated", "catalog": "Streptavidin", "family": "Carboxy", "is_3d": None},
                 "spectra": "ex 488 / em 520"}
    data("p", model=[POP, POP], human={"reviewed_by": "AB", "populations": [human_pop]})
    create([LINE], DB)
    conn = connect(DB)
    rows = conn.execute("SELECT m.source, m.surface_catalog, m.spectra_raw, m.candidate_count FROM mention_beads m").fetchall()
    assert len(rows) == 1 and rows[0][:3] == ("human", "Streptavidin", "ex 488 / em 520")
    products = {r[0] for r in conn.execute("SELECT product_id FROM mention_product")}
    catalog = LINE.catalog
    assert products and all(catalog.by_id[p].values["surface"] == "Streptavidin" for p in products), \
        "the hand-written catalog value wins over the family the draft carried"


def test_unreadable_machine_file_and_missing_metadata_are_named(data, capsys):
    data("p", model=[POP])
    (LINE.llm_extracted_dir / "p.json").write_text('{"document": "p", "popul', encoding="utf-8")
    (LINE.extracted_dir / "orphan.json").write_text(json.dumps({"populations": [POP]}), encoding="utf-8")
    create([LINE], DB)
    out = capsys.readouterr().out
    assert "llm_extracted/p.json: not readable" in out
    assert "SKIP orphan: no metadata file" in out
    assert _mentions("p") == [] and _mentions("orphan") == []


def test_backlog_puts_each_paper_in_one_group_by_urgency(data):
    data("nothing", model=[], rule=[], human={"reviewed_by": None, "populations": []})
    data("rule_only", model=[], rule=[POP])
    data("draft", model=[POP], human={"reviewed_by": None, "populations": []})
    data("unreviewed", model=[POP])
    data("done", model=[POP], human={"reviewed_by": "AB", "populations": []})
    data("broken", model=[POP], human="{")
    (LINE.human_extracted_dir / "typo.json").write_text("{}", encoding="utf-8")
    groups, errors = review.backlog(LINE)
    got = {label: stems for label, stems in groups.items() if stems}
    assert errors == {"broken": "broken.json: not valid JSON (Expecting property name enclosed in double quotes: line 1 column 2 (char 1))"}
    assert got == {
        "human file without a converted paper of that name": ["typo"],
        "human file broken": ["broken"],
        "nothing found by either extractor": ["nothing"],
        "rule found something, model nothing": ["rule_only"],
        "draft not finished (reviewed_by empty)": ["draft"],
        "not reviewed, model reading in use": ["unreviewed"],
    }


def test_draft_comes_from_the_model_or_the_rules_and_is_never_overwritten(data):
    data("p", model=[POP])
    data("r", model=[], rule=[{**POP, "source": "rule"}])
    for stem, source in (("p", "model"), ("r", "rule")):
        doc = json.loads(review.draft(stem, LINE).read_text(encoding="utf-8"))
        assert doc["reviewed_by"] is None and doc["document"] == stem
        pop = doc["populations"][0]
        assert pop["diameter"] == POP["diameter"] and pop["notes"] is None
        assert not {"candidate_products", "candidate_count", "source"} & set(pop)
    with pytest.raises(FileExistsError, match="exists"):
        review.draft("p", LINE)
    with pytest.raises(KeyError, match="no converted paper"):
        review.draft("missing", LINE)


def test_rebuilding_twice_gives_the_same_database(data):
    data("p", model=[POP])
    data("h", model=[POP], human={"reviewed_by": "AB", "populations": [
        {"page": 1, "quote": "q", "diameter": {"raw": "6.5 µm"}, "surface": {"raw": "streptavidin"}}]})

    def snapshot():
        # Mention ids restart on every rebuild and nothing refers to them, so compare content.
        conn = connect(DB)
        return [conn.execute(sql).fetchall() for sql in (
            "SELECT * FROM paper ORDER BY 1",
            "SELECT * FROM product_beads ORDER BY 1",
            "SELECT e.source_file, e.page, e.quote, m.source, m.diameter_catalog, m.surface_catalog, m.candidate_count "
            "FROM mention_beads m JOIN evidence e ON e.mention_id = m.id ORDER BY 1, 2, 3, 4",
            "SELECT e.source_file, mp.product_id FROM mention_product mp JOIN evidence e ON e.mention_id = mp.mention_id "
            "ORDER BY 1, 2",
        )]

    create([LINE], DB)
    first = snapshot()
    create([LINE], DB)
    assert snapshot() == first and first[2], "paper and product rows stay, mentions are rebuilt identically"


def test_backlog_is_a_partition_of_the_unfinished_papers(data):
    stems = {"a": dict(model=[POP]), "b": dict(model=[], rule=[POP]), "c": dict(model=[], rule=[]),
             "d": dict(model=[POP], human={"reviewed_by": None, "populations": []}),
             "e": dict(model=[POP], human={"reviewed_by": "AB", "populations": []}),
             "f": dict(model=[POP], human="{")}
    for stem, kwargs in stems.items():
        data(stem, **kwargs)
    listed = [s for group in review.backlog(LINE)[0].values() for s in group]
    assert sorted(listed) == ["a", "b", "c", "d", "f"], "every unfinished paper exactly once, finished ones never"


def test_stems_with_spaces_and_umlauts(data):
    stem = "Rödiger_2014_Microchim Acta"
    data(stem, model=[POP])
    path = review.draft(stem, LINE)
    assert path.name == f"{stem}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["reviewed_by"] = "AB"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    assert review.reading(stem, LINE)[0] == "human"
    create([LINE], DB)
    assert [r[0] for r in _mentions(stem)] == ["human"]


@pytest.mark.skipif(not any(ProductLine("beads").human_extracted_dir.glob("*.json")) if ProductLine("beads").human_extracted_dir.exists() else True,
                    reason="needs human files in the data folder")
def test_every_human_file_in_the_data_folder_is_valid():
    """A hand edit or a converter slip breaks the suite here, not silently at the next update."""
    for path in sorted(ProductLine("beads").human_extracted_dir.glob("*.json")):
        review.load_human(path, ProductLine("beads"))


def test_a_stem_names_its_line(two_lines, monkeypatch):
    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    assert review.line_of(two_lines.widget_paper).name == "widgets"
    with pytest.raises(SystemExit, match="no-such-paper"):
        review.line_of("no-such-paper")


def test_product_line_picks_a_stem_found_in_two_lines(two_lines, monkeypatch):
    monkeypatch.setattr(config, "DATA", two_lines.data)
    beads, widgets = ProductLine("beads", data=two_lines.data), ProductLine("widgets", data=two_lines.data)
    meta = beads.metadata_dir / f"{two_lines.bead_paper}.json"
    (widgets.metadata_dir / meta.name).write_text(meta.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    with pytest.raises(SystemExit, match="set PRODUCT_LINE"):
        review.line_of(two_lines.bead_paper)
    monkeypatch.setenv("PRODUCT_LINE", "widgets")
    assert review.line_of(two_lines.bead_paper).name == "widgets", "the error names PRODUCT_LINE, so it must pick the line"


def test_a_catalog_product_number_with_spaces_is_kept_as_digits():
    """A reviewer pastes `105 12 011` as printed in a catalogue; the catalogue keeps the digits."""
    from panda_db import review

    line = ProductLine("beads")
    pid = line.catalog.products[0].id
    doc = {"populations": [{"page": 1, "quote": "x", "product_number": {"raw": None, "catalog": f"{pid[:3]} {pid[3:5]} {pid[5:]}"}}]}
    assert review.check(doc, "t.json", line)["populations"][0]["product_number"]["catalog"] == pid


def test_check_messages_use_the_lines_word_for_a_mention(two_lines):
    """Slides and plates call a card a product; an error must not say population."""
    from panda_db import review

    definition = two_lines.data / "product_literature" / "widgets" / "catalogue.yaml"
    definition.write_text(definition.read_text(encoding="utf-8") + "mention_noun: product\n", encoding="utf-8")
    widgets = ProductLine("widgets", data=two_lines.data)
    with pytest.raises(ValueError, match="product 1 needs an integer 'page'"):
        review.check({"populations": [{"quote": "x"}]}, "w.json", widgets)
    with pytest.raises(ValueError, match="product 1: color catalog value 'Pink'"):
        review.check({"populations": [{"page": 1, "quote": "x", "color": {"raw": "pink", "catalog": "Pink"}}]}, "w.json", widgets)
