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
