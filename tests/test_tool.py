"""The chat tool, exercised without the RAG template: its `tools` package is stubbed."""

import importlib.util
import sys
import types
from dataclasses import dataclass, field

import pytest

from panda_db import config
from panda_db.db import connect, create


def _load_tool():
    if "tools" not in sys.modules:
        tools, base = types.ModuleType("tools"), types.ModuleType("tools.base")
        tools.register_tool = lambda tool_id, *, build_schema: (lambda fn: fn)

        @dataclass
        class ToolResult:
            payload: dict
            results: list = field(default_factory=list)
            step_output: object = None

        base.ToolResult, base.ToolContext, tools.base = ToolResult, type("ToolContext", (), {}), base
        sys.modules["tools"], sys.modules["tools.base"] = tools, base
    spec = importlib.util.spec_from_file_location("panda_tool", config.REPO_ROOT / "chainlit_tool" / "panda_db.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("tool") / "panda.db"
    create(path)
    return path


def test_vocabulary_comes_from_the_catalog(db_path):
    vocab = _load_tool()._vocabulary(str(db_path))
    conn = connect(db_path)
    for col in ("surface", "diameter", "dye"):
        expected = sorted(r[0] for r in conn.execute(f"SELECT DISTINCT {col} FROM product WHERE {col} IS NOT NULL"))
        assert vocab[col] == expected and len(expected) > 5
    assert "Streptavidin" in vocab["surface"]


def test_confirmed_means_the_paper_printed_the_number(db_path):
    """A product number PolyAn supplied (raw null) must not count as confirmed."""
    import sqlite3

    conn = connect(db_path)
    paper_ids = [r[0] for r in conn.execute("SELECT id FROM paper ORDER BY id LIMIT 2")]
    product_id = conn.execute("SELECT id FROM product LIMIT 1").fetchone()[0]
    for paper_id, raw, quote in ((paper_ids[0], product_id, "printed"), (paper_ids[1], None, "supplied")):
        cur = conn.execute("INSERT INTO mention (paper_id, vendor, product_number_raw, product_number_catalog, "
                           "candidate_count, source) VALUES (?, 'PolyAn', ?, ?, 1, 'human')", (paper_id, raw, product_id))
        conn.execute("INSERT INTO evidence (mention_id, source_file, page, quote) VALUES (?, 'test', 1, ?)",
                     (cur.lastrowid, quote))
        conn.execute("INSERT INTO mention_product VALUES (?, ?)", (cur.lastrowid, product_id))
    conn.commit()
    conn.row_factory = sqlite3.Row
    params = {"surface": None, "diameter": None, "dye": None, "product_id": product_id}
    rows, _ = _load_tool()._query_verification(conn, params, product_id, None)
    by_quote = {r["quote"]: r["confirmed"] for r in rows}
    assert by_quote["printed"] is True and by_quote["supplied"] is False


def test_vocabulary_is_empty_without_a_database(tmp_path):
    assert _load_tool()._vocabulary(str(tmp_path / "missing.db")) == {}


def test_filters_ignore_case(db_path):
    tool = _load_tool()
    conn = connect(db_path)
    conn.row_factory = __import__("sqlite3").Row
    exact, _ = tool._query_discovery(conn, {"surface": "Streptavidin", "diameter": None, "dye": None, "product_id": None}, None)
    lower, _ = tool._query_discovery(conn, {"surface": "streptavidin", "diameter": None, "dye": None, "product_id": None}, None)
    assert exact and exact == lower


def test_schema_carries_the_enums(db_path, monkeypatch):
    monkeypatch.setenv("PANDA_DB_PATH", str(db_path))
    cfg = types.SimpleNamespace(language="en", tools=types.SimpleNamespace(descriptions={}))
    props = _load_tool()._schema(cfg)["function"]["parameters"]["properties"]
    assert "Streptavidin" in props["surface"]["enum"] and "enum" not in props["product_id"]
