"""``search_<line>_literature`` -- query the PolyAn product literature database, one tool per product line.

Searches product_literature.db (a SQLite database built by the tool-panda
pipeline) for papers that mention products of a product line matching the
given properties. Returns matching papers, the properties found, candidate
catalog product IDs, and the exact quote from the paper.

Configuration:
    PANDA_DB_PATH  path to product_literature.db (required; a tool returns an error if unset)

One tool is registered per product line folder next to the database
(product_literature/<line>/catalogue.yaml), named search_<line>_literature.
Folder names are read at import, so the tools exist even before the first
`make update` has built the database. The search fields are the line's primary
properties as stored in the database (table attribute), each with the
catalog's own value list as enum, read once when the chat starts.

Matching is case-insensitive. A query with a product_id or at least two
properties is narrow and returns full detail with quotes; anything else is
broad and returns a compact list of papers.
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tools import register_tool
from tools.base import ToolContext, ToolResult

if TYPE_CHECKING:
    from config.schema import RagConfig

# Line and attribute names are written into SQL view and column names, so only plain identifiers pass.
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")

_DESC = {
    "de": (
        "Durchsuche die PolyAn-Literaturdatenbank der Produktlinie '{line}': welche Paper welche Produkte verwendet haben. "
        "Breite Anfragen (eine Eigenschaft) geben eine Papierliste zurück; "
        "Zitate sind im Tool-Schritt sichtbar, nicht in der Antwort. "
        "Enge Anfragen (Produkt-ID oder mind. 2 Eigenschaften) geben volle Details inkl. Zitate zurück. "
        "source = human heißt von PolyAn geprüft, model und rule sind maschinell extrahiert. "
        "Schreibe eine kurze Zusammenfassung; reproduziere die Tabelle nicht."
    ),
    "en": (
        "Search the PolyAn literature database of the product line '{line}': which papers used which products. "
        "Broad queries (0-1 property, no product_id) return a compact paper list -- "
        "quotes are shown in the tool step panel, not in the payload. "
        "Narrow queries (product_id given OR 2+ properties specified) return full detail "
        "including quotes and the confirmed flag (true = product number was explicitly written in the paper). "
        "source = human means confirmed by PolyAn; model and rule are machine extractions. "
        "The full results table is already displayed in the tool step panel for the user to verify. "
        "Write a concise natural-language summary: how many papers matched, how many had a confirmed "
        "citation, and any notable patterns. Do not reproduce the table. "
        "Use when the user asks which papers used a specific product type or product of this line."
    ),
}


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


def _attributes(conn: sqlite3.Connection, line: str) -> tuple[list[str], str | None]:
    """(search fields, product number attribute): the line's primary text and diameter
    properties in definition order, and the attribute of kind product_number."""
    rows = conn.execute("SELECT name, kind FROM attribute WHERE product_line = ? AND is_primary = 1 "
                        "ORDER BY position", (line,)).fetchall()
    fields = [r["name"] for r in rows if r["kind"] in ("text", "diameter")]
    number = next((r["name"] for r in rows if r["kind"] == "product_number"), None)
    return fields, number


def _vocabulary(db_path: str, line: str) -> tuple[dict[str, list[str]], int | None]:
    """(values, id length): the catalog's distinct values per search field, so the model picks
    from the real list instead of guessing a spelling, and the digits of a product id.
    Empty when the database cannot be read."""
    try:
        conn = _connect(db_path)
        try:
            fields, _number = _attributes(conn, line)
            values = {
                f: [r[0] for r in conn.execute(
                    f'SELECT DISTINCT "{f}" FROM product_{line} WHERE "{f}" IS NOT NULL ORDER BY "{f}"')]
                for f in fields
            }
            row = conn.execute("SELECT LENGTH(id) FROM product WHERE product_line = ? LIMIT 1", (line,)).fetchone()
            return values, (row[0] if row else None)
        finally:
            conn.close()
    except sqlite3.Error:
        return {}, None


def _schema(cfg: "RagConfig", line: str, name: str) -> dict[str, Any]:
    lang = "de" if (cfg.language or "en").lower().startswith("de") else "en"
    description = cfg.tools.descriptions.get(name) or _DESC[lang].format(line=line)
    db_path = os.environ.get("PANDA_DB_PATH", "")
    vocab, digits = _vocabulary(db_path, line)

    properties: dict[str, Any] = {
        f: {"type": "string", **({"enum": values} if values else {}),
            "description": f"{f.replace('_', ' ').capitalize()} as the catalog writes it. "
                           "Pick the listed value that matches the user's words."}
        for f, values in vocab.items()
    }
    properties["product_id"] = {
        "type": "string",
        "description": f"Exact {f'{digits}-digit ' if digits else ''}PolyAn catalog product number.",
    }
    properties["limit"] = {
        "type": "integer",
        "description": (
            "Maximum results to return. Only set this if the user explicitly "
            "asks for a specific number, e.g. 'find me 5 papers'. "
            "Omit otherwise -- all matching papers are returned."
        ),
    }
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": []},
        },
    }


def _where(fields: list[str]) -> str:
    return "".join(f"\n  AND (LOWER(m.{f}_catalog) = LOWER(:{f}) OR :{f} IS NULL)" for f in fields)


def _query_discovery(conn: sqlite3.Connection, line: str, fields: list[str], params: dict,
                     limit: int | None) -> tuple[list[dict], str]:
    cap = min(limit, 100) if limit else 100
    cols = "".join(f" m.{f}_catalog," for f in fields)
    sql = f"""SELECT
    p.title, p.year, p.doi, p.first_author,{cols}
    MIN(m.source) AS source,
    COUNT(*) AS mention_count
FROM paper p
JOIN mention_{line} m ON m.paper_id = p.id
WHERE 1 = 1{_where(fields)}
GROUP BY p.doi{''.join(f', m.{f}_catalog' for f in fields)}
ORDER BY p.year DESC
LIMIT {cap}"""
    rows = [
        {
            "title": r["title"], "year": r["year"], "doi": r["doi"], "first_author": r["first_author"],
            **{f: r[f"{f}_catalog"] for f in fields},
            "source": r["source"], "mention_count": r["mention_count"],
        }
        for r in conn.execute(sql, params).fetchall()
    ]
    return rows, sql


def _query_verification(conn: sqlite3.Connection, line: str, fields: list[str], number: str | None,
                        params: dict, product_id: str | None, limit: int | None) -> tuple[list[dict], str]:
    limit_clause = f"LIMIT {int(limit)}" if limit is not None else ""
    cols = "".join(f" m.{f}_catalog," for f in fields)
    group = "".join(f", m.{f}_catalog" for f in fields)
    if product_id is not None:
        confirmed = (f"MAX(CASE WHEN m.{number}_raw IS NOT NULL AND m.{number}_catalog = :product_id THEN 1 ELSE 0 END)"
                     if number else "0")
        sql = f"""SELECT
    p.title, p.year, p.doi, p.first_author,{cols}
    mp.product_id,
    {confirmed} AS confirmed,
    MIN(e.page) AS page,
    MIN(e.quote) AS quote,
    m.source
FROM paper p
JOIN mention_{line} m ON m.paper_id = p.id
JOIN evidence e ON e.mention_id = m.id
JOIN mention_product mp ON mp.mention_id = m.id
WHERE mp.product_id = :product_id{_where(fields)}
GROUP BY p.doi, mp.product_id{group}, m.source
ORDER BY p.year DESC
{limit_clause}"""
    else:
        confirmed = f"MAX(CASE WHEN m.{number}_raw IS NOT NULL THEN 1 ELSE 0 END)" if number else "0"
        sql = f"""SELECT
    p.title, p.year, p.doi, p.first_author,{cols}
    mp.product_id,
    {confirmed} AS confirmed,
    MIN(e.page) AS page,
    MIN(e.quote) AS quote,
    m.source
FROM paper p
JOIN mention_{line} m ON m.paper_id = p.id
JOIN evidence e ON e.mention_id = m.id
LEFT JOIN mention_product mp ON mp.mention_id = m.id
WHERE 1 = 1{_where(fields)}
GROUP BY p.doi{group}, mp.product_id, m.source
ORDER BY p.year DESC
{limit_clause}"""
    rows = [
        {
            "title": r["title"], "year": r["year"], "doi": r["doi"], "first_author": r["first_author"],
            **{f: r[f"{f}_catalog"] for f in fields},
            "product_id": r["product_id"], "confirmed": bool(r["confirmed"]),
            "page": r["page"], "quote": r["quote"], "source": r["source"],
        }
        for r in conn.execute(sql, params).fetchall()
    ]
    return rows, sql


def _cell(v: Any) -> str:
    if v is None:
        return ""
    return str(v).replace("|", "\\|").replace("\n", " ").replace("\r", "")


def _as_markdown_table(rows: list[dict], headers: list[str]) -> str:
    header_row = "| " + " | ".join(headers) + " |"
    sep = "| " + " | ".join("---" for _ in headers) + " |"
    lines = [header_row, sep]
    for r in rows:
        lines.append("| " + " | ".join(_cell(r.get(h)) for h in headers) + " |")
    return "\n".join(lines)


async def _search(line: str, args: dict[str, Any]) -> ToolResult:
    db_path = os.environ.get("PANDA_DB_PATH", "")
    if not db_path or not os.path.exists(db_path):
        msg = (
            "PANDA_DB_PATH is not configured or the file does not exist. "
            "Set PANDA_DB_PATH to the absolute path of product_literature.db and run make update."
        )
        return ToolResult(payload={"error": msg}, results=[])

    conn = _connect(db_path)
    try:
        fields, number = _attributes(conn, line)
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = ?",
                            (f"mention_{line}",)).fetchone():
            return ToolResult(payload={"error": f"the database has no product line '{line}' yet: put its product CSV "
                                                f"next to product_literature/{line}/catalogue.yaml (make check names it), "
                                                "then run make update"},
                              results=[])
        params: dict[str, Any] = {f: args.get(f) or None for f in fields}
        # catalogues print `104 00 201` or `105-12-011`; the database keeps the digits
        product_id = "".join(c for c in str(args.get("product_id") or "") if c.isdigit()) or None
        if args.get("product_id") and not product_id:
            # without digits it is no product number; ignoring it would return the whole line as if filtered
            return ToolResult(payload={"error": f"product_id {args['product_id']!r} has no digits; "
                                                "pass the 8-digit product number or leave it out"}, results=[])
        params["product_id"] = product_id
        raw_limit = args.get("limit")
        limit = max(1, int(raw_limit)) if raw_limit is not None else None
        filters = {k: v for k, v in params.items() if v}

        attr_count = sum(1 for f in fields if params[f])
        is_narrow = product_id is not None or attr_count >= 2
        mode = "verification" if is_narrow else "discovery"
        if is_narrow:
            rows, sql = _query_verification(conn, line, fields, number, params, product_id, limit)
            headers = ["title", "first_author", "year", "doi", *fields, "product_id", "confirmed", "page", "quote", "source"]
        else:
            rows, sql = _query_discovery(conn, line, fields, params, limit)
            headers = ["title", "first_author", "year", "doi", *fields, "source", "mention_count"]
    finally:
        conn.close()

    if is_narrow:
        reason = "product_id given" if product_id else f"{attr_count} attributes specified"
        mode_line = f"**Mode: verification** ({reason} -- full detail, no cap)"
    else:
        mode_line = f"**Mode: discovery** ({attr_count} attribute(s) -- compact overview, capped at 100)"

    # Substitute bound parameters into the SQL for display (single-pass, values only, not executable)
    sql_display = re.sub(r":(\w+)", lambda m: repr(params[m.group(1)]) if m.group(1) in params else m.group(0), sql)

    step = (
        mode_line + "\n\n"
        + "```sql\n" + sql_display + "\n```\n\n"
        + _as_markdown_table(rows, headers)
    )

    return ToolResult(
        payload={"mode": mode, "filters_applied": filters, "count": len(rows), "results": rows},
        results=[],
        step_output=step,
    )


def _register(line: str) -> None:
    name = f"search_{line}_literature"

    def build_schema(cfg: "RagConfig") -> dict[str, Any]:
        return _schema(cfg, line, name)

    async def handler(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        return await _search(line, args)

    register_tool(name, build_schema=build_schema)(handler)


for _line in _lines(os.environ.get("PANDA_DB_PATH", "")):
    _register(_line)
