"""One reading per paper: precedence, the human file, the backlog, the draft. On a temporary data folder."""

import json

import pytest

from panda_db import config, review
from panda_db.catalog import Catalog
from panda_db.db import connect, create

POP = {"page": 2, "quote": "PolyAn streptavidin beads (6.5 µm)", "vendor": "PolyAn",
       "product_number": None, "diameter": {"raw": "6.5 µm", "catalog": "6.5 µm"}, "dye": None,
       "surface": {"raw": "streptavidin", "catalog": "Streptavidin", "family": "Streptavidin", "is_3d": False},
       "candidate_products": ["10512011"], "candidate_count": 1, "source": "model"}


@pytest.fixture
def data(tmp_path, monkeypatch):
    dirs = {}
    for attr, rel in (("METADATA_DIR", "build/metadata"), ("EXTRACTED_DIR", "build/extracted"),
                      ("LLM_EXTRACTED_DIR", "build/llm_extracted"), ("HUMAN_EXTRACTED_DIR", "human_extracted")):
        dirs[attr] = tmp_path / rel
        dirs[attr].mkdir(parents=True)
        monkeypatch.setattr(config, attr, dirs[attr])
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "panda.db")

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
    conn = connect(config.DB_PATH)
    return conn.execute("SELECT m.source, m.diameter_catalog, m.candidate_count, m.note, m.diameter_raw, "
                        "m.product_number_raw FROM mention m "
                        "JOIN evidence e ON e.mention_id = m.id WHERE e.source_file = ?", (stem,)).fetchall()


def test_one_reading_per_paper_in_order_human_model_rule(data):
    rule = {**POP, "source": "rule"}
    data("both", model=[POP], rule=[rule, rule])
    data("rule_only", model=[], rule=[rule])
    data("neither", model=[], rule=[])
    data("finished", model=[POP], human={"reviewed_by": "DG", "populations": []})
    data("draft", model=[POP], human={"reviewed_by": None, "populations": []})
    data("blank", model=[POP], human={"reviewed_by": "  ", "populations": []})
    create(config.DB_PATH)
    assert [r[0] for r in _mentions("both")] == ["model"]
    assert [r[0] for r in _mentions("rule_only")] == ["rule"]
    assert _mentions("neither") == [] and _mentions("finished") == []
    assert [r[0] for r in _mentions("draft")] == ["model"], "an unfinished draft does not count yet"
    assert [r[0] for r in _mentions("blank")] == ["model"], "blank initials do not finish a review"


def test_human_values_are_kept_and_missing_catalog_values_filled(data):
    catalog = Catalog.load()
    data("p", human={"reviewed_by": "DG", "populations": [
        {"page": 1, "quote": "q", "diameter": {"raw": "6.5 µm"}, "surface": {"raw": "carboxylated"}},
        {"page": 1, "quote": "q", "diameter": {"raw": "9.6 μm", "catalog": None}, "notes": "off catalog"},
        {"page": 1, "quote": "q", "product_number": {"raw": "10512011"}},
    ]})
    create(config.DB_PATH)
    rows = {r[4] or r[5]: r for r in _mentions("p")}
    assert rows["6.5 µm"][1] == "6.5 µm", "raw only: catalog filled"
    assert rows["6.5 µm"][2] == len(catalog.matching(surface="Carboxy", diameter="6.5 µm")) + len(
        catalog.matching(surface="3D-Carboxy", diameter="6.5 µm")), "'carboxylated' is ambiguous: both variants"
    assert rows["9.6 μm"][1] is None and rows["9.6 μm"][3] == "off catalog", "a catalog null written by hand stays"
    assert rows["10512011"][2] == 1, "a catalog product number pins one candidate"
    assert all(r[0] == "human" for r in rows.values())


def test_broken_human_file_is_reported_and_the_machine_reading_used(data, capsys):
    data("p", model=[POP], human="{not json")
    data("q", model=[POP], human={"reviewed_by": "DG", "populations": [{"page": "3", "quote": "x"}]})
    data("typo", model=[POP], human={"reviewed_by": "DG", "populations": [
        {"page": 1, "quote": "x", "diameter": {"raw": "6.5 µm", "catalog": "6,5 µm"}}]})
    create(config.DB_PATH)
    out = capsys.readouterr().out
    assert "p.json: not valid JSON" in out and "q.json: population 1 needs an integer 'page'" in out
    assert "typo.json: population 1: diameter catalog value '6,5 µm' is not in the catalog" in out
    for stem in ("p", "q", "typo"):
        assert [r[0] for r in _mentions(stem)] == ["model"]


def test_finished_human_file_replaces_the_model_rows(data):
    human_pop = {"page": 4, "quote": "carboxylated 3 µm beads", "diameter": {"raw": "3 µm"},
                 "surface": {"raw": "carboxylated", "catalog": "Streptavidin", "family": "Carboxy", "is_3d": None},
                 "spectra": "ex 488 / em 520"}
    data("p", model=[POP, POP], human={"reviewed_by": "DG", "populations": [human_pop]})
    create(config.DB_PATH)
    conn = connect(config.DB_PATH)
    rows = conn.execute("SELECT m.source, m.surface_catalog, m.spectra_raw, m.candidate_count FROM mention m").fetchall()
    assert len(rows) == 1 and rows[0][:3] == ("human", "Streptavidin", "ex 488 / em 520")
    products = {r[0] for r in conn.execute("SELECT product_id FROM mention_product")}
    catalog = Catalog.load()
    assert products and all(catalog.by_id[p].values["surface"] == "Streptavidin" for p in products), \
        "the hand-written catalog value wins over the family the draft carried"


def test_unreadable_machine_file_and_missing_metadata_are_named(data, capsys):
    data("p", model=[POP])
    (config.LLM_EXTRACTED_DIR / "p.json").write_text('{"document": "p", "popul', encoding="utf-8")
    (config.EXTRACTED_DIR / "orphan.json").write_text(json.dumps({"populations": [POP]}), encoding="utf-8")
    create(config.DB_PATH)
    out = capsys.readouterr().out
    assert "llm_extracted/p.json: not readable" in out
    assert "SKIP orphan: no metadata file" in out
    assert _mentions("p") == [] and _mentions("orphan") == []


def test_backlog_puts_each_paper_in_one_group_by_urgency(data):
    data("nothing", model=[], rule=[], human={"reviewed_by": None, "populations": []})
    data("rule_only", model=[], rule=[POP])
    data("draft", model=[POP], human={"reviewed_by": None, "populations": []})
    data("unreviewed", model=[POP])
    data("done", model=[POP], human={"reviewed_by": "DG", "populations": []})
    data("broken", model=[POP], human="{")
    (config.HUMAN_EXTRACTED_DIR / "typo.json").write_text("{}", encoding="utf-8")
    groups, errors = review.backlog()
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
        doc = json.loads(review.draft(stem).read_text(encoding="utf-8"))
        assert doc["reviewed_by"] is None and doc["document"] == stem
        pop = doc["populations"][0]
        assert pop["diameter"] == POP["diameter"] and pop["notes"] is None
        assert not {"candidate_products", "candidate_count", "source"} & set(pop)
    with pytest.raises(FileExistsError, match="exists"):
        review.draft("p")
    with pytest.raises(KeyError, match="no converted paper"):
        review.draft("missing")


def test_rebuilding_twice_gives_the_same_database(data):
    data("p", model=[POP])
    data("h", model=[POP], human={"reviewed_by": "DG", "populations": [
        {"page": 1, "quote": "q", "diameter": {"raw": "6.5 µm"}, "surface": {"raw": "streptavidin"}}]})

    def snapshot():
        # Mention ids restart on every rebuild and nothing refers to them, so compare content.
        conn = connect(config.DB_PATH)
        return [conn.execute(sql).fetchall() for sql in (
            "SELECT * FROM paper ORDER BY 1",
            "SELECT * FROM product ORDER BY 1",
            "SELECT e.source_file, e.page, e.quote, m.source, m.diameter_catalog, m.surface_catalog, m.candidate_count "
            "FROM mention m JOIN evidence e ON e.mention_id = m.id ORDER BY 1, 2, 3, 4",
            "SELECT e.source_file, mp.product_id FROM mention_product mp JOIN evidence e ON e.mention_id = mp.mention_id "
            "ORDER BY 1, 2",
        )]

    create(config.DB_PATH)
    first = snapshot()
    create(config.DB_PATH)
    assert snapshot() == first and first[2], "paper and product rows stay, mentions are rebuilt identically"


def test_backlog_is_a_partition_of_the_unfinished_papers(data):
    stems = {"a": dict(model=[POP]), "b": dict(model=[], rule=[POP]), "c": dict(model=[], rule=[]),
             "d": dict(model=[POP], human={"reviewed_by": None, "populations": []}),
             "e": dict(model=[POP], human={"reviewed_by": "DG", "populations": []}),
             "f": dict(model=[POP], human="{")}
    for stem, kwargs in stems.items():
        data(stem, **kwargs)
    listed = [s for group in review.backlog()[0].values() for s in group]
    assert sorted(listed) == ["a", "b", "c", "d", "f"], "every unfinished paper exactly once, finished ones never"


def test_stems_with_spaces_and_umlauts(data):
    stem = "Frömmel_2011_Beads kein PolyAn"
    data(stem, model=[POP])
    path = review.draft(stem)
    assert path.name == f"{stem}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["reviewed_by"] = "DG"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    assert review.reading(stem)[0] == "human"
    create(config.DB_PATH)
    assert [r[0] for r in _mentions(stem)] == ["human"]


@pytest.mark.skipif(not any(config.HUMAN_EXTRACTED_DIR.glob("*.json")) if config.HUMAN_EXTRACTED_DIR.exists() else True,
                    reason="needs human files in the data folder")
def test_every_human_file_in_the_data_folder_is_valid():
    """A hand edit or a converter slip breaks the suite here, not silently at the next update."""
    for path in sorted(config.HUMAN_EXTRACTED_DIR.glob("*.json")):
        review.load_human(path)
