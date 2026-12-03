"""Smoke test for the LLM extraction pipeline.

Tests that tool-call output is correctly post-processed: raw attribute strings
are normalised to catalog vocabulary and candidate products are resolved.

Does NOT make real LLM calls -- litellm.completion is mocked.
"""

import json
from unittest.mock import MagicMock, patch

from panda_db.catalog import Catalog
from panda_db.config import ProductLine
from panda_db.llm_extract import extract
from tests.conftest import needs_docling

pytestmark = needs_docling


def _make_response(populations: list) -> MagicMock:
    """Build a mock litellm response with one record_populations tool call."""
    tc = MagicMock()
    tc.function.name = "record_populations"
    tc.function.arguments = json.dumps({"populations": populations})
    response = MagicMock()
    response.choices[0].message.tool_calls = [tc]
    return response


def test_llm_extract_normalizes_surface_and_diameter():
    """Surface synonym and diameter string are resolved to catalog values."""
    catalog = ProductLine("beads").catalog
    mock_response = _make_response([{
        "page": 3,
        "quote": "PolyAn streptavidin microspheres (6.5 µm) were used as calibrators.",
        "surface_raw": "streptavidin",
        "diameter_raw": "6.5 µm",
    }])

    with patch("panda_db.llm_extract.litellm.completion", return_value=mock_response):
        result = extract("Kage_2020_SciReports_2", ProductLine("beads"))

    assert result["document"] == "Kage_2020_SciReports_2"
    assert len(result["populations"]) == 1

    pop = result["populations"][0]
    assert pop["source"] == "model"
    assert pop["surface"]["catalog"] == "Streptavidin"
    assert pop["diameter"]["catalog"] == "6.5 µm"


def test_llm_extract_no_tool_calls_returns_empty():
    """When the LLM finds no PolyAn beads it returns an empty populations list."""
    catalog = ProductLine("beads").catalog
    mock_response = _make_response([])  # empty list = no beads found

    with patch("panda_db.llm_extract.litellm.completion", return_value=mock_response):
        result = extract("Kage_2020_SciReports_2", ProductLine("beads"))

    assert result["populations"] == []


def test_llm_extract_pins_product_number():
    """A valid product number in the catalog pins candidate_products to that one ID."""
    catalog = ProductLine("beads").catalog
    # Pick any product from the catalog
    known_id = next(iter(catalog.by_id))
    raw_with_separators = f"{known_id[:3]}-{known_id[3:5]}-{known_id[5:]}"

    mock_response = _make_response([{
        "page": 1,
        "quote": f"PolyAn beads (cat. {raw_with_separators}) were purchased.",
        "product_number_raw": raw_with_separators,
    }])

    with patch("panda_db.llm_extract.litellm.completion", return_value=mock_response):
        result = extract("Kage_2020_SciReports_2", ProductLine("beads"))

    pop = result["populations"][0]
    assert pop["candidate_products"] == [known_id]
    assert pop["candidate_count"] == 1


def test_json_in_the_answer_text_is_read_when_there_is_no_tool_call():
    """A model that cannot call tools answers with a JSON object, possibly fenced."""
    catalog = ProductLine("beads").catalog
    response = MagicMock()
    response.choices[0].message.tool_calls = None
    response.choices[0].message.content = (
        '```json\n{"populations": [{"page": 2, "quote": "Red4 beads (PolyAn)", "dye_raw": "Red4"}]}\n```'
    )

    with patch("panda_db.llm_extract.litellm.completion", return_value=response):
        result = extract("Kage_2020_SciReports_2", ProductLine("beads"))

    assert result["populations"][0]["dye"]["catalog"] == "PolyAn Red4"


def test_a_wrongly_named_tool_call_falls_back_to_the_answer_text():
    catalog = ProductLine("beads").catalog
    response = _make_response([])
    response.choices[0].message.tool_calls[0].function.name = "record_population"
    response.choices[0].message.content = '{"populations": [{"page": 1, "quote": "q", "dye_raw": "Red4"}]}'

    with patch("panda_db.llm_extract.litellm.completion", return_value=response):
        result = extract("Kage_2020_SciReports_2", ProductLine("beads"))

    assert result["populations"][0]["dye"]["catalog"] == "PolyAn Red4"


def test_a_cut_off_answer_is_reported_and_not_written(tmp_path, monkeypatch, capsys):
    import panda_db.llm_extract as m

    response = _make_response([])
    response.choices[0].finish_reason = "length"
    with patch("panda_db.llm_extract.litellm.completion", return_value=response):
        assert extract("Kage_2020_SciReports_2", ProductLine("beads"))["truncated"] is True

    import shutil

    line, live = ProductLine("beads", data=tmp_path), ProductLine("beads")
    line.folder.mkdir(parents=True)
    for name in ("catalogue.yaml", "PolyAn_Katalog_Bead-Produkte.csv"):
        shutil.copy(live.folder / name, line.folder)
    line.docling_dir.mkdir(parents=True)
    (line.docling_dir / "paper.json").write_text("{}")
    monkeypatch.setattr(m, "extract", lambda stem, line: {"document": stem, "populations": [], "truncated": True})
    m.extract_all(line)
    assert "cut off" in capsys.readouterr().out and not list(line.llm_extracted_dir.glob("*.json"))


def test_the_request_caps_the_answer_and_sizes_the_context_for_ollama(monkeypatch):
    import panda_db.llm_extract as m

    catalog = ProductLine("beads").catalog
    seen: dict = {}

    def fake(**kwargs):
        seen.clear()
        seen.update(kwargs)
        return _make_response([])

    with patch("panda_db.llm_extract.litellm.completion", side_effect=fake):
        extract("Kage_2020_SciReports_2", ProductLine("beads"))
        assert seen["max_tokens"] == m._MAX_TOKENS and seen["tools"] and "num_ctx" not in seen

        monkeypatch.setattr(m, "_MODEL", "ollama/qwen2.5:7b-instruct")
        extract("Kage_2020_SciReports_2", ProductLine("beads"))
        assert seen["num_ctx"] > m._MAX_TOKENS

        monkeypatch.setattr(m, "_JSON_SCHEMA", True)
        extract("Kage_2020_SciReports_2", ProductLine("beads"))
        assert "tools" not in seen and seen["response_format"]["type"] == "json_schema"


def test_without_a_gateway_the_step_is_skipped(monkeypatch, capsys):
    import panda_db.llm_extract as m

    monkeypatch.setattr(m, "_API_KEY", None)
    monkeypatch.setattr(m, "_BASE_URL", None)
    with patch("litellm.completion", side_effect=AssertionError("must not be called")):
        m.extract_all(ProductLine("beads"))
    assert "skipped, no gateway" in capsys.readouterr().out


def test_without_a_model_the_step_is_skipped(monkeypatch, capsys):
    import panda_db.llm_extract as m

    monkeypatch.setattr(m, "_MODEL", None)
    with patch("litellm.completion", side_effect=AssertionError("must not be called")):
        m.extract_all(ProductLine("beads"))
    assert "skipped, no model" in capsys.readouterr().out


def test_the_definition_names_what_the_prompt_calls_a_mention(tmp_path):
    """A slide paper about cells must not be asked for "populations"; beads keep the word."""
    from panda_db.llm_extract import _prompt, _tool
    from tests.conftest import _WIDGETS_YAML

    (tmp_path / "catalogue.yaml").write_text(_WIDGETS_YAML + "mention_noun: product\n", encoding="utf-8")
    (tmp_path / "widgets.csv").write_text("ID;Title;Color\n90000001;A;Red\n", encoding="utf-8")
    catalog = Catalog.load(tmp_path / "catalogue.yaml")
    text = (_prompt(catalog) + _prompt(catalog, json_mode=True) + json.dumps(_tool(catalog)))
    text = text.replace("record_populations", "").replace('"populations"', "")
    assert "population" not in text and "distinct products" in text
    assert "distinct populations" in _prompt(ProductLine("beads").catalog)
