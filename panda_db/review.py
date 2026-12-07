"""Which reading of a paper counts, and which papers still need a look.

Three readings of a paper can exist, one JSON each with the same structure:

    product_literature/<line>/human_extracted/<stem>.json       written and edited by a person
    product_literature/<line>/build/llm_extracted/<stem>.json   the model's reading
    product_literature/<line>/build/extracted/<stem>.json       the rule-based reading

The database loads exactly one of them per paper: the human file when it is
finished (``reviewed_by`` filled in), else the model file, else the rule file,
skipping empty ones. A human file carries raw values and may leave ``catalog``
out; the loader fills it in (see ``extract.resolve_population``).

    uv run python -m panda_db.review              # the backlog of every product line, by priority
    uv run python -m panda_db.review "<stem>"     # write a draft to edit (the line is found by the stem)
"""

import json
import sys
from functools import lru_cache
from pathlib import Path

from panda_db.config import ProductLine, selected_lines
from panda_db.extract import resolve_population

_COMPUTED = ("candidate_products", "candidate_count", "source")
_TRANSLATION = ("catalog", "family", "is_3d")  # what the pipeline adds to a raw word, never what the model said

# Backlog groups in order of urgency; True = always print the paper names.
_GROUPS = (
    ("human file without a converted paper of that name", True),
    ("human file broken", True),
    ("nothing found by either extractor", True),
    ("rule found something, model nothing", True),
    ("draft not finished (reviewed_by empty)", False),
    ("not reviewed, model reading in use", False),
)


@lru_cache(maxsize=None)
def _vocabulary(line: ProductLine) -> dict[str, set[str]]:
    """Legal catalogue values per attribute, from the definition."""
    c = line.catalog
    return {a.name: set(c.values(a.name)) for a in c.attributes.values() if a.kind != "free"}


def _human_path(stem: str, line: ProductLine) -> Path:
    return line.human_extracted_dir / f"{stem}.json"


def line_of(stem: str) -> ProductLine:
    """The product line that has a converted paper of this name, among the lines PRODUCT_LINE selects."""
    searched = selected_lines()
    lines = [line for line in searched if (line.metadata_dir / f"{stem}.json").is_file()]
    if not lines:
        raise SystemExit(f"no converted paper named {stem!r} in {', '.join(l.name for l in searched)}; "
                         "make check lists the data folder")
    if len(lines) > 1:
        raise SystemExit(f"{stem!r} is a paper in {', '.join(l.name for l in lines)}; set PRODUCT_LINE to pick one")
    return lines[0]


def load_human(path: Path, line: ProductLine) -> dict:
    """Read and check a human file. Raises ValueError naming the file and the problem."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"{path.name}: not valid JSON ({e})") from None
    return check(doc, path.name, line)


def check(doc, name: str, line: ProductLine) -> dict:
    """Validate a human file's content in place; the same rules for the editor route and the app."""
    pops = doc.get("populations") if isinstance(doc, dict) else None
    if not isinstance(pops, list):
        raise ValueError(f"{name}: 'populations' must be a list")
    if isinstance(doc.get("reviewed_by"), str) and not doc["reviewed_by"].strip():
        doc["reviewed_by"] = None  # blank initials do not finish a review
    noun = line.catalog.mention_noun  # "population" for beads, "product" for slides and plates
    for i, pop in enumerate(pops, 1):
        if not isinstance(pop, dict) or not isinstance(pop.get("page"), int) or not (pop.get("quote") or "").strip():
            raise ValueError(f"{name}: {noun} {i} needs an integer 'page' and a non-empty 'quote'")
        for attr in line.catalog.attributes.values():
            value = pop.get(attr.name)
            if attr.kind == "free":
                # Raw only: a plain string is accepted and stored as {"raw": ...}.
                if isinstance(value, str):
                    pop[attr.name] = {"raw": value}
                elif value is not None and not isinstance(value, dict):
                    raise ValueError(f"{name}: {noun} {i}: '{attr.name}' must be a string, an object with 'raw' or null")
            elif value is None:
                pop[attr.name] = None
            elif isinstance(value, dict):
                value.setdefault("raw", None)
                if attr.kind == "product_number" and isinstance(value.get("catalog"), str):
                    # pasted as printed, `105 12 011`: the catalogue keeps the digits
                    value["catalog"] = "".join(c for c in value["catalog"] if c.isdigit()) or value["catalog"]
                cat = value.get("catalog")
                if cat is not None and cat not in _vocabulary(line)[attr.name]:
                    raise ValueError(f"{name}: {noun} {i}: {attr.name} catalog value {cat!r} is not in the catalog")
            else:
                raise ValueError(f"{name}: {noun} {i}: '{attr.name}' must be null or an object with 'raw'")
    return doc


def _human(stem: str, line: ProductLine) -> tuple[str | None, dict | None, str | None]:
    """(state, doc, error): state is None (no file), 'draft', 'finished' or 'broken'."""
    path = _human_path(stem, line)
    if not path.exists():
        return None, None, None
    line.catalog  # a broken definition is one loud error here, not a warning per human file
    try:
        doc = load_human(path, line)
    except ValueError as e:
        return "broken", None, str(e)
    return ("finished" if doc.get("reviewed_by") else "draft"), doc, None


def _populations(path: Path) -> list[dict]:
    """A machine file's populations; a file that cannot be read counts as empty and is named."""
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("populations") or []
    except (OSError, ValueError, AttributeError):
        print(f"  WARNING {path.parent.name}/{path.name}: not readable; delete it, make update writes it again")
        return []


def _machine(stem: str, line: ProductLine) -> tuple[str | None, list[dict]]:
    """(source, populations) of the first machine reading that found something.

    The model's raw words are translated again with the current definition: the file keeps the
    translation of the day it was written, and a synonym added since must apply without a new model call.
    """
    for folder, source in ((line.llm_extracted_dir, "model"), (line.extracted_dir, "rule")):
        pops = _populations(folder / f"{stem}.json")
        if pops and source == "model":
            pops = translated(pops, line)
        if pops:
            return source, pops
    return None, []


def translated(pops: list[dict], line: ProductLine) -> list[dict]:
    """Model populations translated with the current definition, as the database and the scorecard read them."""
    return [resolve_population(_raw_words(pop, line), line.catalog) for pop in pops]


def _raw_words(pop: dict, line: ProductLine) -> dict:
    """A model population without the pipeline's translation, so that resolve_population translates it anew."""
    return {k: ({f: x for f, x in v.items() if f not in _TRANSLATION}
                if k in line.catalog.attributes and isinstance(v, dict) else v)
            for k, v in pop.items()}


def reading(stem: str, line: ProductLine) -> tuple[str | None, list[dict]]:
    """The reading the database loads for this paper: (source, populations)."""
    state, doc, error = _human(stem, line)
    if state == "finished":
        return "human", doc["populations"]
    if state == "broken":
        print(f"  WARNING {error}; the machine reading is used until the file is fixed")
    return _machine(stem, line)


def backlog(line: ProductLine) -> tuple[dict[str, list[str]], dict[str, str]]:
    """(groups, errors): papers grouped by what a reviewer should do first, each paper once,
    and the error text per broken human file."""
    stems = sorted(p.stem for p in line.metadata_dir.glob("*.json")) if line.metadata_dir.exists() else []
    known = set(stems)
    groups: dict[str, list[str]] = {label: [] for label, _names in _GROUPS}
    errors: dict[str, str] = {}
    if line.human_extracted_dir.exists():
        groups["human file without a converted paper of that name"] = sorted(
            p.stem for p in line.human_extracted_dir.glob("*.json") if p.stem not in known)
    for stem in stems:
        state, _doc, error = _human(stem, line)
        if state == "finished":
            continue
        model, rule = (bool(_populations(folder / f"{stem}.json")) for folder in (line.llm_extracted_dir, line.extracted_dir))
        if state == "broken":
            groups["human file broken"].append(stem)
            errors[stem] = error
        elif not model and not rule:
            groups["nothing found by either extractor"].append(stem)
        elif rule and not model:
            groups["rule found something, model nothing"].append(stem)
        elif state == "draft":
            groups["draft not finished (reviewed_by empty)"].append(stem)
        else:
            groups["not reviewed, model reading in use"].append(stem)
    return groups, errors


def print_backlog(line: ProductLine, names: bool = False) -> None:
    """One line per group with its count; the urgent groups always name their papers."""
    groups, errors = backlog(line)
    if not any(groups.values()):
        print(f"  {line.name} review backlog: empty")
        return
    print(f"  {line.name} review backlog (make review lists it, make review STEM=\"<stem>\" writes a draft):")
    for label, always in _GROUPS:
        stems = groups[label]
        if not stems:
            continue
        line = f"    {label}: {len(stems)}"
        if names or always:
            line += "\n" + "\n".join(f"      {s}" + (f": {errors[s]}" if s in errors else "") for s in stems)
        print(line)


def draft(stem: str, line: ProductLine) -> Path:
    """Write human_extracted/<stem>.json from the model reading (rule if the model found nothing).

    Raises FileExistsError when a human file exists and KeyError when no converted paper has that stem.
    """
    path = _human_path(stem, line)
    if path.exists():
        raise FileExistsError(f"{path} exists; delete it first to start the review over")
    if not (line.metadata_dir / f"{stem}.json").exists():
        raise KeyError(f"no converted paper named {stem!r} in {line.name}; make check lists the data folder")
    _source, pops = _machine(stem, line)
    doc = {
        "document": stem,
        "reviewed_by": None,
        "notes": None,
        "populations": [
            {**{k: v for k, v in pop.items() if k not in _COMPUTED}, "notes": pop.get("notes")}
            for pop in pops
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    stem = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    if stem:
        try:
            print(f"draft written: {draft(stem, line_of(stem))}\n  edit it, fill in reviewed_by, then make update")
        except (FileExistsError, KeyError) as e:
            raise SystemExit(e.args[0])
    else:
        for _line in selected_lines():
            print_backlog(_line, names=True)
