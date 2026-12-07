"""Four tools over product_literature.db: find_papers, describe_paper, count_papers, lookup_product.

The database is built by the tool-panda pipeline (make update) and opened read-only. It covers every
product line next to it (product_literature/<line>/catalogue.yaml), so a new line needs no new tool.

| Tool           | Answers                                                                   |
|----------------|---------------------------------------------------------------------------|
| find_papers    | which papers used products like these, in tiers, with quotes and file names |
| describe_paper | which products one paper used, every line                                 |
| count_papers   | how many papers, grouped by year, journal, line or a property             |
| lookup_product | what a product number is, which catalogue products match a description    |

The user's wording is mapped to catalogue values by the line's synonyms, line words and vendor words stored
in the database. A database without those tables is older than this file: every tool answers with the
instruction to run make update. One without line words was built from older definitions: the answer names make check.

Configuration:
    PANDA_DB_PATH  path to product_literature.db (required; a tool returns an error if unset)
"""

from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import quote

from tools import register_tool
from tools.base import ToolContext, ToolResult

if TYPE_CHECKING:
    from config.schema import RagConfig

# Line and attribute names are written into SQL view and column names, so only plain identifiers pass.
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

def _lines(db_path: str) -> list[str]:
    """The product line folders next to the database, with a definition, in name order."""
    root = Path(db_path).parent if db_path else None
    if root is None or not root.is_dir():
        return []
    return sorted(p.parent.name for p in root.glob("*/catalogue.yaml") if _NAME.match(p.parent.name))


def _connect(db_path: str) -> sqlite3.Connection:
    # Read-only URI: the file arrives through a read-only mount and must never be written here.
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


_NEW_TABLES = ("line_word", "vendor_word", "synonym")
_OLD_DB = "the database is older than the tool; run make update"
_OLD_DEFINITIONS = ("the product definitions predate the tool: run make check, copy each definition it reports as "
                    "differs, then make update")


def _handler(fn, table=None):
    """The one path every tool takes: database present and new enough, opened read-only, closed again.
    fn(conn, args) returns the payload; table(payload) is the step output shown to the user, errors keep the
    default. A bad argument from the model (a year in words, a list for a text) gives an error, never a failed turn."""
    async def handler(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        db_path = os.environ.get("PANDA_DB_PATH", "")
        if not db_path or not os.path.exists(db_path):
            return ToolResult(payload={"error": _NO_DB}, results=[])
        conn = _connect(db_path)
        try:
            have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if not set(_NEW_TABLES) <= have:
                payload = {"error": _OLD_DB}
            elif not conn.execute("SELECT 1 FROM line_word LIMIT 1").fetchone():
                payload = {"error": _OLD_DEFINITIONS}  # built by make update from data-folder copies without line words
            else:
                payload = fn(conn, args)
        except (ValueError, TypeError) as exc:
            payload = {"error": f"invalid argument: {exc}; pass years and limit as numbers, product and line as text"}
        finally:
            conn.close()
        step = table(payload) if table and "error" not in payload else None
        return ToolResult(payload=payload, results=[], step_output=step)

    return handler


# ---------------------------------------------------------------------------
# Understanding the question: the user's product wording -> catalogue values per line.
# The rule of panda_db.extract, ported: the chat container has no panda_db, a test keeps both in step.
# ---------------------------------------------------------------------------

# Diameters as written: µ (U+00B5) or μ (U+03BC), "µ m" with a space, "6,5" with a comma. The m is
# case-sensitive so that µM (micromolar) is no diameter. Catalogue cells read "6.5 µm" or "451-500 nm".
_MICRON_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*[µμu]\s?m\b")
_NM_RANGE_RE = re.compile(r"(\d+)\s*[-–]\s*(\d+)\s*nm\b", re.IGNORECASE)
_NM_SINGLE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*nm\b", re.IGNORECASE)
_CATALOGUE_MICRON = re.compile(r"^(\d+(?:\.\d+)?)\s*[µμ]m$")
_CATALOGUE_RANGE = re.compile(r"^(\d+)\s*-\s*(\d+)\s*nm$")
_MICRON_TOLERANCE_NM = 1000.0  # a measured size differs slightly from the catalogue's size class
# What is left of a description once the understood wordings are blanked: a size as one item ("100 µm"), else words.
_LEFTOVER = re.compile(r"\d+(?:[.,]\d+)?(?:\s*[-–]\s*\d+)?\s*(?:[µμu]\s?m|nm)\b|\w+(?:-\w+)*", re.IGNORECASE)


# NamedTuple, not dataclass: dataclass needs the module in sys.modules, which the test loader leaves out.
class AttrDef(NamedTuple):
    kind: str                  # text or diameter
    values: list[str]           # catalogue values, sorted
    synonyms: dict[str, str]    # wording -> catalogue value, in definition order
    strip_prefix: str | None    # "PolyAn ": "Red4" names "PolyAn Red4"
    variant_prefix: str | None  # "3D-": Carboxy and 3D-Carboxy are variants of one chemistry


class LineDef(NamedTuple):
    words: list[str]                # line words: the line's generic nouns (beads, Objektträger)
    attributes: dict[str, AttrDef]  # the text and diameter attributes, in definition order
    vendor_words: list[str]         # the vendor's names (polyan): a question may say them, they name nothing


def _definitions(conn: sqlite3.Connection) -> dict[str, LineDef]:
    """Every line's line words, vendor words and matchable attributes, as `make update` stored them.
    Line and attribute names are checked identifiers, so later queries may write them into SQL."""
    defs = {r[0]: LineDef([], {}, []) for r in conn.execute("SELECT name FROM product_line ORDER BY name")
            if _NAME.match(r[0])}
    for line, name, kind, strip, variant in conn.execute(
            "SELECT product_line, name, kind, strip_prefix, variant_prefix FROM attribute "
            "WHERE kind IN ('text', 'diameter') ORDER BY product_line, position"):
        if line in defs and _NAME.match(name):
            defs[line].attributes[name] = AttrDef(kind, [], {}, strip, variant)
    for line, name, value in conn.execute(
            "SELECT DISTINCT p.product_line, v.attribute, v.value FROM product_value v "
            "JOIN product p ON p.id = v.product_id"):
        if line in defs and name in defs[line].attributes:
            defs[line].attributes[name].values.append(value)
    for line_def in defs.values():
        for attr in line_def.attributes.values():
            attr.values.sort()
    for line, name, wording, value in conn.execute(
            "SELECT product_line, attribute, wording, value FROM synonym ORDER BY rowid"):
        if line in defs and name in defs[line].attributes:
            defs[line].attributes[name].synonyms[wording] = value
    for line, word in conn.execute("SELECT product_line, word FROM line_word ORDER BY rowid"):
        if line in defs:
            defs[line].words.append(word)
    for line, word in conn.execute("SELECT product_line, word FROM vendor_word ORDER BY rowid"):
        if line in defs:
            defs[line].vendor_words.append(word)
    return defs


def _word(wording: str) -> re.Pattern:
    # no letter or digit on either side: unlike \b this also works for "NHS (hydrophilic)" and "µClear®";
    # nor a decimal point before, so "r = 0.96" is no 96-well plate
    return re.compile(r"(?<![\w.])" + re.escape(wording) + r"(?!\w)", re.IGNORECASE)


def _wordings(attr: AttrDef) -> list[tuple[re.Pattern, str]]:
    """(pattern, value) per wording, as extract._text_patterns: synonyms, catalogue spellings and their
    strip_prefix short forms, longer first; at equal length a synonym before a spelling; each wording once."""
    entries = list(attr.synonyms.items())
    for value in attr.values:
        entries.append((value, value))
        if attr.strip_prefix and value.startswith(attr.strip_prefix):
            if short := value[len(attr.strip_prefix):].strip():
                entries.append((short, value))
    seen: set[str] = set()
    result = []
    for wording, value in sorted(entries, key=lambda e: -len(e[0])):
        if wording.lower() not in seen:
            seen.add(wording.lower())
            result.append((_word(wording), value))
    return result


def _interval(raw: str) -> tuple[float, float]:
    """A catalogue diameter in nm, as catalog.parse_diameter: "6.5 µm" -> (6500, 6500), "451-500 nm" -> (451, 500)."""
    if m := _CATALOGUE_MICRON.match(raw.strip()):
        return float(m.group(1)) * 1000, float(m.group(1)) * 1000
    if m := _CATALOGUE_RANGE.match(raw.strip()):
        return float(m.group(1)), float(m.group(2))
    raise ValueError(f"unrecognised diameter: {raw!r}")


def _best_diameter(nm: float, values: list[str]) -> str | None:
    """As extract._best_diameter: a µm size within ±1 µm (halfway goes to the larger), or the nm range
    that contains the size (overlapping ranges: the closest midpoint)."""
    best, best_dist, best_nm = None, float("inf"), 0.0
    for raw in values:
        low, high = _interval(raw)
        if low == high:
            dist = abs(low - nm)
            if dist <= _MICRON_TOLERANCE_NM and (dist < best_dist or (dist == best_dist and low > best_nm)):
                best, best_dist, best_nm = raw, dist, low
        elif low <= nm <= high:
            dist = abs((low + high) / 2 - nm)
            if dist < best_dist:
                best, best_dist = raw, dist
    return best


def _find_diameters(text: str, values: list[str]) -> list[tuple[str, tuple[int, int]]]:
    """(catalogue value, span) of every size with a catalogue match; extract._find_diameter takes the
    first of these: µm sizes, then nm ranges, then single nm sizes outside a range."""
    hits = []
    for m in _MICRON_RE.finditer(text):
        if best := _best_diameter(float(m.group(1).replace(",", ".")) * 1000, values):
            hits.append((best, m.span()))
    for m in _NM_RANGE_RE.finditer(text):
        if best := _best_diameter((float(m.group(1)) + float(m.group(2))) / 2, values):
            hits.append((best, m.span()))
    for m in _NM_SINGLE_RE.finditer(text):
        if _NM_RANGE_RE.search(text[max(0, m.start() - 6):m.end() + 6]):
            continue  # part of a range, tried above
        if best := _best_diameter(float(m.group(1).replace(",", ".")), values):
            hits.append((best, m.span()))
    return hits


def _find(attr: AttrDef, text: str, line_words: list[tuple[int, int]]) -> list[tuple[str, tuple[int, int]]]:
    """(catalogue value, span) of every occurrence of the attribute's wordings, longest wording first.
    An occurrence inside a line word or an earlier occurrence at least as long does not count: "slides"
    and "glass slides" set nothing, "PS plate" sets the substrate, "3D-Carboxy" holds no second Carboxy."""
    if attr.kind == "diameter":
        return _find_diameters(text, attr.values)
    taken, hits = list(line_words), []
    for pattern, value in _wordings(attr):
        for m in pattern.finditer(text):
            start, end = m.span()
            if not any(s < end and start < e and e - s >= end - start for s, e in taken):
                taken.append((start, end))
                hits.append((value, (start, end)))
    return hits


def _understand(defs: dict[str, LineDef], description: str | None, line: str | None) -> dict:
    """The lines to search and the catalogue values the description names in each.

    A line word selects its line and sets no property; a property wording longer than a line word in
    it still counts. `line` names its line like a line word and restricts the search to it. Without a
    named line, the lines with a value in the description are searched; with neither, every line,
    unless the description has words: then nothing is understood and no line is searched. Returns
    lines (line -> attribute -> values in text order), not_understood (words that name nothing in the
    searched lines; vendor words never count), elsewhere (such a word -> the lines not searched that
    know it) and line_only (named lines without a value).
    """
    text = description or ""
    by_word: dict[str, set[str]] = {}
    for name, line_def in defs.items():
        for word in line_def.words:
            by_word.setdefault(word.lower(), set()).add(name)
    named: set[str] = {line} if line else set()
    word_spans: list[tuple[int, int]] = []
    for word, names in by_word.items():
        for m in _word(word).finditer(text):
            named |= names
            word_spans.append(m.span())

    found: dict[str, dict[str, list[str]]] = {}
    spans: dict[str, list[tuple[int, int]]] = {}
    for name, line_def in defs.items():  # every line, for elsewhere
        found[name], spans[name] = {}, []
        for attr_name, attr in line_def.attributes.items():
            if hits := sorted(_find(attr, text, word_spans), key=lambda h: h[1]):
                found[name][attr_name] = list(dict.fromkeys(value for value, _ in hits))
                spans[name] += [span for _, span in hits]

    candidates = [n for n in defs if not line or n == line]
    if line:
        searched = candidates
    elif named:
        searched = [n for n in candidates if n in named]
    else:
        searched = [n for n in candidates if found[n]] or candidates
    vendor_spans = [m.span() for w in {w for d in defs.values() for w in d.vendor_words} for m in _word(w).finditer(text)]
    rest = list(text)
    for start, end in word_spans + vendor_spans + [span for n in searched for span in spans[n]]:
        rest[start:end] = " " * (end - start)
    words = list(_LEFTOVER.finditer("".join(rest)))
    if words and not named and not any(found[n] for n in searched):
        searched = []  # never an unfiltered search for a description nothing of which was understood
    elsewhere: dict[str, list[str]] = {}
    for w in words:
        if known := [n for n in defs if n not in searched and any(s < w.end() and w.start() < e for s, e in spans[n])]:
            elsewhere[w.group()] = known
    return {
        "lines": {n: found[n] for n in searched},
        "not_understood": [w.group() for w in words],
        "elsewhere": elsewhere,
        "line_only": [n for n in searched if n in named and not found[n]],
    }


def _cell(v: Any) -> str:
    if v is None:
        return ""
    return str(v).replace("|", "\\|").replace("\n", " ").replace("\r", "")


def _doi_link(doi: str | None) -> str | None:
    """The DOI as a link to doi.org for the tables the user sees; parentheses are encoded so the link stays whole."""
    return f"[{doi}](https://doi.org/{quote(doi, safe='/;:')})" if doi else None


def _as_markdown_table(rows: list[dict], headers: list[str]) -> str:
    """The table the user sees in the tool step; a first column numbers its rows from 1."""
    lines = ["| # | " + " | ".join(headers) + " |", "| --- | " + " | ".join("---" for _ in headers) + " |"]
    for i, r in enumerate(rows, start=1):
        lines.append(f"| {i} | " + " | ".join(_cell(r.get(h)) for h in headers) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# find_papers: which papers used products like this, in tiers, across every line.
# ---------------------------------------------------------------------------

_LIMIT = 20  # rows of a list the model gets unless it passes limit: about the papers or products one answer of at most 250 words can name
_TIERS = ("stated", "from_product", "partly")
_NUMBER_TIERS = ("printed", "possible")
_NO_DB = ("PANDA_DB_PATH is not configured or the file does not exist. "
          "Set PANDA_DB_PATH to the absolute path of product_literature.db and run make update.")
_FIND_DESC = (
    "Find the papers that used PolyAn products like the ones described, across all product lines. "
    "Pass the user's own words as product, untranslated, or a product number as printed. "
    "Routing: which papers, which products, how many: database tools; content of papers: `rag_retrieve`; "
    "content about papers with a product: `find_papers` first, then `rag_retrieve` with `document` set to each "
    "returned `file`. "
    "Tiers: stated (the paper states every requested property), from_product (the paper names one product "
    "that has them), partly (the paper contradicts nothing, some requested properties are not stated: say "
    "'possibly'). For a product number: printed (the paper prints it) and possible (the paper's product group "
    "contains it: never say used). source human means reviewed by PolyAn. The tables are shown to the user in "
    "the tool step: summarize, do not repeat them."
)
_FIND_NOTE = ("stated: the paper states every requested property. from_product: the paper names one product "
              "(printed number or a single candidate) that has them. partly: some requested properties are not "
              "stated, none contradicted; say 'possibly', never 'used'. Properties not requested are not filtered.")
_NUMBER_NOTE = ("printed: the paper prints this number. possible: the paper's product fits a group of "
                "candidate_count products that contains this number; never say it used this product.")


def _accepts(attr: AttrDef, requested: list[str]) -> tuple[set[str], dict[str, str]]:
    """(stored values that match, stored value -> requested variant it leaves open). With a variant_prefix P
    and both variants in the catalogue, V matches V and P+V; P+V matches P+V and leaves a stored V open."""
    match, open_, p = set(requested), {}, attr.variant_prefix
    for v in requested:
        if p and v.startswith(p) and v[len(p):] in attr.values:
            open_[v[len(p):]] = v
        elif p and p + v in attr.values:
            match.add(p + v)
    return match, {k: v for k, v in open_.items() if k not in match}


def _mentions(conn: sqlite3.Connection, lines, years: dict) -> list[dict]:
    """The mentions of the lines in the years: paper, first evidence, stated catalogue values per attribute
    (None for a stated value the catalogue lacks), product number, candidates, and the values of the one
    product the mention identifies (its printed number in the catalogue, or its single candidate)."""
    # ponytail: reads every value and candidate and filters here; push the line filter into SQL at ~100k mentions
    mentions = {r["id"]: {**dict(r), "values": {}, "number": None, "printed": False, "candidates": []}
                for r in conn.execute(
                    "SELECT m.id, m.paper_id, m.product_line, m.candidate_count, m.source, p.doi, p.title, p.year, "
                    "p.first_author, e.source_file, e.page, e.quote FROM mention m JOIN paper p ON p.id = m.paper_id "
                    "LEFT JOIN evidence e ON e.id = (SELECT MIN(id) FROM evidence WHERE mention_id = m.id) "
                    "WHERE (:year_from IS NULL OR p.year >= :year_from) AND (:year_to IS NULL OR p.year <= :year_to) "
                    "ORDER BY m.id", years)
                if r["product_line"] in lines}
    for mention_id, attribute, kind, raw, catalog in conn.execute(
            "SELECT v.mention_id, v.attribute, a.kind, v.raw, v.catalog FROM mention_value v "
            "JOIN mention m ON m.id = v.mention_id JOIN attribute a ON a.product_line = m.product_line AND a.name = v.attribute"):
        if m := mentions.get(mention_id):
            if kind == "product_number":
                m["number"], m["printed"] = catalog, raw is not None and catalog is not None
            else:
                m["values"].setdefault(attribute, []).append(catalog)
    for mention_id, product_id in conn.execute("SELECT mention_id, product_id FROM mention_product ORDER BY product_id"):
        if m := mentions.get(mention_id):
            m["candidates"].append(product_id)
    for m in mentions.values():
        m["single"] = m["candidates"][0] if m["candidate_count"] == 1 and m["candidates"] else None
    ids = sorted({i for m in mentions.values() for i in (m["number"], m["single"]) if i})
    products: dict[str, dict[str, set[str]]] = {}
    for product_id, attribute, value in conn.execute(
            f"SELECT p.id, v.attribute, v.value FROM product p LEFT JOIN product_value v ON v.product_id = p.id "
            f"WHERE p.id IN ({', '.join('?' * len(ids))})", ids):
        products.setdefault(product_id, {}).setdefault(attribute, set()).add(value)
    for m in mentions.values():
        m["product"] = products.get(m["number"]) or products.get(m["single"])
    return list(mentions.values())


def _tier(m: dict, accepts: dict[str, tuple[set[str], dict[str, str]]]) -> int | None:
    """The mention's index in _TIERS, or None; sets its matched and not_stated. A stated value the catalogue
    lacks counts as different. A product the mention identifies decides what the paper leaves open: it lifts
    the mention to from_product (matched then shows the product's values) or excludes it."""
    m["matched"], m["not_stated"], different = {}, [], False
    for attr, (match, open_) in accepts.items():
        stored = m["values"].get(attr, [])
        if hit := next((v for v in stored if v in match), None):
            m["matched"][attr] = hit
        elif hit := next((v for v in stored if v in open_), None):
            m["matched"][attr] = hit
            m["not_stated"].append(f"{attr}: {open_[hit]} or {hit}")
        elif stored:
            different = True
        else:
            m["not_stated"].append(attr)
    if not different and not m["not_stated"]:
        return 0
    if m["product"] is not None:
        if not all(m["product"].get(a, set()) & match for a, (match, _) in accepts.items()):
            return None
        m["not_stated"] = [a for a, (match, _) in accepts.items() if m["matched"].get(a) not in match]
        m["matched"] = {a: min(m["product"][a] & match) for a, (match, _) in accepts.items()}
        return 1
    return 2 if not different and m["matched"] else None


def _ranked(found: list[tuple[tuple, dict]], tiers: tuple[str, ...]) -> dict[str, list[dict]]:
    """The best mention per paper by key (tier index first), each tier ordered by key, newest first, first author."""
    best: dict[int, tuple[tuple, dict]] = {}
    for key, m in found:
        if m["paper_id"] not in best or key < best[m["paper_id"]][0]:
            best[m["paper_id"]] = (key, m)
    ranked: dict[str, list[dict]] = {t: [] for t in tiers}
    for key, m in sorted(best.values(), key=lambda b: (b[0], -(b[1]["year"] or 0), b[1]["first_author"] or "")):
        ranked[tiers[key[0]]].append(m)
    return ranked


def _tiers(conn: sqlite3.Connection, defs: dict[str, LineDef], lines: dict[str, dict[str, list[str]]],
           years: dict) -> dict[str, list[dict]]:
    """Per tier of _TIERS the best mention of each paper. lines: line -> attribute -> requested catalogue values;
    any value of an attribute matches (OR), every attribute must (AND)."""
    accepts = {n: {a: _accepts(defs[n].attributes[a], v) for a, v in attrs.items()} for n, attrs in lines.items()}
    found = []
    for m in _mentions(conn, lines, years):
        if (tier := _tier(m, accepts[m["product_line"]])) is not None:
            found.append(((tier,), m))
    return _ranked(found, _TIERS)


def _paper_row(m: dict, tier: str) -> dict:
    """A result row: the paper, its full-text index file and the mention's evidence. A number search compares
    no properties and its tier says whether the number is printed, so its rows leave those columns out."""
    row = {
        "paper": " ".join(str(x) for x in (m["first_author"], m["year"]) if x) or m["title"],
        "title": m["title"], "doi": m["doi"], "line": m["product_line"], "source": m["source"],
        "file": f"{m['source_file']}.pdf" if m["source_file"] else None,
    }
    if tier == "possible":
        row["candidate_count"] = m["candidate_count"]
    elif tier != "printed":
        row |= {"number_printed": m["printed"], "matched": m.get("matched", {}), "not_stated": m.get("not_stated", [])}
    return row | {"page": m["page"], "quote": m["quote"]}


def _step(payload: dict) -> str:
    """Per tier with papers: how many of them the model received, then those rows."""
    parts = []
    for tier, total in payload["totals"].items():
        rows = payload["tiers"][tier]
        if total:
            parts.append(f"**{tier}**: {len(rows)} of {total}" + ("\n\n" + _as_markdown_table(
                [{**r, "doi": _doi_link(r["doi"]),
                  **({"matched": ", ".join(f"{k}: {v}" for k, v in r["matched"].items()),
                      "not_stated": ", ".join(r["not_stated"])} if "matched" in r else {})} for r in rows],
                [h for h in rows[0] if h != "file"]) if rows else ""))
    return "\n\n".join(parts) or "No papers."


def _limit(args: dict[str, Any]) -> int:
    """The rows of a list the model receives: limit, or _LIMIT when limit is missing, empty or below 1."""
    n = int(args.get("limit") or 0)
    return n if n > 0 else _LIMIT


def _years(args: dict[str, Any]) -> dict:
    return {k: int(args[k]) if args.get(k) not in (None, "") else None for k in ("year_from", "year_to")}


def _unused(understood: dict) -> list[str]:
    """The note on the words of the description that filtered nothing, so that the model never reports them as applied."""
    words = understood["not_understood"]
    return [f"Not used as a filter: {', '.join(words)}. Tell the user, or retry with catalogue wording."] if words else []


def _resolve(conn: sqlite3.Connection, defs: dict[str, LineDef], args: dict[str, Any]) -> tuple[dict, str | None, dict | None]:
    """(understood, product number, error) of the line, product and product_number arguments, shared by the
    database tools. A number decides: understood then names its line; without one, product is understood."""
    line, product = str(args.get("line") or "").strip().lower() or None, args.get("product") or None
    if line and line not in defs:
        return {}, None, {"error": f"unknown line {line!r}; the lines are: {', '.join(defs)}"}
    if written := str(args.get("product_number") or "").strip():
        number = "".join(c for c in written if c.isdigit())
        if not number:
            return {}, None, {"error": f"product number {written!r} has no digits; pass the number as printed or leave it out"}
        known = conn.execute("SELECT product_line FROM product WHERE id = ?", (number,)).fetchone()
        if not known:
            printing = [r[0] for r in conn.execute(
                "SELECT DISTINCT m.product_line FROM mention_value v JOIN mention m ON m.id = v.mention_id "
                "WHERE v.attribute = 'product_number' AND v.catalog = ? AND v.raw IS NOT NULL ORDER BY 1", (number,))]
            if not printing:
                return {}, None, {"error": f"product number {written} ({number}) is in no PolyAn catalogue"}
            if line and line not in printing:
                return {}, None, {"error": f"product number {written} is printed in {' and '.join(printing)} papers, not {line}"}
            # ponytail: a number printed in two lines uses the first; none occurs in the data
            return {"lines": {printing[0]: {"product_number": [number]}}, "not_understood": [], "unlisted": True}, number, None
        if line and known[0] != line:
            return {}, None, {"error": f"product number {written} is a {known[0]} product, not {line}"}
        return {"lines": {known[0]: {"product_number": [number]}}, "not_understood": []}, number, None
    understood = _understand(defs, product, line)
    if understood["elsewhere"]:
        searched = " or ".join(understood["lines"])
        return understood, None, {
            "error": "; ".join(f"{w} is a {' and '.join(ls)} value, not a {searched} value"
                               for w, ls in understood["elsewhere"].items())
                     + ": ask which line is meant, or retry without restricting the line",
            "understood": understood["lines"], "not_understood": understood["not_understood"]}
    # a line named next to a line with values ("NHS slides and beads"): its whole line would read as filtered
    if understood["line_only"] and any(understood["lines"].values()):
        return understood, None, {
            "error": "; ".join(f"{n}: no property understood for this line; ask which {n} property is meant, "
                               f"or search {n} separately" for n in understood["line_only"]),
            "understood": understood["lines"], "not_understood": understood["not_understood"]}
    # unknown words and no property: never the whole line; only line and vendor words mean the whole line
    if understood["not_understood"] and not any(understood["lines"].values()):
        return understood, None, {
            "error": f"not understood: {', '.join(understood['not_understood'])}; {product!r} names no product "
                     "property. For application or method words (microscopy, ELISA) search the paper texts with "
                     f"{_FULLTEXT}. Ask the user "
                     "or retry with these properties (three example values each)",
            "not_understood": understood["not_understood"],
            "attributes": {n: {a: d.values[:3] for a, d in defs[n].attributes.items()}
                           for n in understood["lines"] or defs}}
    return understood, None, None


def _printed_possible(conn: sqlite3.Connection, line: str, number: str, years: dict) -> dict[str, list[dict]]:
    """Per tier of _NUMBER_TIERS the best mention of each paper: printed, or its product group holds the number."""
    found = [((0,), m) if m["printed"] and m["number"] == number else ((1, m["candidate_count"]), m)
             for m in _mentions(conn, [line], years)
             if (m["printed"] and m["number"] == number) or number in m["candidates"]]
    return _ranked(found, _NUMBER_TIERS)


def _papers(conn: sqlite3.Connection, args: dict[str, Any]) -> dict:
    defs = _definitions(conn)
    years = _years(args)
    understood, number, error = _resolve(conn, defs, args)
    if error:
        return error
    note = _unused(understood)
    if number:
        (line,) = understood["lines"]
        ranked = _printed_possible(conn, line, number, years)
        note.append(_NUMBER_NOTE)
        if understood.get("unlisted"):
            note.append("This number is in no current PolyAn catalogue; the papers print it.")
        if args.get("product"):
            note.append("The product number decides; the description was not used.")
    else:
        ranked = _tiers(conn, defs, understood["lines"], years)
        note.append(_FIND_NOTE)

    rows = [(tier, _paper_row(m, tier)) for tier, ms in ranked.items() for m in ms][:_limit(args)]
    listed: dict[str, list[dict]] = {tier: [] for tier in ranked}
    for tier, row in rows:
        listed[tier].append(row)
    return {
        "understood": understood["lines"], "not_understood": understood["not_understood"], "tiers": listed,
        "totals": {tier: len(ms) for tier, ms in ranked.items()}, "listed": len(rows), "note": " ".join(note),
    }


_FULLTEXT = "rag_retrieve"  # the template's name of its full-text tool; every schema build reads the configured one


# ---------------------------------------------------------------------------
# describe_paper: every PolyAn product of one paper, every line, with quotes.
# ---------------------------------------------------------------------------

_DESCRIBE_DESC = (
    "All PolyAn products one paper used, every product line, with quotes. Use for 'what does paper X use'. "
    "Pass the paper as the user writes it: a DOI, 'Author et al. (2021)', an author surname, or title words. "
    "If the reference is ambiguous the result lists candidates (paper, title, year, file) to choose from: ask "
    "the user or call again with a more exact reference. Each mention gives the line, the values as written "
    "(raw) and as in the catalogue, whether the product number is printed, how many catalogue products fit "
    "(candidate_count), source (human means reviewed by PolyAn), page and quote."
)


def _fold(text: str) -> str:
    """Lower case without accents, umlauts and hyphens alike: Röckendorf, Rockendorf and Roeckendorf fold to one."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return re.sub(r"([aou])e", r"\1", text.replace("\u2010", "-").replace("\u2011", "-"))


def _match_papers(conn: sqlite3.Connection, written: str) -> tuple[list[sqlite3.Row], int | None]:
    """(papers, missing year) for a written reference: exact DOI; else first-author surname plus year; else surname;
    else all title words. The surname is every word of it, anywhere in the reference ("das Paper von Di Natale").
    More than one author match is narrowed by the other words that all occur in the title. A year no paper of
    the author has gives the author's papers and that year."""
    papers = conn.execute("SELECT id, doi, title, year, first_author FROM paper ORDER BY year, first_author, id").fetchall()
    text = written.casefold().strip()
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", text)
    if hits := [p for p in papers if p["doi"] and p["doi"].casefold() == doi]:
        return hits, None
    words = re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*|\d+", _fold(text))
    year = next((int(w) for w in words if len(w) == 4 and w.isdigit()), None)
    names = [w for w in words if not w.isdigit() and w not in ("et", "al", "and")]
    if names:
        surname = {p["id"]: _fold(p["first_author"] or "").split() for p in papers}
        found = [p for p in papers if (s := surname[p["id"]]) and any(names[i:i + len(s)] == s for i in range(len(names)))]
        missing = year if found and year and not any(p["year"] == year for p in found) else None
        found = [p for p in found if not year or missing or p["year"] == year]
        if len(found) > 1 and (narrowed := [p for p in found if all(w in _fold(p["title"] or "") for w in names
                                                                    if w not in surname[p["id"]])]):
            found = narrowed
        if found:
            return found, missing
    return [p for p in papers if names and all(w in _fold(p["title"] or "") for w in names)], None


def _describe(conn: sqlite3.Connection, args: dict[str, Any]) -> dict:
    written = str(args.get("paper") or "").strip()
    if not written:
        return {"error": "pass paper: a DOI, 'Author et al. (year)', a surname or title words"}
    found, missing = _match_papers(conn, written)
    if not found:
        return {"matches": 0, "message": f"No paper matches {written!r}. Try the DOI, the first author's surname or title words."}
    if len(found) > 1 or missing:
        label = lambda p: " ".join(str(x) for x in (p["first_author"], p["year"]) if x) or p["title"]
        files = {r[0]: f"{r[1]}.pdf" for r in conn.execute(
            "SELECT m.paper_id, e.source_file FROM mention m JOIN evidence e ON e.mention_id = m.id "
            "GROUP BY m.paper_id") if r[1]}
        return {"matches": len(found), "listed": min(len(found), _LIMIT), "message": (f"No paper of this author is from {missing}; the author's papers follow. " if missing
                                    else "More than one paper matches. ")
                           + "Choose one and call again with its DOI, or the surname, year and title words.",
                "candidates": [{"paper": label(p), "title": p["title"], "year": p["year"], "doi": p["doi"],
                                "file": files.get(p["id"])} for p in found[:_LIMIT]]}
    p = found[0]
    ms = [m for m in _mentions(conn, _lines_in(conn), {"year_from": None, "year_to": None}) if m["paper_id"] == p["id"]]
    raw: dict[int, dict[str, list[dict]]] = {}
    for mention_id, attribute, r, catalog in conn.execute(
            "SELECT mention_id, attribute, raw, catalog FROM mention_value ORDER BY rowid"):
        raw.setdefault(mention_id, {}).setdefault(attribute, []).append({"raw": r, "catalog": catalog})
    mentions = []
    for m in ms:
        row = _paper_row(m, "stated")
        mentions.append({"line": row["line"], "values": raw.get(m["id"], {}), "number_printed": row["number_printed"],
                         "candidate_count": m["candidate_count"], "source": row["source"],
                         "page": row["page"], "quote": row["quote"]})
    paper = _paper_row(ms[0], "stated") if ms else {"file": None}
    return {"matches": 1, "paper": {"title": p["title"], "doi": p["doi"], "year": p["year"], "file": paper["file"],
                                    "mentions": mentions}}


def _describe_table(payload: dict) -> str:
    if "paper" not in payload:
        rows = payload.get("candidates")
        return (f"{payload['listed']} of {payload['matches']} papers match\n\n"
                + _as_markdown_table([{**r, "doi": _doi_link(r["doi"])} for r in rows], ["paper", "title", "year", "doi"])
                if rows else payload["message"])
    rows = [{"line": m["line"], "values": ", ".join(f"{a}: {v['catalog'] or v['raw']}" for a, vs in m["values"].items() for v in vs),
             "number_printed": m["number_printed"], "source": m["source"], "page": m["page"], "quote": m["quote"]}
            for m in payload["paper"]["mentions"]]
    return _as_markdown_table(rows, ["line", "values", "number_printed", "source", "page", "quote"])


def _lines_in(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT product_line FROM mention")]


# ---------------------------------------------------------------------------
# count_papers and lookup_product: overviews and the catalogue, read-only.
# ---------------------------------------------------------------------------

_COUNT_DESC = (
    "Count the papers on PolyAn products, grouped by year, journal, product line or a product property "
    "(e.g. surface, dimensionality). Use for 'how many papers', 'per year', 'which journals', 'what surfaces "
    "were used'. Optionally restrict by product (the user's own words), product number, line and years. "
    "Not for listing the papers: use find_papers."
)
_LOOKUP_DESC = (
    "Look up PolyAn catalogue products: pass a product number to learn what it is (line, title, properties), "
    "or a description in the user's own words to list the products that match. Use for 'what is product "
    "104 00 201', 'which products are 3D-NHS slides'. A description or a line also returns every value of the matching "
    "products per property, with its number of products. Not for papers: use find_papers."
)
_COUNT_NOTE = ("counts: line -> key -> number of distinct papers. A paper is counted under every value it states. "
               "papers: distinct papers over every line, a paper of two lines once. "
               "from_product: papers that state no value but whose one identified product has it. not_stated: "
               "papers with neither. {rest}")


def _count(conn: sqlite3.Connection, args: dict[str, Any]) -> dict:
    defs = _definitions(conn)
    group = str(args.get("group_by") or "").strip().lower()
    named = {a for d in defs.values() for a in d.attributes}
    if group not in ("year", "journal", "line") and group not in named:
        return {"error": f"unknown group_by {group!r}; valid: year, journal, line, or a property: "
                         + "; ".join(f"{n}: {', '.join(d.attributes)}" for n, d in defs.items())}
    years = _years(args)
    understood, number, error = _resolve(conn, defs, args)
    if error:
        return error
    searched = list(understood["lines"])
    lacking = [n for n in searched if group in named and group not in defs[n].attributes]
    if group in named and len(lacking) == len(searched):
        return {"error": f"{group!r} is no property of {' or '.join(searched)}; valid: year, journal, line, or a property: "
                         + "; ".join(f"{n}: {', '.join(defs[n].attributes)}" for n in searched)}
    journals = dict(conn.execute("SELECT id, journal FROM paper"))
    counts, total, rest, papers = {}, {}, {}, set()
    from_product, not_stated = {}, {}
    for line, requested in understood["lines"].items():
        if line in lacking:
            continue
        # counted: printed, or stated and from_product; rest: possible, or partly (as find_papers, best tier per paper)
        ms = _mentions(conn, [line], years)
        if number:
            qualifying = [m for m in ms if m["printed"] and m["number"] == number]
            others = {m["paper_id"] for m in ms if number in m["candidates"]}
        else:
            accepts = {a: _accepts(defs[line].attributes[a], v) for a, v in requested.items()}
            tiers = [(_tier(m, accepts), m) for m in ms]
            qualifying = [m for t, m in tiers if t in (0, 1)]
            others = {m["paper_id"] for t, m in tiers if t == 2}
        by_paper: dict[int, list[dict]] = {}
        for m in qualifying:
            by_paper.setdefault(m["paper_id"], []).append(m)
        rest[line], total[line], tally = len(others - set(by_paper)), len(by_paper), Counter()
        papers |= set(by_paper)
        from_product[line], not_stated[line] = Counter(), 0
        for paper_id, qs in by_paper.items():
            keys = {"year": [str(qs[0]["year"] or "unknown")], "journal": [journals[paper_id] or "unknown"],
                    "line": [line]}.get(group) or [v for q in qs for v in q["values"].get(group, []) if v]
            if keys:
                tally.update(set(keys))
            elif products := {v for q in qs for v in (q["product"] or {}).get(group, ())}:
                from_product[line].update(products)
            else:
                not_stated[line] += 1
        counts[line] = dict(sorted(tally.items(), key=(lambda kv: kv[0]) if group == "year" else (lambda kv: (-kv[1], kv[0]))))
    payload = {"counts": counts, "total": total, "papers": len(papers), "understood": understood["lines"],
               "not_understood": understood["not_understood"]}
    if group in named:
        payload |= {"from_product": {k: dict(v) for k, v in from_product.items()}, "not_stated": not_stated}
    if number:
        payload["possible_total"] = rest
        note = ("The product number decides. possible_total: papers whose product group contains the number; "
                "not counted, never say they used it.")
    else:
        payload["partly_total"] = rest
        note = "partly_total: papers that contradict nothing but do not state every requested property; not counted."
    if lacking:
        counted = " and ".join(n for n in searched if n not in lacking)
        note = f"{' and '.join(lacking)} have no property {group}; only {counted} is counted. " + note
    payload["note"] = " ".join(_unused(understood) + [_COUNT_NOTE.format(rest=note)])
    return payload


def _count_table(payload: dict) -> str:
    keys = {k: payload[k] for k in ("from_product", "not_stated", "possible_total", "partly_total") if k in payload}
    rows = [{"line": line, "key": key, "papers": n} for line, c in payload["counts"].items() for key, n in c.items()]
    for name, per_line in keys.items():
        for line, n in per_line.items():
            if n := n if isinstance(n, int) else sum(n.values()):
                rows.append({"line": line, "key": f"{name} (not in the counts)", "papers": n})
    return _as_markdown_table(rows, ["line", "key", "papers"]) if rows else "No papers."


def _lookup_table(payload: dict) -> str:
    if "product" in payload:
        p = payload["product"]
        values = ", ".join(f"{a}: {'/'.join(vs)}" for a, vs in p["values"].items())
        return _as_markdown_table([{"id": p["id"], "line": p["line"], "title": p["title"], "values": values}],
                                  ["id", "line", "title", "values"])
    parts = []
    for line, r in payload["lines"].items():
        values = [{"property": a, "values": ", ".join(f"{v} ({n})" for v, n in vs.items())} for a, vs in r["values"].items()]
        parts.append(f"**{line}**: {r['listed']} of {r['total']} products"
                     + ("\n\n" + _as_markdown_table(values, ["property", "values"]) if values else "")
                     + ("\n\n" + _as_markdown_table(r["products"], ["id", "title"]) if r["products"] else ""))
    return "\n\n".join(parts)


def _lookup(conn: sqlite3.Connection, args: dict[str, Any]) -> dict:
    defs = _definitions(conn)
    understood, number, error = _resolve(conn, defs, args)
    if error:
        return error
    if not number and not args.get("product") and not args.get("line"):
        return {"error": "pass product_number, or product: the description in the user's words"}
    if number and understood.get("unlisted"):
        (line,) = understood["lines"]
        n = len(_printed_possible(conn, line, number, _years({}))["printed"])
        return {"error": f"product number {number} is in no current PolyAn catalogue; {n} papers print it; find_papers lists them"}
    if number:
        title = conn.execute("SELECT product_line, title FROM product WHERE id = ?", (number,)).fetchone()
        values: dict[str, list[str]] = {}
        for attribute, value in conn.execute(
                "SELECT attribute, value FROM product_value WHERE product_id = ? ORDER BY rowid", (number,)):
            values.setdefault(attribute, []).append(value)
        return {"product": {"id": number, "line": title[0], "title": title[1], "values": values}}
    lines = {}
    for line, requested in understood["lines"].items():
        accepts = {a: _accepts(defs[line].attributes[a], v)[0] for a, v in requested.items()}
        have: dict[str, dict[str, set[str]]] = {}
        for product_id, attribute, value in conn.execute(
                "SELECT p.id, v.attribute, v.value FROM product p JOIN product_value v ON v.product_id = p.id "
                "WHERE p.product_line = ?", (line,)):
            have.setdefault(product_id, {}).setdefault(attribute, set()).add(value)
        ids = sorted(i for i, vs in have.items() if all(vs.get(a, set()) & match for a, match in accepts.items()))
        titles = dict(conn.execute("SELECT id, title FROM product WHERE product_line = ?", (line,)))
        values: dict[str, Counter] = {a: Counter() for a in defs[line].attributes}
        for i in ids:
            for a, vs in have[i].items():
                values.setdefault(a, Counter()).update(vs)
        listed = ids[:_limit(args)]
        lines[line] = {"understood": requested, "total": len(ids), "listed": len(listed),
                       "values": {a: dict(c.most_common()) for a, c in values.items() if c},
                       "products": [{"id": i, "title": titles[i]} for i in listed]}
    note = ("total: every matching product; listed: the products in products, by number; values: every value of "
            "the matching products per property, with its number of products. Every property requested is matched.")
    return {"lines": lines, "not_understood": understood["not_understood"], "note": " ".join(_unused(understood) + [note])}


def _database_tool(name: str, description: str, properties: dict, fn, table=None, required: tuple = ()) -> None:
    def build_schema(cfg: "RagConfig") -> dict[str, Any]:
        global _FULLTEXT  # ToolContext does not carry the configured name, so the schema build passes it to the errors
        _FULLTEXT = getattr(getattr(cfg, "tool", None), "name", None) or "rag_retrieve"
        lines = _lines(os.environ.get("PANDA_DB_PATH", ""))
        props = {k: ({**v, "enum": lines} if k == "line" and lines else v) for k, v in properties.items()}
        return {"type": "function", "function": {
            "name": name, "description": cfg.tools.descriptions.get(name) or description,
            "parameters": {"type": "object", "required": list(required), "properties": props}}}

    register_tool(name, build_schema=build_schema)(_handler(fn, table))


_PRODUCT = {"type": "string", "description": "The products in the user's own words, untranslated: properties, sizes, "
            "line words (e.g. '3D-Epoxy slides', 'Streptavidin-Beads 6,5 µm', 'NHS'). "
            "Every property the user names belongs here, also when line is set."}
_NUMBER = {"type": "string", "description": "A PolyAn product number as printed, e.g. '104 00 201'."}
_LINE = {"type": "string", "description": "Only this product line."}
_YEARS = {"year_from": {"type": "integer"}, "year_to": {"type": "integer"}}
_database_tool("find_papers", _FIND_DESC, {
    "product": _PRODUCT, "product_number": _NUMBER, "line": _LINE,
    **_YEARS, "limit": {"type": "integer", "default": _LIMIT, "description": "Number of papers to return, best tier first."}},
    _papers, _step)
_database_tool("describe_paper", _DESCRIBE_DESC, {
    "paper": {"type": "string", "description": "The paper as written: DOI, 'Warmt et al. (2021)', a surname or title words."}},
    _describe, _describe_table, required=("paper",))
_database_tool("count_papers", _COUNT_DESC, {
    "group_by": {"type": "string", "description": "year, journal, line, or a product property such as surface or dimensionality."},
    "product": _PRODUCT, "product_number": _NUMBER, "line": _LINE, **_YEARS}, _count, _count_table, required=("group_by",))
_database_tool("lookup_product", _LOOKUP_DESC, {
    "product_number": _NUMBER, "product": _PRODUCT, "line": _LINE,
    "limit": {"type": "integer", "default": _LIMIT, "description": "Number of products to list per line."}}, _lookup, _lookup_table)
