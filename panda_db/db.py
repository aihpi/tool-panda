"""SQLite database. This is the single module that owns every database operation.

SQLite is a database that lives in one file on disk. Python talks to it by
sending SQL as text strings. This module is the only place in the project that
does that, so if we ever want to switch to a different database (e.g.
PostgreSQL), this is the only file to rewrite.

How to build or refresh the database:
    uv run python -m panda_db.db

paper and product rows are added and never changed. mention, evidence and
mention_product are wiped and reloaded on every run from one reading per paper
(see panda_db.review), so the database always says what the files say.
"""

import json
import sqlite3
from collections import Counter
from pathlib import Path

from panda_db import config, review
from panda_db.catalog import Catalog
from panda_db.extract import resolve_population
from panda_db.metadata import normalise_doi

# _DDL contains the SQL that defines the structure of the database (all five
# tables and their columns). DDL stands for "Data Definition Language": it
# describes the shape of the data, not the data itself.
#
# Each CREATE TABLE statement defines one table. IF NOT EXISTS means: if the
# table already exists (e.g. because we ran this before), skip it instead of
# crashing. This makes create() safe to run more than once.
#
# Column types in SQLite are TEXT, INTEGER, or REAL. Unlike most databases,
# SQLite doesn't enforce column types strictly (they are just hints). What it
# *does* enforce are the constraints written after the type:
#   NOT NULL        : the column must always have a value
#   UNIQUE          : no two rows can have the same value in this column
#   PRIMARY KEY     : uniquely identifies each row; AUTOINCREMENT means SQLite
#                     assigns the number automatically (1, 2, 3, ...)
#   REFERENCES      : a foreign key: the value must exist in the referenced table
#   CHECK(...)      : the value must satisfy this condition
#   DEFAULT         : the value to use if nothing is provided
#
# The _raw / _catalog column pairs in mention store two versions of each
# attribute: what the paper literally wrote (_raw, never changes) and what
# that resolves to in catalog vocabulary (_catalog, can be recomputed). Keeping
# them separate means we can improve the matching logic later without re-reading
# all 84 papers.
#
# The three indexes at the end speed up the most common queries:
#   - "all mentions for paper X" (ix_mention_paper)
#   - "all mentions with exactly 1 candidate" (ix_mention_candidates)
#   - "all mentions that reference product Y" (ix_mention_product_p)
# Without indexes, SQLite scans every row; with them, it jumps straight to the
# matching rows. For 151 mentions this makes no measurable difference, but it
# is the right habit.

_DDL = """
CREATE TABLE IF NOT EXISTS paper (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    doi             TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    year            INTEGER,
    journal         TEXT,
    first_author    TEXT
);

CREATE TABLE IF NOT EXISTS product (
    id          TEXT    PRIMARY KEY,
    catalogue   TEXT    NOT NULL,
    title       TEXT    NOT NULL,
    format      TEXT,
    surface     TEXT,
    diameter    TEXT,
    dye         TEXT,
    is_current  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS mention (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id               INTEGER NOT NULL REFERENCES paper(id),
    vendor                 TEXT    NOT NULL,
    diameter_raw           TEXT,
    diameter_catalog       TEXT,
    dye_raw                TEXT,
    dye_catalog            TEXT,
    surface_raw            TEXT,
    surface_catalog        TEXT,
    product_number_raw     TEXT,
    product_number_catalog TEXT,
    format_raw             TEXT,
    format_catalog         TEXT,
    spectra_raw            TEXT,
    lifetime_raw           TEXT,
    candidate_count        INTEGER NOT NULL,
    source                 TEXT    NOT NULL CHECK(source IN ('rule', 'model', 'human')),
    note                   TEXT
);

CREATE TABLE IF NOT EXISTS evidence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    mention_id  INTEGER NOT NULL REFERENCES mention(id),
    source_file TEXT    NOT NULL,
    page        INTEGER NOT NULL,
    quote       TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS mention_product (
    mention_id INTEGER NOT NULL REFERENCES mention(id),
    product_id TEXT    NOT NULL REFERENCES product(id),
    PRIMARY KEY (mention_id, product_id)
);

CREATE INDEX IF NOT EXISTS ix_mention_paper      ON mention(paper_id);
CREATE INDEX IF NOT EXISTS ix_mention_candidates ON mention(candidate_count);
CREATE INDEX IF NOT EXISTS ix_mention_product_p  ON mention_product(product_id);
"""


def connect(path: Path = config.DB_PATH) -> sqlite3.Connection:
    """Open the database file and configure it for safe use.

    A SQLite "connection" is the object through which all communication with
    the database happens. Every query, every insert, every commit goes through
    it. sqlite3.connect() opens (or creates) the file; the two PRAGMA
    statements below configure the connection's behaviour.

    A PRAGMA is a SQLite-specific command that changes how the database engine
    behaves. SQLite resets these to their defaults every time a new connection
    is opened, so they must be set here on every call, not just once at setup.

    PRAGMA foreign_keys = ON
        By default, SQLite does not check foreign key references. You could
        insert a mention with paper_id = 99999 even if paper 99999 does not
        exist, and SQLite would silently accept it. This PRAGMA turns
        enforcement on. Without it, broken references accumulate undetected.

    PRAGMA busy_timeout = 5000
        Two connections cannot write at the same time; one must wait. Without
        a timeout, the second one fails immediately with "database is locked".
        This tells SQLite to keep retrying for up to 5000 milliseconds before
        giving up, which at this project's scale eliminates lock errors.

    Deliberately NOT set: journal_mode = WAL. WAL (write-ahead log) would let
    readers and writers work at the same time, but it needs two extra files
    (-wal, -shm) to be writable next to the database. The chat reads panda.db
    through a read-only Docker mount, where those files cannot be created, and
    a WAL database then fails to open at all. The default rollback journal
    needs nothing besides the file itself.
    """
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def create(path: Path = config.DB_PATH) -> None:
    """Create the database file, build all tables, and load the reference data.

    This is the entry point for first-time setup. Running it again is safe:
    CREATE TABLE IF NOT EXISTS skips tables that already exist, and INSERT OR
    IGNORE (used in the loaders below) skips rows that are already there.

    The sequence is:
      1. Create the data folder if it does not exist yet.
      2. Open a connection (which also creates the empty .db file).
      3. Run the DDL to create all five tables and the indexes.
      4. Load the 870 products from the catalog CSV.
      5. Load one paper per file in build/metadata/ (see panda_db.metadata).
      6. Wipe the mentions and load one reading per paper (see _load_extracted).
      7. commit() to write everything to disk, then close() to release the file.

    Steps 4 to 6 are NOT committed until step 7. Until commit() is called,
    all changes exist only in memory. If Python crashes between steps 4 and 6,
    the database file on disk is unchanged (no half-written data). This
    all-or-nothing guarantee is called a transaction and is one of the core
    safety properties of a relational database.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    conn.executescript(_DDL)
    catalog = Catalog.load()
    _load_products(conn, catalog)
    _load_papers(conn)
    _load_extracted(conn, catalog)
    conn.commit()
    conn.close()
    print(f"Database ready: {path}")


def _load_products(conn: sqlite3.Connection, catalog: Catalog) -> None:
    """Insert every product from the catalog CSV into the product table.

    Catalog.load() reads the CSV and returns 870 Product objects. We convert
    each one into a plain tuple (one value per column) and pass the whole list
    to executemany(), which inserts all 870 rows in a single operation.

    The surface cell is "" for multiplex kits (legitimately, as they have no
    surface modification). The database stores NULL for missing values, not
    empty strings, so `or None` converts "" to None. The four attribute columns
    are the beads definition's; the product table keeps that shape for now.

    INSERT OR IGNORE: if a row with this primary key already exists, skip it
    silently. This makes the loader safe to call more than once.
    """
    rows = [
        (p.id, "Beads", p.title, p.values["format"], p.values["surface"] or None, p.values["diameter"], p.values["dye"], 1)
        for p in catalog.products
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO product VALUES (?,?,?,?,?,?,?,?)", rows
    )


def _load_papers(conn: sqlite3.Connection) -> None:
    """Insert one row per metadata file into the paper table.

    panda_db.metadata writes build/metadata/<stem>.json for every converted
    paper: DOI, title, journal, year, first author. A paper whose DOI could
    not be found is keyed as local:<stem>, so it still gets a row and its
    mentions still load; the metadata step already warned about it.

    Two files can name the same DOI (a paper and its supplement). They become
    one paper row, and INSERT OR IGNORE keeps the loader safe to rerun.
    """
    rows = []
    for meta in _metadata_files():
        rows.append((
            meta["doi"] or f"local:{meta['stem']}",
            meta["title"] or meta["stem"],
            meta.get("year"),
            meta.get("journal"),
            meta.get("first_author"),
        ))
    if not rows:
        print("  no metadata files: run `uv run python -m panda_db.metadata` first")
    conn.executemany(
        "INSERT OR IGNORE INTO paper (doi, title, year, journal, first_author) VALUES (?,?,?,?,?)",
        rows,
    )


def _metadata_files() -> list[dict]:
    if not config.METADATA_DIR.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(config.METADATA_DIR.glob("*.json"))]


def _load_extracted(conn: sqlite3.Connection, catalog: Catalog) -> None:
    """Wipe mention, evidence and mention_product and reload one reading per paper.

    review.reading() picks the reading: a finished human file, else the model
    output, else the rule output. Human populations state raw values and may
    leave catalog values out; resolve_population fills those in and computes
    the candidate products, exactly as the model extractor does for its own
    output. Reloading everything takes well under a second at this scale and
    means the database never disagrees with the files on disk.
    """
    conn.execute("DELETE FROM mention_product")
    conn.execute("DELETE FROM evidence")
    conn.execute("DELETE FROM mention")

    # stem -> doi from the metadata files; a paper without a DOI is keyed local:<stem>.
    stem_to_doi: dict[str, str] = {
        meta["stem"]: meta["doi"] or f"local:{meta['stem']}" for meta in _metadata_files()
    }
    doi_to_paper_id: dict[str, int] = {
        normalise_doi(row[0]): row[1]
        for row in conn.execute("SELECT doi, id FROM paper").fetchall()
    }
    for folder in (config.EXTRACTED_DIR, config.LLM_EXTRACTED_DIR):
        for stem in sorted(p.stem for p in folder.glob("*.json") if p.stem not in stem_to_doi):
            print(f"  SKIP {stem}: no metadata file, run panda_db.metadata")

    counts: Counter = Counter()
    for stem, doi in sorted(stem_to_doi.items()):
        paper_id = doi_to_paper_id.get(normalise_doi(doi))
        if paper_id is None:
            print(f"  SKIP {stem}: DOI {doi} has no paper row")
            continue
        source, populations = review.reading(stem)
        if source is None:
            continue
        if source == "human":
            populations = [resolve_population(p, catalog) for p in populations]
        for pop in populations:
            _insert_mention(conn, paper_id, stem, pop, source)
        counts[source] += len(populations)

    print(f"  {counts['human']} human + {counts['model']} model + {counts['rule']} rule mentions loaded")
    review.print_backlog()


def _insert_mention(conn: sqlite3.Connection, paper_id: int, stem: str, pop: dict, source: str) -> None:
    """One mention with its evidence row and its candidate products."""
    def raw(name: str) -> str | None:
        return (pop.get(name) or {}).get("raw")

    def cat(name: str) -> str | None:
        return (pop.get(name) or {}).get("catalog")

    cur = conn.execute(
        "INSERT INTO mention "
        "(paper_id, vendor, diameter_raw, diameter_catalog, dye_raw, dye_catalog, "
        " surface_raw, surface_catalog, product_number_raw, product_number_catalog, "
        " format_raw, format_catalog, spectra_raw, lifetime_raw, candidate_count, source, note) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            paper_id, pop.get("vendor") or "PolyAn",
            raw("diameter"), cat("diameter"), raw("dye"), cat("dye"),
            raw("surface"), cat("surface"), raw("product_number"), cat("product_number"),
            raw("format"), cat("format"), raw("spectra"), raw("lifetime"),
            pop["candidate_count"], source, pop.get("notes"),
        ),
    )
    mention_id = cur.lastrowid
    conn.execute(
        "INSERT INTO evidence (mention_id, source_file, page, quote) VALUES (?,?,?,?)",
        (mention_id, stem, pop["page"], pop["quote"]),
    )
    for product_id in pop.get("candidate_products", []):
        conn.execute(
            "INSERT OR IGNORE INTO mention_product (mention_id, product_id) VALUES (?,?)",
            (mention_id, product_id),
        )


if __name__ == "__main__":
    create()
