"""The review app's server-side functions on a temporary data folder. No socket: the HTTP layer is a thin dispatch."""

import json

import pytest

from panda_db import config, docling_io, review_app

PAGES = {1: "Methods. Carboxylated PMMA microparticles (12 µm; PolyAn GmbH) were used.", 2: "Results on page two."}
POP = {"page": 1, "quote": "Carboxylated PMMA microparticles (12 µm; PolyAn GmbH) were used.", "vendor": "PolyAn",
       "product_number": None, "diameter": {"raw": "12 µm", "catalog": "12 µm"}, "dye": None,
       "surface": {"raw": "Carboxylated", "catalog": None, "family": "Carboxy", "is_3d": None},
       "candidate_products": [], "candidate_count": 0, "source": "model"}


@pytest.fixture
def data(tmp_path, monkeypatch):
    for attr, rel in (("METADATA_DIR", "build/metadata"), ("EXTRACTED_DIR", "build/extracted"),
                      ("LLM_EXTRACTED_DIR", "build/llm_extracted"), ("HUMAN_EXTRACTED_DIR", "human_extracted"),
                      ("PDF_DIR", "documents"), ("DOCLING_DIR", "docling")):
        (tmp_path / rel).mkdir(parents=True)
        monkeypatch.setattr(config, attr, tmp_path / rel)
    monkeypatch.setattr(docling_io, "load", lambda stem: stem)
    monkeypatch.setattr(docling_io, "pages", lambda doc: PAGES)
    (config.METADATA_DIR / "p.json").write_text(json.dumps({"stem": "p", "doi": "10.1/p", "title": "p"}), encoding="utf-8")
    (config.LLM_EXTRACTED_DIR / "p.json").write_text(json.dumps({"document": "p", "populations": [POP]}), encoding="utf-8")
    return tmp_path


def test_opening_a_paper_writes_the_draft_and_carries_pages_and_vocabulary(data):
    payload = review_app.paper_payload("p")
    assert (config.HUMAN_EXTRACTED_DIR / "p.json").exists()
    assert payload["doc"]["reviewed_by"] is None and payload["doc"]["populations"][0]["quote"] == POP["quote"]
    assert "candidate_products" not in payload["doc"]["populations"][0]
    assert payload["pages"]["1"] == PAGES[1]
    assert "Streptavidin" in payload["vocabulary"]["surface"] and payload["vocabulary"]["diameter"][0].endswith("nm")
    with pytest.raises(KeyError):
        review_app.paper_payload("unknown")


def test_save_checks_like_the_loader_and_warns_about_quotes_not_on_the_page(data):
    doc = review_app.paper_payload("p")["doc"]
    doc["reviewed_by"] = "DG"
    doc["populations"][0]["surface"]["catalog"] = "3D-Carboxy"
    doc["populations"].append({"page": 2, "quote": "not in the paper", "diameter": {"raw": "3 µm"}})
    assert review_app.save("p", doc) == ["population 2: the quote was not found on page 2"]
    saved = json.loads((config.HUMAN_EXTRACTED_DIR / "p.json").read_text(encoding="utf-8"))
    assert saved["reviewed_by"] == "DG"
    assert saved["populations"][0]["surface"] == {"raw": "Carboxylated", "catalog": "3D-Carboxy", "family": "Carboxy", "is_3d": None}, \
        "fields the form does not show survive a save"
    assert saved["populations"][1]["dye"] is None, "check() normalises missing attributes"

    doc["populations"][0]["diameter"]["catalog"] = "6,5 µm"
    with pytest.raises(ValueError, match="diameter catalog value '6,5 µm' is not in the catalog"):
        review_app.save("p", doc)
    assert json.loads((config.HUMAN_EXTRACTED_DIR / "p.json").read_text(encoding="utf-8")) == saved, "nothing written on refusal"


def test_empty_initials_make_a_draft(data):
    doc = review_app.paper_payload("p")["doc"]
    doc["reviewed_by"] = "  "
    review_app.save("p", doc)
    assert json.loads((config.HUMAN_EXTRACTED_DIR / "p.json").read_text(encoding="utf-8"))["reviewed_by"] is None
    assert review_app.backlog_payload()["reviewed"] == []


def test_stems_are_plain_names_of_converted_papers(data):
    for bad in ("../p", "p/../../etc", "", "unknown"):
        with pytest.raises(KeyError):
            review_app.paper_payload(bad)
        with pytest.raises(KeyError):
            review_app.save(bad, {"populations": []})


def test_opening_a_file_that_fails_the_check_names_the_problem(data):
    (config.HUMAN_EXTRACTED_DIR / "p.json").write_text(
        json.dumps({"reviewed_by": "DG", "populations": [{"page": 2, "quote": "x", "diameter": "6.5 µm"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="'diameter' must be null or an object with 'raw'.*text editor"):
        review_app.paper_payload("p")
    (config.HUMAN_EXTRACTED_DIR / "p.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="p.json: not valid JSON"):
        review_app.paper_payload("p")


def test_backlog_payload_separates_errors_and_lists_finished_papers(data):
    (config.METADATA_DIR / "done.json").write_text(json.dumps({"stem": "done", "doi": "10.1/d", "title": "d"}), encoding="utf-8")
    (config.HUMAN_EXTRACTED_DIR / "done.json").write_text(json.dumps({"reviewed_by": "DG", "populations": []}), encoding="utf-8")
    (config.METADATA_DIR / "broken.json").write_text(json.dumps({"stem": "broken", "doi": "10.1/b", "title": "b"}), encoding="utf-8")
    (config.HUMAN_EXTRACTED_DIR / "broken.json").write_text("{", encoding="utf-8")
    payload = review_app.backlog_payload()
    assert payload["groups"]["human file broken"] == ["broken"]
    assert payload["errors"]["broken"].startswith("broken.json: not valid JSON")
    assert payload["reviewed"] == ["done"]


def test_only_the_apps_own_page_may_call_it():
    ok = {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"}
    assert review_app.same_origin(ok, 8765)
    assert review_app.same_origin({"Host": "localhost:8765"}, 8765), "a plain GET from the address bar has no Origin"
    assert not review_app.same_origin({"Host": "127.0.0.1:8765", "Origin": "https://evil.example"}, 8765)
    assert not review_app.same_origin({"Host": "evil.example", "Origin": "http://127.0.0.1:8765"}, 8765)
