"""The review app's server-side functions on a temporary data folder. No socket: the HTTP layer is a thin dispatch."""

import json

import pytest

from panda_db import config, docling_io, review_app
from tests.conftest import beads_line

PAGES = {1: "Methods. Carboxylated PMMA microparticles (12 µm; PolyAn GmbH) were used.", 2: "Results on page two."}
POP = {"page": 1, "quote": "Carboxylated PMMA microparticles (12 µm; PolyAn GmbH) were used.", "vendor": "PolyAn",
       "product_number": None, "diameter": {"raw": "12 µm", "catalog": "12 µm"}, "dye": None,
       "surface": {"raw": "Carboxylated", "catalog": None, "family": "Carboxy", "is_3d": None},
       "candidate_products": [], "candidate_count": 0, "source": "model"}


LINE = None


@pytest.fixture
def data(tmp_path, monkeypatch):
    global LINE
    LINE = beads_line(tmp_path)
    for folder in (LINE.metadata_dir, LINE.extracted_dir, LINE.llm_extracted_dir, LINE.human_extracted_dir,
                   LINE.pdf_dir, LINE.docling_dir):
        folder.mkdir(parents=True)
    monkeypatch.setattr(docling_io, "load", lambda stem, line: stem)
    monkeypatch.setattr(docling_io, "pages", lambda doc: PAGES)
    (LINE.metadata_dir / "p.json").write_text(json.dumps({"stem": "p", "doi": "10.1/p", "title": "p"}), encoding="utf-8")
    (LINE.llm_extracted_dir / "p.json").write_text(json.dumps({"document": "p", "populations": [POP]}), encoding="utf-8")
    return tmp_path


def test_opening_a_paper_writes_the_draft_and_carries_pages_and_vocabulary(data):
    payload = review_app.paper_payload(LINE, "p")
    assert (LINE.human_extracted_dir / "p.json").exists()
    assert payload["doc"]["reviewed_by"] is None and payload["doc"]["populations"][0]["quote"] == POP["quote"]
    assert "candidate_products" not in payload["doc"]["populations"][0]
    assert payload["pages"]["1"] == PAGES[1]
    assert "Streptavidin" in payload["vocabulary"]["surface"] and payload["vocabulary"]["diameter"][0].endswith("nm")
    with pytest.raises(KeyError):
        review_app.paper_payload(LINE, "unknown")


def test_save_checks_like_the_loader_and_warns_about_quotes_not_on_the_page(data):
    doc = review_app.paper_payload(LINE, "p")["doc"]
    doc["reviewed_by"] = "AB"
    doc["populations"][0]["surface"]["catalog"] = "3D-Carboxy"
    doc["populations"].append({"page": 2, "quote": "not in the paper", "diameter": {"raw": "3 µm"}})
    assert review_app.save(LINE, "p", doc) == ["population 2: the quote was not found on page 2"]
    saved = json.loads((LINE.human_extracted_dir / "p.json").read_text(encoding="utf-8"))
    assert saved["reviewed_by"] == "AB"
    assert saved["populations"][0]["surface"] == {"raw": "Carboxylated", "catalog": "3D-Carboxy", "family": "Carboxy", "is_3d": None}, \
        "fields the form does not show survive a save"
    assert saved["populations"][1]["dye"] is None, "check() normalises missing attributes"

    doc["populations"][0]["diameter"]["catalog"] = "6,5 µm"
    with pytest.raises(ValueError, match="diameter catalog value '6,5 µm' is not in the catalog"):
        review_app.save(LINE, "p", doc)
    assert json.loads((LINE.human_extracted_dir / "p.json").read_text(encoding="utf-8")) == saved, "nothing written on refusal"


def test_empty_initials_make_a_draft(data):
    doc = review_app.paper_payload(LINE, "p")["doc"]
    doc["reviewed_by"] = "  "
    review_app.save(LINE, "p", doc)
    assert json.loads((LINE.human_extracted_dir / "p.json").read_text(encoding="utf-8"))["reviewed_by"] is None
    assert review_app.backlog_payload(LINE)["reviewed"] == []


def test_stems_are_plain_names_of_converted_papers(data):
    for bad in ("../p", "p/../../etc", "", "unknown"):
        with pytest.raises(KeyError):
            review_app.paper_payload(LINE, bad)
        with pytest.raises(KeyError):
            review_app.save(LINE, bad, {"populations": []})


def test_opening_a_file_that_fails_the_check_names_the_problem(data):
    (LINE.human_extracted_dir / "p.json").write_text(
        json.dumps({"reviewed_by": "AB", "populations": [{"page": 2, "quote": "x", "diameter": "6.5 µm"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="'diameter' must be null or an object with 'raw'.*text editor"):
        review_app.paper_payload(LINE, "p")
    (LINE.human_extracted_dir / "p.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="p.json: not valid JSON"):
        review_app.paper_payload(LINE, "p")


def test_backlog_payload_separates_errors_and_lists_finished_papers(data):
    (LINE.metadata_dir / "done.json").write_text(json.dumps({"stem": "done", "doi": "10.1/d", "title": "d"}), encoding="utf-8")
    (LINE.human_extracted_dir / "done.json").write_text(json.dumps({"reviewed_by": "AB", "populations": []}), encoding="utf-8")
    (LINE.metadata_dir / "broken.json").write_text(json.dumps({"stem": "broken", "doi": "10.1/b", "title": "b"}), encoding="utf-8")
    (LINE.human_extracted_dir / "broken.json").write_text("{", encoding="utf-8")
    payload = review_app.backlog_payload(LINE)
    assert payload["groups"]["human file broken"] == ["broken"]
    assert payload["errors"]["broken"].startswith("broken.json: not valid JSON")
    assert payload["reviewed"] == ["done"]


def test_only_the_apps_own_page_may_call_it():
    ok = {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"}
    assert review_app.same_origin(ok, 8765)
    assert review_app.same_origin({"Host": "localhost:8765"}, 8765), "a plain GET from the address bar has no Origin"
    assert not review_app.same_origin({"Host": "127.0.0.1:8765", "Origin": "https://evil.example"}, 8765)
    assert not review_app.same_origin({"Host": "evil.example", "Origin": "http://127.0.0.1:8765"}, 8765)


def test_every_line_is_offered_and_product_line_restricts_it(two_lines, monkeypatch):
    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    assert review_app.lines_payload() == {"lines": ["beads", "widgets"]}
    assert review_app.line_named("widgets").name == "widgets"
    for bad in ("nope", "../beads", ""):
        with pytest.raises(KeyError):
            review_app.line_named(bad)
    monkeypatch.setenv("PRODUCT_LINE", "widgets")
    assert review_app.lines_payload() == {"lines": ["widgets"]}
    with pytest.raises(KeyError):
        review_app.line_named("beads")


def test_the_card_fields_come_from_the_definition(two_lines, monkeypatch):
    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    widgets = review_app.line_named("widgets")
    payload = review_app.paper_payload(widgets, two_lines.widget_paper)
    assert payload["form"]["attributes"] == [
        {"name": "product_number", "kind": "product_number", "description": "Product number as written"},
        {"name": "color", "kind": "text", "description": "Color as written, e.g. 'red'"},
    ]
    assert payload["form"]["noun"] == "population" and payload["form"]["vendor"] == "PolyAn"
    assert payload["vocabulary"]["color"] == ["Blue", "Green", "Red"]
    beads = review_app.paper_payload(review_app.line_named("beads"), two_lines.bead_paper)["form"]["attributes"]
    assert [a["name"] for a in beads] == ["product_number", "diameter", "dye", "surface", "format", "spectra", "lifetime"]


def test_addresses_name_the_line(two_lines, monkeypatch):
    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    route = review_app.parse_route
    assert route("/api/lines") == ("lines", None, None)
    kind, line, stem = route("/api/widgets/paper/Widget_2020_Paper")
    assert (kind, line.name, stem) == ("paper", "widgets", "Widget_2020_Paper")
    assert route("/api/beads/backlog")[::2] == ("backlog", None) and route("/api/beads/backlog")[1].name == "beads"
    assert route("/pdf/widgets/Widget_2020_Paper")[0] == "pdf"
    for bad in ("/api/nope/backlog", "/api/widgets/else", "/pdf/widgets", "/api/backlog", "/x"):
        with pytest.raises(KeyError):
            route(bad)
