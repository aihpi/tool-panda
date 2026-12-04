import json
import sqlite3

import pytest

from panda_db import review
from panda_db.config import ProductLine
from panda_db.db import connect, create

BEADS = ProductLine("beads")


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.db"
    create([BEADS], path)
    return connect(path)


def test_product_count(db):
    expected = len(BEADS.catalog.products)
    actual = db.execute("SELECT COUNT(*) FROM product WHERE product_line = 'beads'").fetchone()[0]
    assert actual == expected


def test_paper_count(db):
    """One row per distinct DOI in the metadata files; a paper and its supplement share one."""
    keys = set()
    for path in BEADS.metadata_dir.glob("*.json"):
        meta = json.loads(path.read_text(encoding="utf-8"))
        keys.add(meta["doi"] or f"local:{meta['stem']}")
    expected = len(keys)
    actual = db.execute("SELECT COUNT(*) FROM paper").fetchone()[0]
    assert actual == expected


def test_mentions_loaded(db):
    mention_count = db.execute("SELECT COUNT(*) FROM mention").fetchone()[0]
    evidence_count = db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
    assert mention_count > 0
    assert evidence_count == mention_count  # every mention has exactly one evidence row


def test_foreign_key_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO mention (paper_id, product_line, vendor, candidate_count, source) "
            "VALUES (99999, 'beads', 'PolyAn', 0, 'rule')"
        )


def test_view_has_todays_columns(db):
    cols = [r[1] for r in db.execute("PRAGMA table_info(mention_beads)")]
    assert set(cols) >= {"diameter_raw", "diameter_catalog", "dye_raw", "dye_catalog", "surface_raw", "surface_catalog",
                         "product_number_raw", "product_number_catalog", "format_raw", "format_catalog",
                         "spectra_raw", "lifetime_raw", "candidate_count", "source", "note"}
    assert "spectra_catalog" not in cols
    product_cols = [r[1] for r in db.execute("PRAGMA table_info(product_beads)")]
    assert product_cols == ["id", "title", "diameter", "dye", "surface", "format"]


def test_definition_is_stored(db):
    assert db.execute("SELECT name FROM attribute WHERE product_line = 'beads' ORDER BY position").fetchall() == \
        [("product_number",), ("diameter",), ("dye",), ("surface",), ("format",), ("spectra",), ("lifetime",)]
    assert db.execute("SELECT is_primary FROM attribute WHERE product_line = 'beads' AND name = 'format'").fetchone() == (0,)


def test_a_changed_or_removed_product_reaches_the_database(two_lines, tmp_path):
    widgets = ProductLine("widgets", data=two_lines.data)
    create([widgets], tmp_path / "x.db")
    (widgets.folder / "widgets.csv").write_text(
        "ID;Title;Color\n90000001;Crimson widget;Red\n90000002;Blue widget;Blue\n", encoding="utf-8")
    create([ProductLine("widgets", data=two_lines.data)], tmp_path / "x.db")  # a new object reads the catalogue again
    conn = connect(tmp_path / "x.db")
    assert conn.execute("SELECT title FROM product_widgets WHERE id = ?", (two_lines.red_id,)).fetchone() == ("Crimson widget",)
    assert conn.execute("SELECT COUNT(*) FROM product_widgets").fetchone() == (2,)


def test_a_failed_rebuild_leaves_the_old_database(two_lines, tmp_path, monkeypatch):
    lines = [ProductLine(name, data=two_lines.data) for name in ("beads", "widgets")]
    create(lines, tmp_path / "x.db")
    before = connect(tmp_path / "x.db").execute("SELECT COUNT(*), MIN(product_line) FROM mention").fetchone()

    def boom(stem, line):
        raise RuntimeError("boom")

    monkeypatch.setattr(review, "reading", boom)
    with pytest.raises(RuntimeError):
        create(lines, tmp_path / "x.db")
    assert connect(tmp_path / "x.db").execute("SELECT COUNT(*), MIN(product_line) FROM mention").fetchone() == before
    assert before[0] == 2


def test_two_lines_share_a_paper_but_not_their_mentions(two_lines, tmp_path):
    create([ProductLine(name, data=two_lines.data) for name in ("beads", "widgets")], tmp_path / "x.db")
    conn = connect(tmp_path / "x.db")
    assert conn.execute("SELECT COUNT(*) FROM paper").fetchone() == (1,)
    assert conn.execute("SELECT product_line, COUNT(*) FROM mention GROUP BY 1 ORDER BY 1").fetchall() == \
        [("beads", 1), ("widgets", 1)]
    assert conn.execute("SELECT color_catalog FROM mention_widgets").fetchall() == [("Red",)]
    assert conn.execute("SELECT surface_catalog FROM mention_beads").fetchall() == [("Streptavidin",)]


def test_a_rebuild_with_no_product_line_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="no product line"):
        create([], tmp_path / "x.db")
    assert not (tmp_path / "x.db").exists()


def test_the_original_error_survives_a_rollback_by_sqlite(two_lines, tmp_path, monkeypatch):
    from panda_db import db as db_module

    def papers(conn, lines):
        conn.execute("ROLLBACK")  # what SQLite does by itself on a full disk or an I/O error
        raise RuntimeError("disk full")

    monkeypatch.setattr(db_module, "_load_papers", papers)
    with pytest.raises(RuntimeError, match="disk full"):
        create([ProductLine("beads", data=two_lines.data)], tmp_path / "x.db")


def test_a_model_reading_is_translated_with_the_current_definition(two_lines, tmp_path):
    """The model's raw words are stored with the translation of the day; a synonym added later must apply
    on the next build without asking the model again. A reviewed file's own catalogue value stays as written."""
    import json as _json

    beads = ProductLine("beads", data=two_lines.data)
    beads.llm_extracted_dir.mkdir(parents=True)
    stale = {"page": 1, "quote": "streptavidin-coated beads (PolyAn)", "vendor": "PolyAn", "product_number": None,
             "surface": {"raw": "streptavidin-coated", "catalog": None, "family": None, "is_3d": None},
             "candidate_products": [], "candidate_count": 0, "source": "model"}
    (beads.llm_extracted_dir / f"{two_lines.bead_paper}.json").write_text(
        _json.dumps({"document": two_lines.bead_paper, "populations": [stale]}), encoding="utf-8")
    source, pops = review.reading(two_lines.bead_paper, beads)
    assert source == "model" and pops[0]["surface"]["catalog"] == "Streptavidin" and pops[0]["candidate_count"] > 0
    create([beads], tmp_path / "x.db")
    assert connect(tmp_path / "x.db").execute("SELECT surface_catalog, source FROM mention_beads").fetchall() == \
        [("Streptavidin", "model")]


def test_the_scorecard_reads_the_model_with_the_current_definition(two_lines):
    """compare must score what the database loads, not the translation stored on the day of the model run."""
    import json as _json
    from panda_db import compare

    beads = ProductLine("beads", data=two_lines.data)
    beads.llm_extracted_dir.mkdir(parents=True)
    stale = {"page": 1, "quote": "q", "vendor": "PolyAn", "product_number": None,
             "surface": {"raw": "streptavidin-coated", "catalog": None}, "candidate_products": [], "candidate_count": 0}
    (beads.llm_extracted_dir / f"{two_lines.bead_paper}.json").write_text(
        _json.dumps({"document": two_lines.bead_paper, "populations": [stale]}), encoding="utf-8")
    assert compare._model_readings(beads)[two_lines.bead_paper][0]["surface"]["catalog"] == "Streptavidin"


def _beads_definition(tmp_path) -> sqlite3.Connection:
    """The beads definition loaded from the repository copy, so the data folder's copy does not matter."""
    from panda_db.db import _DDL, _load_definition
    from tests.test_catalog import _live

    conn = sqlite3.connect(":memory:")
    for statement in _DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    _load_definition(conn, "beads", _live("beads", tmp_path))
    return conn


def test_synonyms_prefixes_and_line_words_are_stored(tmp_path):
    conn = _beads_definition(tmp_path)
    assert conn.execute("SELECT value FROM synonym WHERE product_line='beads' AND attribute='surface' AND wording='sav'").fetchone() == ("Streptavidin",)
    assert conn.execute("SELECT strip_prefix, variant_prefix FROM attribute WHERE product_line='beads' AND name='dye'").fetchone() == ("PolyAn ", None)
    assert conn.execute("SELECT variant_prefix FROM attribute WHERE product_line='beads' AND name='surface'").fetchone() == ("3D-",)
    assert ("perlen",) in conn.execute("SELECT word FROM line_word WHERE product_line='beads'").fetchall()


def test_vendor_words_are_stored(tmp_path):
    """The chat ignores them in a question: "PolyAn beads" is the whole bead line."""
    conn = _beads_definition(tmp_path)
    assert conn.execute("SELECT word FROM vendor_word WHERE product_line='beads'").fetchall() == [("polyan",)]
