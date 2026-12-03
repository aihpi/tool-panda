"""The chat tool, exercised without the RAG template: its `tools` package is stubbed."""

import asyncio
import importlib.util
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


@pytest.fixture
def two_lines_db(two_lines):
    path = two_lines.data / "product_literature" / "product_literature.db"
    create([ProductLine(name, data=two_lines.data) for name in ("beads", "widgets")], path)
    return path


def test_a_tool_per_line_folder_without_a_database(two_lines, monkeypatch):
    registry, _ = _load_tool(two_lines.data / "product_literature" / "product_literature.db")  # not built yet
    assert {"search_beads_literature", "search_widgets_literature"} <= set(registry)
    props = _schema(registry, "search_beads_literature")["function"]["parameters"]["properties"]
    assert list(props) == ["product_id", "limit"], "without a database: no attribute fields, no error"
    assert "error" in _run(registry, "search_beads_literature", {})


def test_a_folder_name_unusable_in_sql_gets_no_tool(two_lines):
    (two_lines.data / "product_literature" / "Bad-Name").mkdir()
    (two_lines.data / "product_literature" / "Bad-Name" / "catalogue.yaml").write_text("name: x\n")
    registry, _ = _load_tool(two_lines.data / "product_literature" / "product_literature.db")
    assert not any("Bad" in name for name in registry)


def test_schema_has_todays_parameters_and_enums(db_path):
    registry, _ = _load_tool(db_path)
    fn = _schema(registry, "search_beads_literature")["function"]
    props = fn["parameters"]["properties"]
    assert fn["name"] == "search_beads_literature"
    assert list(props) == ["diameter", "dye", "surface", "product_id", "limit"]
    assert "Streptavidin" in props["surface"]["enum"] and "enum" not in props["product_id"]
    conn = connect(db_path)
    for col in ("surface", "diameter", "dye"):
        expected = sorted(r[0] for r in conn.execute(f"SELECT DISTINCT {col} FROM product_beads WHERE {col} IS NOT NULL"))
        assert props[col]["enum"] == expected and len(expected) > 5
    assert "8-digit" in props["product_id"]["description"]


def test_lines_do_not_see_each_others_mentions(two_lines_db):
    registry, _ = _load_tool(two_lines_db)
    rows = _run(registry, "search_widgets_literature", {})["results"]
    assert rows and all("color" in r and "surface" not in r for r in rows)
    assert _run(registry, "search_widgets_literature", {"color": "red"})["count"] == 1
    assert _run(registry, "search_beads_literature", {"surface": "Streptavidin"})["count"] == 1


def test_confirmed_means_the_paper_printed_the_number(db_path, tmp_path):
    """A product number PolyAn supplied (raw null) must not count as confirmed."""
    path = tmp_path / "product_literature" / "product_literature.db"
    shutil.copytree(db_path.parent, path.parent)
    conn = connect(path)
    paper_ids = [r[0] for r in conn.execute("SELECT id FROM paper ORDER BY id LIMIT 2")]
    product_id = conn.execute("SELECT id FROM product LIMIT 1").fetchone()[0]
    for paper_id, raw, quote in ((paper_ids[0], product_id, "printed"), (paper_ids[1], None, "supplied")):
        cur = conn.execute("INSERT INTO mention (paper_id, product_line, vendor, candidate_count, source) "
                           "VALUES (?, 'beads', 'PolyAn', 1, 'human')", (paper_id,))
        conn.execute("INSERT INTO mention_value VALUES (?, 'product_number', ?, ?)", (cur.lastrowid, raw, product_id))
        conn.execute("INSERT INTO evidence (mention_id, source_file, page, quote) VALUES (?, 'test', 1, ?)",
                     (cur.lastrowid, quote))
        conn.execute("INSERT INTO mention_product VALUES (?, ?)", (cur.lastrowid, product_id))
    conn.commit()
    registry, _ = _load_tool(path)
    rows = _run(registry, "search_beads_literature", {"product_id": product_id})["results"]
    by_quote = {r["quote"]: r["confirmed"] for r in rows}
    assert by_quote["printed"] is True and by_quote["supplied"] is False


def test_filters_ignore_case(db_path):
    registry, _ = _load_tool(db_path)
    exact = _run(registry, "search_beads_literature", {"surface": "Streptavidin"})
    lower = _run(registry, "search_beads_literature", {"surface": "streptavidin"})
    assert exact["results"] and exact["results"] == lower["results"]


def test_narrow_queries_return_quotes(db_path):
    registry, _ = _load_tool(db_path)
    broad = _run(registry, "search_beads_literature", {"surface": "Streptavidin"})
    narrow = _run(registry, "search_beads_literature", {"surface": "Streptavidin", "diameter": "6.5 µm"})
    assert broad["mode"] == "discovery" and "quote" not in broad["results"][0]
    assert narrow["mode"] == "verification" and all("quote" in r for r in narrow["results"])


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


def test_a_line_missing_from_the_database_answers_with_make_update(two_lines):
    path = two_lines.data / "product_literature" / "product_literature.db"
    create([ProductLine("beads", data=two_lines.data)], path)
    registry, _ = _load_tool(path)
    assert "make update" in _run(registry, "search_widgets_literature", {})["error"]


def test_a_field_without_values_gets_no_empty_enum(two_lines):
    (two_lines.data / "product_literature" / "widgets" / "widgets.csv").write_text(
        "ID;Title;Color\n90000001;Red widget;\n90000002;Blue widget;\n", encoding="utf-8")
    path = two_lines.data / "product_literature" / "product_literature.db"
    create([ProductLine(name, data=two_lines.data) for name in ("beads", "widgets")], path)
    registry, _ = _load_tool(path)
    props = _schema(registry, "search_widgets_literature")["function"]["parameters"]["properties"]
    assert "color" in props and "enum" not in props["color"]


def test_property_names_that_are_sql_keywords(two_lines):
    definition = two_lines.data / "product_literature" / "widgets" / "catalogue.yaml"
    definition.write_text(definition.read_text(encoding="utf-8").replace("  color:\n", "  group:\n"), encoding="utf-8")
    path = two_lines.data / "product_literature" / "product_literature.db"
    create([ProductLine(name, data=two_lines.data) for name in ("beads", "widgets")], path)
    registry, _ = _load_tool(path)
    props = _schema(registry, "search_widgets_literature")["function"]["parameters"]["properties"]
    assert props["group"]["enum"] == ["Blue", "Green", "Red"]
    assert "error" not in _run(registry, "search_widgets_literature", {"group": "Red"})


def test_a_product_id_written_with_spaces_or_dashes_finds_the_same_papers(db_path):
    """Slide and plate catalogues print `104 00 201`; the database keeps the digits."""
    registry, _ = _load_tool(db_path)
    pid = connect(db_path).execute("SELECT product_id FROM mention_product LIMIT 1").fetchone()[0]
    plain = _run(registry, "search_beads_literature", {"product_id": pid})
    for written in (f"{pid[:3]} {pid[3:5]} {pid[5:]}", f"{pid[:3]}-{pid[3:5]}-{pid[5:]}"):
        assert _run(registry, "search_beads_literature", {"product_id": written})["results"] == plain["results"]
    assert plain["count"] > 0


def test_a_product_id_without_digits_is_refused_not_ignored(db_path):
    """"Epoxy" as a product number must not turn into an unfiltered search over the whole line."""
    registry, _ = _load_tool(db_path)
    assert "error" in _run(registry, "search_beads_literature", {"product_id": "Epoxy"})
