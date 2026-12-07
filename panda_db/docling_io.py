"""Read a converted Docling JSON into page-numbered text.

The one place that knows Docling's format. Two details matter:

- a TableItem has no `.text`, so its cells are serialised explicitly. Without
  this, whole tables vanish -- and reagent tables are where suppliers are often
  named.
- page numbers come from `item.prov`, which is the reason we use Docling at all:
  an evidence quote without a page is useless to whoever checks it. A paragraph
  that runs across a page break is one item with one prov entry per page, each
  carrying the character span printed on that page, so the text is split by
  those spans. Putting the whole item on its first page would move a sentence
  printed on page 10 to page 9.
"""

import json
from pathlib import Path

from docling_core.types.doc.document import DoclingDocument, TableItem

from panda_db.config import ProductLine


def load(stem: str, line: ProductLine) -> DoclingDocument:
    """Load a converted document of a product line by filename stem, e.g. 'Kage_2020_SciReports_2'."""
    return DoclingDocument.load_from_json(line.docling_dir / f"{stem}.json")


def _text_of(item) -> str:
    if isinstance(item, TableItem):
        return " | ".join(c.text.strip() for c in item.data.table_cells if c.text)
    return (getattr(item, "text", "") or "").strip()


def pages(doc: DoclingDocument) -> dict[int, str]:
    """Page number -> all text printed on that page."""
    by_page: dict[int, list[str]] = {}
    for item, _level in doc.iterate_items():
        text = _text_of(item)
        if not text:
            continue
        prov = getattr(item, "prov", None) or []
        page_numbers = {p.page_no for p in prov}
        if len(page_numbers) > 1 and not isinstance(item, TableItem):
            # One item printed on several pages. Each prov says which characters sit
            # on its page; several provs on the same page are one contiguous slice,
            # so a sentence running across them stays intact.
            for page in sorted(page_numbers):
                spans = [p.charspan for p in prov if p.page_no == page]
                part = text[min(s for s, _ in spans):max(e for _, e in spans)].strip()
                if part:
                    by_page.setdefault(page, []).append(part)
        else:
            by_page.setdefault(prov[0].page_no if prov else 0, []).append(text)
    return {page: "\n".join(parts) for page, parts in sorted(by_page.items())}


def text_length(path: Path) -> int:
    """Characters of text in a converted file, read without validating the schema.

    A few hundred for a whole paper means a scan without a text layer: Docling
    without OCR sees no words, and every later step would silently find nothing.
    """
    texts = json.loads(path.read_text(encoding="utf-8")).get("texts", [])
    return sum(len(item.get("text", "")) for item in texts)
