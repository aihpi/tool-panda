"""Rule-based extraction: finds product mentions in converted papers.

Processes text chunks that name the vendor or contain a product number, looks
for the catalogue's attributes in a small window around them, and resolves what
it finds to candidate products. Which attributes exist, how they are written and
what their legal values are comes from the catalogue definition
(``panda_db.catalog``); nothing here is specific to one product line.

Output per paper: ``build/extracted/<stem>.json``. Compare against
``build/llm_extracted/`` with ``panda_db.compare``.

    uv run python -m panda_db.extract [--force]
"""

import json
import re
import sys
from functools import lru_cache

from panda_db import docling_io
from panda_db.config import ProductLine, selected_lines
from panda_db.catalog import Attribute, Catalog

# Diameter patterns. Both µ (U+00B5) and μ (U+03BC) appear in the wild, and
# Docling sometimes renders the unit as "µ m" with a space before the m. The m
# is case-sensitive so that "µM" (micromolar) is not read as a diameter.
_MICRON_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*[µμu]\s?m\b")
_NM_RANGE_RE = re.compile(r"(\d+)\s*[-–]\s*(\d+)\s*nm\b", re.IGNORECASE)
_NM_SINGLE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*nm\b", re.IGNORECASE)

# Papers report flow-cytometry measurements that differ slightly from the
# catalogue's nominal size class. Allow ±1 µm when matching micron diameters.
_MICRON_TOLERANCE_NM = 1000.0


# ---------------------------------------------------------------------------
# Pattern builders (once per catalogue object)
# ---------------------------------------------------------------------------

def _variant(attr: Attribute, catalog: Catalog, value: str) -> tuple[str | None, bool | None]:
    """(family, is_3d) for an attribute with ``variant_prefix``: is_3d is True when
    the value names the prefixed variant, None when both variants exist and the
    wording cannot tell them apart, False when only the plain one exists."""
    if not attr.variant_prefix:
        return None, None
    family = value.removeprefix(attr.variant_prefix)
    if value.startswith(attr.variant_prefix):
        return family, True
    return family, None if len(catalog.variants(attr.name, family)) > 1 else False


def _text_patterns(attr: Attribute, catalog: Catalog) -> list[tuple[re.Pattern, str, str | None, bool | None]]:
    """(pattern, value, family, is_3d) per wording.

    One rule for every text attribute: a value is recognised by the synonyms
    listed for it and by the catalogue's own spelling, plus its ``strip_prefix``
    shorthand, longer wordings first. So "3D-Aldehyde" wins over "aldehyde" and
    a catalogue cell that reads like prose ("Low Aggregation") is a wording
    like any other; that is the price of one rule.
    """
    entries = list(attr.synonyms.items())
    for value in catalog.values(attr.name):
        entries.append((value, value))
        if attr.strip_prefix and value.startswith(attr.strip_prefix):
            short = value[len(attr.strip_prefix):].strip()
            if short:
                entries.append((short, value))
    seen: set[str] = set()
    result = []
    for wording, value in sorted(entries, key=lambda e: -len(e[0])):
        if wording.lower() in seen:
            continue
        seen.add(wording.lower())
        family, is_3d = _variant(attr, catalog, value)
        # no letter or digit on either side: unlike \b this also works for "NHS (hydrophilic)" and "µClear®";
        # nor a decimal point before, so "r = 0.96" is no 96-well plate
        result.append((re.compile(r"(?<![\w.])" + re.escape(wording) + r"(?!\w)", re.IGNORECASE), value, family, is_3d))
    return result


@lru_cache(maxsize=None)
def _patterns(catalog: Catalog) -> dict:
    """Everything the finders need, built once per catalogue object."""
    number = next((a for a in catalog.attributes.values() if a.kind == "product_number"), None)
    return {
        "vendor": re.compile(r"\b(?:" + "|".join(map(re.escape, catalog.vendor_words)) + r")\b", re.IGNORECASE),
        "text": {a.name: _text_patterns(a, catalog) for a in catalog.attributes.values() if a.kind == "text"},
        "number": (number, re.compile(number.pattern), {pid[:number.prefix] for pid in catalog.by_id}) if number and number.pattern else None,
    }


# ---------------------------------------------------------------------------
# Attribute finders (search one text window)
# ---------------------------------------------------------------------------

def _find_product_numbers(text: str, catalog: Catalog) -> list[dict]:
    """Every product number in the text whose leading digits open a catalogue id."""
    spec = _patterns(catalog)["number"]
    if spec is None:
        return []
    attr, pattern, prefixes = spec
    result, seen = [], set()
    for m in pattern.finditer(text):
        digits = "".join(c for c in m.group(0) if c.isdigit())
        if len(digits) != catalog.id_length or digits[:attr.prefix] not in prefixes or digits in seen:
            continue
        seen.add(digits)
        result.append({"raw": m.group(0).strip(), "catalog": digits})
    return result


def _best_diameter(nm: float, catalog: Catalog) -> str | None:
    """Return the catalogue diameter string closest to nm, within tolerance.

    Micron diameters get ±1000 nm tolerance: a paper reporting "8.7 µm"
    should match the catalogue's "8.5 µm" or "9 µm". A value halfway between
    two sizes ("11.5 µm") goes to the larger one: PolyAn's size class is the
    diameter rounded to whole µm (PolyAn_Artikelnummern_Beads.pdf). Submicron
    ranges require the value to fall inside the range; where ranges overlap
    (475-525 nm sits across 451-500 and 501-550), the one whose midpoint is
    closest wins, so the result does not depend on catalogue order.
    """
    best, best_dist, best_nm = None, float("inf"), 0.0
    for diam_str, diam in catalog.diameters.items():
        if diam.low_nm == diam.high_nm:
            dist = abs(diam.low_nm - nm)
            if dist <= _MICRON_TOLERANCE_NM and (dist < best_dist or (dist == best_dist and diam.low_nm > best_nm)):
                best, best_dist, best_nm = diam_str, dist, diam.low_nm
        elif diam.contains(nm):
            dist = abs((diam.low_nm + diam.high_nm) / 2 - nm)
            if dist < best_dist:
                best, best_dist = diam_str, dist
    return best


def _find_diameter(text: str, catalog: Catalog) -> dict | None:
    """Return {raw, catalog} for the first diameter in text."""
    for m in _MICRON_RE.finditer(text):
        nm = float(m.group(1).replace(",", ".")) * 1000
        match = _best_diameter(nm, catalog)
        if match:
            return {"raw": m.group(0), "catalog": match}
    for m in _NM_RANGE_RE.finditer(text):
        mid = (float(m.group(1)) + float(m.group(2))) / 2
        match = _best_diameter(mid, catalog)
        if match:
            return {"raw": m.group(0), "catalog": match}
    # Single nm values: skip when they're clearly part of a range already matched
    for m in _NM_SINGLE_RE.finditer(text):
        context = text[max(0, m.start() - 6) : m.end() + 6]
        if _NM_RANGE_RE.search(context):
            continue
        nm = float(m.group(1).replace(",", "."))
        match = _best_diameter(nm, catalog)
        if match:
            return {"raw": m.group(0), "catalog": match}
    return None


def _find_text(attr: Attribute, text: str, catalog: Catalog) -> dict | None:
    """Return {raw, catalog} for the first wording of a text attribute in text,
    plus {family, is_3d} for an attribute with variants."""
    for pattern, value, family, is_3d in _patterns(catalog)["text"][attr.name]:
        m = pattern.search(text)
        if m:
            found = {"raw": m.group(0), "catalog": value}
            if attr.variant_prefix:
                found.update({"family": family, "is_3d": is_3d})
            return found
    return None


def _find(attr: Attribute, text: str, catalog: Catalog) -> dict | None:
    """The finder for one attribute of kind text or diameter."""
    if attr.kind == "diameter":
        return _find_diameter(text, catalog)
    if attr.kind == "text":
        return _find_text(attr, text, catalog)
    raise ValueError(f"no finder for kind {attr.kind!r}")


# ---------------------------------------------------------------------------
# Text chunking
# ---------------------------------------------------------------------------

def _chunks(page_text: str) -> list[str]:
    """Split page text into chunks for processing.

    Docling table rows come through as pipe-delimited strings; each row is
    kept as one chunk. Prose is split into sentences.
    """
    result = []
    for line in page_text.split("\n"):
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            result.append(line)
        else:
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                s = sentence.strip()
                if s:
                    result.append(s)
    return result


def _is_vendor(chunk: str, catalog: Catalog) -> bool:
    """Does the chunk name the vendor or cite one of its product numbers?"""
    return bool(_patterns(catalog)["vendor"].search(chunk)) or bool(_find_product_numbers(chunk, catalog))


# ---------------------------------------------------------------------------
# Candidate resolution
# ---------------------------------------------------------------------------

def _resolve_candidates(found: dict[str, dict | None], catalog: Catalog) -> list[str]:
    """Product ids satisfying every catalogue value found.

    Only primary text and diameter attributes narrow the product set; secondary
    ones are stored, not used to identify. An attribute with variants whose
    wording cannot tell them apart (``is_3d`` None) is searched in both
    variants and the results combined: a paper writing "carboxylated" may mean
    Carboxy or 3D-Carboxy.
    """
    identifying = [a for a in catalog.primary if a.kind in ("text", "diameter")]
    constraints = {a.name: (found.get(a.name) or {}).get("catalog") for a in identifying}
    for attr in identifying:
        value = found.get(attr.name)
        if attr.variant_prefix and value and value.get("is_3d") is None:
            family = value.get("family") or (value.get("catalog") or "").removeprefix(attr.variant_prefix)
            variants = catalog.variants(attr.name, family) if family else ()
            ids: set[str] = set()
            for variant in variants or (value.get("catalog"),):
                ids.update(p.id for p in catalog.matching(**{**constraints, attr.name: variant}))
            return sorted(ids)
    return [p.id for p in catalog.matching(**constraints)]


def resolve_population(pop: dict, catalog: Catalog) -> dict:
    """Fill in what a population does not state: catalogue values and candidates.

    Each attribute is None or ``{"raw": ..., "catalog": ...}``. An attribute
    that has ``raw`` but no ``catalog`` key gets its catalogue value from the
    finders above; a present ``catalog`` (also ``None``) is kept as written,
    because a person may have decided that a value does not resolve. Used by
    the model extractor on its raw output and by the loader on human files.
    """
    out = dict(pop)
    number = None
    for attr in catalog.attributes.values():
        if attr.kind == "free" or (attr.name not in pop and not attr.primary):
            continue
        value = dict(pop[attr.name]) if pop.get(attr.name) else None
        if value and "catalog" not in value:
            raw = value.get("raw") or ""
            if attr.kind == "product_number":
                digits = "".join(c for c in raw if c.isdigit())
                known = _patterns(catalog)["number"]
                value["catalog"] = digits if known and len(digits) == catalog.id_length and digits[:attr.prefix] in known[2] else None
            else:
                found = _find(attr, raw, catalog) or {}
                if attr.variant_prefix:
                    value.update({k: found.get(k) for k in ("catalog", "family", "is_3d")})
                else:
                    value["catalog"] = found.get("catalog")
        elif value and attr.variant_prefix:
            if value["catalog"]:
                # A catalogue value written by hand is exact: "Carboxy" is not "3D-Carboxy",
                # whatever family/is_3d a draft still carries from the machine reading.
                # ponytail: the keys are called family/is_3d after the beads' 3D surfaces; rename when a second variant attribute exists
                value["family"] = value["catalog"].removeprefix(attr.variant_prefix)
                value["is_3d"] = value["catalog"].startswith(attr.variant_prefix)
            else:
                # No catalogue value: keep family and is_3d as written (the ambiguous case).
                value.setdefault("family", None)
                value.setdefault("is_3d", None)
        out[attr.name] = value
        if attr.kind == "product_number":
            number = value

    if number and number["catalog"] in catalog.by_id:
        candidates = [number["catalog"]]
    else:
        candidates = _resolve_candidates(out, catalog)
    out["candidate_products"] = candidates
    out["candidate_count"] = len(candidates)
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract(stem: str, line: ProductLine) -> dict:
    """Extract product populations from one document of a product line. Returns the output dict."""
    catalog = line.catalog
    number = next((a for a in catalog.primary if a.kind == "product_number"), None)
    others = [a for a in catalog.primary if a.kind != "product_number"]
    page_texts = docling_io.pages(docling_io.load(stem, line))
    populations = []

    for page_num, page_text in sorted(page_texts.items()):
        page_chunks = _chunks(page_text)
        for i, chunk in enumerate(page_chunks):
            if not _is_vendor(chunk, catalog):
                continue

            # Table rows are self-contained; prose uses a 3-chunk window
            # so that attributes split across adjacent sentences are found.
            window = chunk if "|" in chunk else "\n".join(page_chunks[max(0, i - 1) : i + 2])

            numbers = _find_product_numbers(window, catalog) if number else []
            found = {a.name: _find(a, window, catalog) for a in others}
            if not numbers and not any(found.values()):
                continue

            base = {"page": page_num, "quote": chunk, "vendor": catalog.vendor_words[0]}
            if numbers:
                # Each product number listed in the window becomes its own population.
                # This handles the common pattern "(PolyAn, 11000006, 11010006, 11020006)".
                for pn in numbers:
                    ids = [pn["catalog"]] if pn["catalog"] in catalog.by_id else []
                    populations.append({**base, number.name: pn, **found,
                                        "candidate_products": ids, "candidate_count": len(ids), "source": "rule"})
            else:
                ids = _resolve_candidates(found, catalog)
                populations.append({**base, **({number.name: None} if number else {}), **found,
                                    "candidate_products": ids, "candidate_count": len(ids), "source": "rule"})

    return {"document": stem, "populations": populations}


def extract_all(line: ProductLine, force: bool = False) -> None:
    """Extract every converted paper of a line that has no output yet (all of them with force)."""
    line.extracted_dir.mkdir(parents=True, exist_ok=True)
    stems = sorted(p.stem for p in line.docling_dir.glob("*.json"))
    ran = 0
    for stem in stems:
        out = line.extracted_dir / f"{stem}.json"
        if out.exists() and not force:
            continue
        try:
            result = extract(stem, line)
        except (ValueError, OSError) as e:  # a converted file being rewritten or broken: keep the last output
            print(f"  WARNING {stem}: converted file not readable ({type(e).__name__}), rule output kept as it was")
            continue
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        ran += 1
    print(f"Rule extraction: {ran} ran, {len(stems) - ran} skipped -> {line.extracted_dir}")


if __name__ == "__main__":
    for _line in selected_lines():
        extract_all(_line, force="--force" in sys.argv)
