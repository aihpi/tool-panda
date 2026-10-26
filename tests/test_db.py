import json
import sqlite3

import pytest

from panda_db import config
from panda_db.catalog import Catalog
from panda_db.db import connect, create


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "test.db"
    create(path)
    return connect(path)


def test_product_count(db):
    expected = len(Catalog.load().products)
    actual = db.execute("SELECT COUNT(*) FROM product").fetchone()[0]
    assert actual == expected


def test_paper_count(db):
    """One row per distinct DOI in the metadata files; a paper and its supplement share one."""
    keys = set()
    for path in config.METADATA_DIR.glob("*.json"):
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
            "INSERT INTO mention (paper_id, vendor, candidate_count, source) "
            "VALUES (99999, 'PolyAn', 0, 'rule')"
        )
