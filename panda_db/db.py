"""SQLite database. This is the single module that owns every database operation.

SQLite is a database that lives in one file on disk. Python talks to it by
sending SQL as text strings. This module is the only place in the project that
writes to it, so if we ever want to switch to a different database (e.g.
PostgreSQL), this is the file to rewrite.

How to build the database:
    uv run python -m panda_db.db

The database is a copy of the files, rebuilt completely on every run: all
tables are dropped and loaded again from the definitions, the product CSVs, the
metadata and one reading per paper (see panda_db.review). The rebuild is one
transaction, so a run that fails halfway leaves the previous database as it was.
"""

import json
import sqlite3
from collections import Counter
from pathlib import Path

from panda_db import config, review
from panda_db.catalog import Catalog
from panda_db.config import ProductLine, product_lines
from panda_db.extract import resolve_population
from panda_db.metadata import normalise_doi

# _DDL contains the SQL that defines the structure of the database (the tables
# and their columns). DDL stands for "Data Definition Language": it describes
# the shape of the data, not the data itself.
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
#
# Properties are stored one row per property (product_value, mention_value),
# not one column per property, so a product line with other properties fits
# the same tables. The definition file itself is stored too (product_line,
# attribute), so the chat tool needs nothing but this file.
#
# mention_value keeps two versions of each property: what the paper literally
# wrote (raw) and what that resolves to in catalog vocabulary (catalog).
#
# The indexes at the end speed up the most common lookups. At this scale it
# makes no measurable difference, but it is the right habit.

_DDL = """
CREATE TABLE product_line (
    name        TEXT PRIMARY KEY,
    description TEXT NOT NULL
);

CREATE TABLE attribute (
    product_line TEXT    NOT NULL REFERENCES product_line(name),
    name         TEXT    NOT NULL,
    kind         TEXT    NOT NULL,
    description  TEXT    NOT NULL,
    position     INTEGER NOT NULL,
    is_primary   INTEGER NOT NULL,
    strip_prefix TEXT,
    variant_prefix TEXT,
    PRIMARY KEY (product_line, name)
);

CREATE TABLE synonym (
    product_line TEXT NOT NULL,
    attribute    TEXT NOT NULL,
    wording      TEXT NOT NULL,
    value        TEXT NOT NULL,
    PRIMARY KEY (product_line, attribute, wording)
);

CREATE TABLE line_word (
    product_line TEXT NOT NULL REFERENCES product_line(name),
    word         TEXT NOT NULL,
    PRIMARY KEY (product_line, word)
);

CREATE TABLE vendor_word (
    product_line TEXT NOT NULL REFERENCES product_line(name),
    word         TEXT NOT NULL,
    PRIMARY KEY (product_line, word)
);

CREATE TABLE product (
    id           TEXT PRIMARY KEY,
    product_line TEXT NOT NULL REFERENCES product_line(name),
    title        TEXT NOT NULL
);

CREATE TABLE product_value (
    product_id TEXT NOT NULL REFERENCES product(id),
    attribute  TEXT NOT NULL,
    value      TEXT NOT NULL,
    PRIMARY KEY (product_id, attribute, value)
);

CREATE TABLE paper (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    doi             TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    year            INTEGER,
    journal         TEXT,
    first_author    TEXT
);

CREATE TABLE mention (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id        INTEGER NOT NULL REFERENCES paper(id),
    product_line    TEXT    NOT NULL REFERENCES product_line(name),
    vendor          TEXT    NOT NULL,
    candidate_count INTEGER NOT NULL,
    source          TEXT    NOT NULL CHECK(source IN ('rule', 'model', 'human')),
    note            TEXT
);

CREATE TABLE mention_value (
    mention_id INTEGER NOT NULL REFERENCES mention(id),
    attribute  TEXT    NOT NULL,
    raw        TEXT,
    catalog    TEXT
);

CREATE TABLE evidence (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    mention_id  INTEGER NOT NULL REFERENCES mention(id),
    source_file TEXT    NOT NULL,
    page        INTEGER NOT NULL,
    quote       TEXT    NOT NULL
);

CREATE TABLE mention_product (
    mention_id INTEGER NOT NULL REFERENCES mention(id),
    product_id TEXT    NOT NULL REFERENCES product(id),
    PRIMARY KEY (mention_id, product_id)
);

CREATE INDEX ix_mention_paper      ON mention(paper_id);
CREATE INDEX ix_mention_candidates ON mention(candidate_count);
CREATE INDEX ix_mention_value      ON mention_value(mention_id, attribute);
CREATE INDEX ix_mention_value_cat  ON mention_value(attribute, catalog);
CREATE INDEX ix_product_value      ON product_value(product_id, attribute);
CREATE INDEX ix_mention_product_p  ON mention_product(product_id);
"""

# Children before parents, so that no foreign key points into a dropped table.
# Includes every table any earlier version created.
_TABLES = ("mention_product", "evidence", "mention_value", "mention", "product_value", "product",
           "synonym", "line_word", "vendor_word", "attribute", "product_line", "paper")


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
    (-wal, -shm) to be writable next to the database. The chat reads the
    database through a read-only Docker mount, where those files cannot be
    created, and a WAL database then fails to open at all. The default
    rollback journal needs nothing besides the file itself.
    """
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def create(lines: list[ProductLine], path: Path = config.DB_PATH) -> None:
    """Rebuild the database from the files of the given product lines.

    The sequence, all inside one transaction:
      1. Drop every table and view, then create the tables again.
      2. Per line: store the definition, load the products from its CSV.
      3. Load one paper per DOI from the metadata files of all lines.
      4. Per line: load one reading per paper (see _load_mentions).
      5. Create the readable views mention_<line> and product_<line>.
      6. COMMIT writes everything to disk at once.

    A transaction is all-or-nothing: until COMMIT, the changes exist only for
    this connection, and anyone else reading the file still sees the previous
    database. If anything fails before COMMIT, ROLLBACK undoes it, so a failed
    run never leaves a half-built database behind.
    """
    if not lines:
        raise SystemExit("no product line to build the database from; make check names the data folder's state")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    conn.isolation_level = None  # we open and close the transaction ourselves, DDL included
    try:
        conn.execute("BEGIN")
        for (view,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'view'").fetchall():
            conn.execute(f'DROP VIEW "{view}"')
        for table in _TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        for statement in _DDL.split(";"):
            if statement.strip():
                conn.execute(statement)
        for line in lines:
            _load_definition(conn, line.name, line.catalog)
        _load_papers(conn, lines)
        for line in lines:
            _load_mentions(conn, line)
            _create_views(conn, line.name, line.catalog)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # SQLite ends the transaction itself on some errors (disk full)
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    for line in lines:
        review.print_backlog(line)
    print(f"Database ready: {path}")


def _load_definition(conn: sqlite3.Connection, name: str, catalog: Catalog) -> None:
    """The product line, its attributes, its products and their property values.

    A blank cell in the CSV means the product has no value for that property
    (the multiplex kits have no surface modification), so it gets no row.
    """
    conn.execute("INSERT INTO product_line VALUES (?, ?)", (name, catalog.description))
    conn.executemany(
        "INSERT INTO attribute VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(name, a.name, a.kind, a.description, i, int(a.primary), a.strip_prefix, a.variant_prefix)
         for i, a in enumerate(catalog.attributes.values())],
    )
    conn.executemany(
        "INSERT INTO synonym VALUES (?, ?, ?, ?)",
        [(name, a.name, wording, value) for a in catalog.attributes.values() for wording, value in a.synonyms.items()],
    )
    conn.executemany("INSERT INTO line_word VALUES (?, ?)", [(name, w) for w in catalog.line_words])
    conn.executemany("INSERT INTO vendor_word VALUES (?, ?)", [(name, w) for w in {w.lower() for w in catalog.vendor_words}])
    try:
        conn.executemany("INSERT INTO product VALUES (?, ?, ?)", [(p.id, name, p.title) for p in catalog.products])
    except sqlite3.IntegrityError:
        taken = {r[0] for r in conn.execute("SELECT id FROM product")} & set(catalog.by_id)
        raise ValueError(f"{name}: product ids already used by another product line: {sorted(taken)[:5]}") from None
    conn.executemany(
        "INSERT INTO product_value VALUES (?, ?, ?)",
        [(p.id, attr, value) for p in catalog.products for attr, value in p.values.items() if value],
    )


def _metadata_files(line: ProductLine) -> list[dict]:
    if not line.metadata_dir.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(line.metadata_dir.glob("*.json"))]


def _load_papers(conn: sqlite3.Connection, lines: list[ProductLine]) -> None:
    """Insert one row per DOI from the metadata files of all lines.

    panda_db.metadata writes build/metadata/<stem>.json for every converted
    paper: DOI, title, journal, year, first author. A paper whose DOI could
    not be found is keyed as local:<stem>, so it still gets a row and its
    mentions still load; the metadata step already warned about it.

    Two files can name the same DOI (a paper and its supplement, or the same
    paper in two product lines). They become one paper row: INSERT OR IGNORE
    skips a DOI that is already there.
    """
    rows = [
        (meta["doi"] or f"local:{meta['stem']}", meta["title"] or meta["stem"],
         meta.get("year"), meta.get("journal"), meta.get("first_author"))
        for line in lines for meta in _metadata_files(line)
    ]
    if not rows:
        print("  no metadata files: run `uv run python -m panda_db.metadata` first")
    conn.executemany(
        "INSERT OR IGNORE INTO paper (doi, title, year, journal, first_author) VALUES (?,?,?,?,?)", rows)


def _load_mentions(conn: sqlite3.Connection, line: ProductLine) -> None:
    """Load one reading per paper of a line.

    review.reading() picks the reading: a finished human file, else the model
    output, else the rule output. Human populations state raw values and may
    leave catalog values out; resolve_population fills those in and computes
    the candidate products, exactly as the model extractor does for its own
    output.
    """
    catalog = line.catalog
    # stem -> doi from the metadata files; a paper without a DOI is keyed local:<stem>.
    stem_to_doi = {meta["stem"]: meta["doi"] or f"local:{meta['stem']}" for meta in _metadata_files(line)}
    doi_to_paper_id = {normalise_doi(doi): pid for doi, pid in conn.execute("SELECT doi, id FROM paper")}
    for folder in (line.extracted_dir, line.llm_extracted_dir):
        for stem in sorted(p.stem for p in folder.glob("*.json") if p.stem not in stem_to_doi):
            print(f"  SKIP {stem}: no metadata file, run panda_db.metadata")

    counts: Counter = Counter()
    for stem, doi in sorted(stem_to_doi.items()):
        paper_id = doi_to_paper_id.get(normalise_doi(doi))
        if paper_id is None:
            print(f"  SKIP {stem}: DOI {doi} has no paper row")
            continue
        source, populations = review.reading(stem, line)
        if source is None:
            continue
        if source == "human":
            populations = [resolve_population(p, catalog) for p in populations]
        for pop in populations:
            _insert_mention(conn, line.name, catalog, paper_id, stem, pop, source)
        counts[source] += len(populations)
    print(f"  {line.name}: {counts['human']} human + {counts['model']} model + {counts['rule']} rule mentions loaded")


def _insert_mention(conn: sqlite3.Connection, line_name: str, catalog: Catalog, paper_id: int, stem: str,
                    pop: dict, source: str) -> None:
    """One mention with its property values, its evidence row and its candidate products."""
    cur = conn.execute(
        "INSERT INTO mention (paper_id, product_line, vendor, candidate_count, source, note) VALUES (?,?,?,?,?,?)",
        (paper_id, line_name, pop.get("vendor") or catalog.vendor_words[0], pop["candidate_count"], source,
         pop.get("notes")),
    )
    mention_id = cur.lastrowid
    for attr in catalog.attributes.values():
        value = pop.get(attr.name) or {}
        raw, cat = value.get("raw"), value.get("catalog")
        if raw is not None or cat is not None:
            conn.execute("INSERT INTO mention_value VALUES (?,?,?,?)", (mention_id, attr.name, raw, cat))
    conn.execute(
        "INSERT INTO evidence (mention_id, source_file, page, quote) VALUES (?,?,?,?)",
        (mention_id, stem, pop["page"], pop["quote"]),
    )
    for product_id in pop.get("candidate_products", []):
        conn.execute("INSERT OR IGNORE INTO mention_product (mention_id, product_id) VALUES (?,?)",
                     (mention_id, product_id))


def _create_views(conn: sqlite3.Connection, name: str, catalog: Catalog) -> None:
    """mention_<line> and product_<line>: the rows of one line with one column per property.

    A view is a saved query that reads like a table. These two give each line
    the shape the database had when it held beads only (surface_raw,
    surface_catalog, ...), for the chat tool and for reading the database by
    hand. Line and attribute names are checked identifiers (config._NAME,
    catalog._NAME), so they can be written into the SQL; values never are. A
    bare attribute name is quoted, it may be an SQL keyword such as "group".
    """
    def value(table: str, key: str, column: str, attr: str) -> str:
        # ponytail: one value per property (the first row); a list of values needs GROUP_CONCAT here
        return f"(SELECT {column} FROM {table} v WHERE v.{key} = x.id AND v.attribute = '{attr}' LIMIT 1)"

    mention_cols = []
    for a in catalog.attributes.values():
        mention_cols.append(f"{value('mention_value', 'mention_id', 'raw', a.name)} AS {a.name}_raw")
        if a.kind != "free":
            mention_cols.append(f"{value('mention_value', 'mention_id', 'catalog', a.name)} AS {a.name}_catalog")
    conn.execute(
        f"CREATE VIEW mention_{name} AS SELECT x.id, x.paper_id, x.vendor, x.candidate_count, x.source, x.note, "
        f"{', '.join(mention_cols)} FROM mention x WHERE x.product_line = '{name}'"
    )
    product_cols = [f'{value("product_value", "product_id", "value", a.name)} AS "{a.name}"'
                    for a in catalog.attributes.values() if a.column]
    conn.execute(
        f"CREATE VIEW product_{name} AS SELECT x.id, x.title, {', '.join(product_cols)} "
        f"FROM product x WHERE x.product_line = '{name}'"
    )


if __name__ == "__main__":
    create(product_lines())
