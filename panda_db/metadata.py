"""Paper metadata: the DOI from the PDF, everything else from Crossref.

Three places can tell us a paper's DOI, tried in this order:

1. The PDF's own metadata fields. Many publishers put the DOI there. 30 of
   the first 84 papers, never wrong.
2. The text of the first two pages, including page headers and footers. That
   is where journals print the DOI, and Docling files it under a separate
   "furniture" layer that the extractor otherwise ignores. Line wraps inside
   a DOI happen around its dot ("AEM .01660-17"), so the match may continue
   across whitespace there and nowhere else, or a page number gets glued on.
3. A Crossref search by the paper's title, taken as the longest heading on
   page one. Accepted only when the returned title matches closely, and a
   journal article wins over a preprint with the same title.

Crossref then supplies title, journal, year and first author, and confirms
the DOI exists at all. A DOI Crossref does not know is asked of DataCite,
the other registry, which covers preprint servers, ResearchGate deposits
and some smaller journals. Each paper is written to build/metadata/<stem>.json
once, so a paper costs one or two requests, ever. A paper without a DOI
gets one: the file says so, the loader keys it as local:<stem>, and the
operator sees a warning naming it.

Usage:
    uv run python -m panda_db.metadata [--force]
"""

from __future__ import annotations

import difflib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pypdfium2 as pdfium
from docling_core.types.doc.document import ContentLayer, DoclingDocument

from panda_db import docling_io
from panda_db.config import ProductLine, selected_lines

_DOI = r"10\.\d{4,9}/(?:(?![\"'<>)\]])[\x21-\x7e])+"
_ANY_DOI = re.compile(_DOI, re.I)
_CUED_DOI = re.compile(r"(?:doi\.org/|doi\s*:?\s*)(" + _DOI + ")", re.I)
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
_HEADINGS = {"section_header", "title"}
_CROSSREF = "https://api.crossref.org/"
_DATACITE = "https://api.datacite.org/dois/"
_HEADERS = {"User-Agent": "tool-panda (https://github.com/aihpi/tool-panda)"}


def normalise_doi(doi: str) -> str:
    """Lower-case, plain hyphens, no resolver prefix, no trailing punctuation."""
    text = doi.strip().lower().translate(_DASHES)
    text = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", text)
    return text.rstrip(" .,;:")


# --- finding the DOI --------------------------------------------------------

def _doi_at(text: str, match: re.Match, group: int) -> str:
    """The matched DOI, joined across one line wrap if the wrap sits at a dot."""
    doi = match.group(group)
    rest = re.match(r"\s+((?:(?![\"'<>)\]])[\x21-\x7e])+)", text[match.end():])
    if rest and (doi.endswith(".") or rest.group(1).startswith(".")):
        doi += rest.group(1)
    return normalise_doi(doi)


def dois_in_text(text: str) -> list[str]:
    """Candidate DOIs in the text, those introduced by 'doi:' or 'doi.org/' first.

    Page one can name a supplement's DOI before the paper's own, so the caller
    tries the candidates in order until Crossref confirms one.
    """
    seen: list[str] = []
    for regex, group in ((_CUED_DOI, 1), (_ANY_DOI, 0)):
        for m in regex.finditer(text):
            doi = _doi_at(text, m, group)
            if doi not in seen:
                seen.append(doi)
    return seen


def _doi_from_pdf(stem: str, line: ProductLine) -> str | None:
    pdf = line.pdf_dir / f"{stem}.pdf"
    if not pdf.exists():
        return None
    for value in pdfium.PdfDocument(str(pdf)).get_metadata_dict().values():
        m = _ANY_DOI.search(str(value))
        if m:
            return normalise_doi(m.group(0))
    return None


def _first_pages(doc: DoclingDocument, pages: int = 2) -> str:
    layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
    parts = []
    for item, _level in doc.iterate_items(included_content_layers=layers):
        prov = getattr(item, "prov", None)
        if prov and prov[0].page_no <= pages:
            text = docling_io._text_of(item)
            if text:
                parts.append(text)
    return "\n".join(parts)


def _title(doc: DoclingDocument) -> str:
    """The longest heading on page one. Journal names are short, titles are not."""
    best = ""
    for item, _level in doc.iterate_items():
        prov = getattr(item, "prov", None)
        if prov and prov[0].page_no == 1 and str(getattr(item, "label", "")).split(".")[-1].lower() in _HEADINGS:
            text = docling_io._text_of(item)
            if len(text) > len(best):
                best = text
    return re.sub(r"\s+", " ", best)


# --- Crossref ---------------------------------------------------------------

def _get(url: str) -> dict | None:
    """One registry request. None on 404 only; rate limiting is retried, then raised.

    A short pause before every request keeps a run over many papers inside
    the registries' limits. Rate limiting must never look like "not found",
    or a paper silently ends up with the wrong DOI via the title fallback.
    """
    for attempt in range(3):
        time.sleep(1)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=_HEADERS), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429 and attempt < 2:
                time.sleep(10)
                continue
            raise
    raise RuntimeError(f"{url} keeps rate limiting; wait a minute and rerun")


def _crossref(path: str) -> dict | None:
    found = _get(_CROSSREF + path)
    return found["message"] if found else None


def _by_doi(doi: str) -> dict | None:
    """The registry record for a DOI: Crossref first, DataCite second."""
    work = _crossref("works/" + urllib.parse.quote(doi, safe=""))
    if work is None:
        found = _get(_DATACITE + urllib.parse.quote(doi, safe=""))
        if found:
            work = work_from_datacite(found["data"]["attributes"])
    return work


def work_from_datacite(attributes: dict) -> dict:
    """A DataCite record reshaped into the few Crossref fields `record` reads."""
    creator = (attributes.get("creators") or [{}])[0]
    container = (attributes.get("container") or {}).get("title")
    return {
        "DOI": attributes["doi"],
        "type": (attributes.get("types") or {}).get("resourceTypeGeneral"),
        "title": [t["title"] for t in attributes.get("titles") or []],
        "container-title": [container] if container else [],
        "publisher": attributes.get("publisher"),
        "issued": {"date-parts": [[attributes.get("publicationYear")]]},
        "author": [{"family": creator.get("familyName") or creator.get("name")}],
    }


def _by_title(title: str) -> dict | None:
    """Best close title match, a journal article before a preprint of the same paper."""
    found = _crossref("works?rows=3&query.bibliographic=" + urllib.parse.quote(title))
    close = [
        w for w in (found or {}).get("items") or []
        if w.get("title") and title_similarity(title, w["title"][0]) >= 0.85
    ]
    close.sort(key=lambda w: w.get("type") != "journal-article")
    return close[0] if close else None


def title_similarity(a: str, b: str) -> float:
    norm = lambda s: re.sub(r"\s+", " ", s).strip().lower()
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def record(stem: str, doi: str | None, work: dict | None, doi_source: str, fallback_title: str) -> dict:
    """What the loader reads. `work` is a Crossref work object, or None when unverified."""
    issued = ((work or {}).get("issued") or {}).get("date-parts") or [[None]]
    authors = (work or {}).get("author") or [{}]
    return {
        "stem": stem,
        "doi": normalise_doi(work["DOI"]) if work else doi,
        "verified": work is not None,
        "doi_source": doi_source,
        "title": ((work or {}).get("title") or [fallback_title or stem])[0],
        # preprints have no journal; the server that hosts them stands in
        "journal": ((work or {}).get("container-title") or [(work or {}).get("publisher")])[0],
        "year": issued[0][0],
        "first_author": authors[0].get("family"),
    }


# --- pipeline step -----------------------------------------------------------

def metadata_for(stem: str, line: ProductLine) -> dict:
    doc = docling_io.load(stem, line)
    doi, source, work = _doi_from_pdf(stem, line), "pdf", None
    if doi:
        work = _by_doi(doi)
    if work is None:
        source = "text"
        for candidate in dois_in_text(_first_pages(doc))[:3]:
            doi = doi or candidate
            work = _by_doi(candidate)
            if work:
                doi = candidate
                break
    title = _title(doc)
    if work is None and title:
        work = _by_title(title)
        if work:
            doi, source = normalise_doi(work["DOI"]), "title"
    if work is None and doi is None:
        source = "none"
    return record(stem, doi, work, source, title)


def build_all(line: ProductLine, force: bool = False) -> None:
    """Write build/metadata/<stem>.json for every converted paper of a line that lacks a verified one."""
    line.metadata_dir.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in line.docling_dir.glob("*.json"))
    done = 0
    for stem in stems:
        out = line.metadata_dir / f"{stem}.json"
        if out.exists() and not force and json.loads(out.read_text(encoding="utf-8")).get("verified"):
            continue
        meta = metadata_for(stem, line)
        out.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        done += 1
        if meta["doi"] is None:
            print(f"  WARNING {stem}: no DOI found, will be keyed as local:{stem}. Title used: {meta['title']!r}")
        elif not meta["verified"]:
            print(f"  WARNING {stem}: DOI {meta['doi']} not confirmed by Crossref, kept as found")
        else:
            print(f"  {stem}: {meta['doi']} ({meta['doi_source']})")
    print(f"Metadata: {done} written, {len(stems) - done} already present -> {line.metadata_dir}")


if __name__ == "__main__":
    for _line in selected_lines():
        build_all(_line, force="--force" in sys.argv)
