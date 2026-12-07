"""The product catalogue as an in-memory lookup, shaped by a definition file.

``product_literature/<line>/catalogue.yaml`` names the CSV and declares the attributes the
pipeline extracts, each with a kind:

    text            column values plus synonyms, matched as whole words
                    (a pattern with one group cuts the value out of the cell)
    diameter        µm values and nm ranges, matched by size
    product_number  a pattern in the text; the digits of a match form the id
    free            a raw value only, no catalogue value

Every vocabulary is read off the CSV, so it cannot drift from the products. A
definition that does not fit the CSV fails at load with the problem named.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml


# Catalogue diameters come in two shapes: an exact micron value or a submicron
# range. Both the micro sign and a Greek mu occur in the wild, so accept either.
_MICRON = re.compile(r"^(\d+(?:\.\d+)?)\s*[µμ]m$")
_SUBMICRON = re.compile(r"^(\d+)\s*-\s*(\d+)\s*nm$")

_KINDS = ("text", "diameter", "product_number", "free")
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")  # usable as a JSON key and later as an SQL identifier


@dataclass(frozen=True)
class Diameter:
    """A catalogue diameter normalised to a nanometre interval.

    Micron values become degenerate intervals (``8.5 µm`` -> 8500-8500 nm);
    submicron values keep their printed range. One representation lets a
    diameter found in a paper be compared against every catalogue value the
    same way, whichever unit the paper wrote it in.
    """

    raw: str
    low_nm: float
    high_nm: float

    def contains(self, nm: float) -> bool:
        return self.low_nm <= nm <= self.high_nm


def parse_diameter(raw: str) -> Diameter:
    """Parse a catalogue diameter string. Raises on anything unrecognised."""
    if match := _MICRON.match(raw.strip()):
        nm = float(match.group(1)) * 1000
        return Diameter(raw, nm, nm)
    if match := _SUBMICRON.match(raw.strip()):
        return Diameter(raw, float(match.group(1)), float(match.group(2)))
    raise ValueError(f"unrecognised diameter: {raw!r}")


@dataclass(frozen=True)
class Attribute:
    """One entry under ``attributes`` in the definition file."""

    name: str
    kind: str
    column: str | None = None
    description: str = ""
    secondary: bool = False
    synonyms: dict[str, str] = field(default_factory=dict)
    strip_prefix: str | None = None
    variant_prefix: str | None = None
    pattern: str | None = None
    prefix: int = 0

    @property
    def primary(self) -> bool:
        """Asked from the model and scored: not free, not secondary."""
        return self.kind != "free" and not self.secondary


@dataclass(frozen=True)
class Product:
    id: str
    title: str
    values: dict[str, str]  # attribute name -> cell, "" where the CSV is blank


class Catalog:
    """The products, their vocabularies per attribute, and the definition."""

    def __init__(self, name: str, description: str, vendor_words: tuple[str, ...],
                 attributes: dict[str, Attribute], products: tuple[Product, ...], mention_noun: str,
                 line_words: tuple[str, ...] = ()) -> None:
        self.name, self.description, self.vendor_words = name, description, vendor_words
        self.line_words = line_words  # the line's generic nouns, lower case: beads, objektträger, platten
        self.mention_noun = mention_noun  # what the model prompt calls one mention: a bead population, a slide product
        self.attributes = attributes
        self.products = products
        self.by_id = {p.id: p for p in products}
        if not vendor_words:
            raise ValueError("vendor_words must name at least one word, the extractors look for it")
        if not products:
            raise ValueError("the catalogue CSV has no rows")
        if len(self.by_id) != len(products):
            twice = sorted(i for i, n in Counter(p.id for p in products).items() if n > 1)
            raise ValueError(f"product id(s) twice in the catalogue CSV: {twice[:5]}")
        lengths = {len(p.id) for p in products}
        if len(lengths) != 1:
            raise ValueError(f"product ids of unequal length: {sorted(lengths)}")
        self.id_length = lengths.pop()
        if sum(1 for a in attributes.values() if a.variant_prefix) > 1:
            raise ValueError("variant_prefix is supported on one attribute")  # ponytail: candidate resolution unions one attribute's variants
        self.diameters: dict[str, Diameter] = {
            raw: parse_diameter(raw)
            for a in attributes.values() if a.kind == "diameter"
            for raw in sorted(self._distinct(a.name))
        }
        for a in attributes.values():
            if a.column:
                legal = self._distinct(a.name)
                if bad := [v for v in a.synonyms.values() if v not in legal]:
                    raise ValueError(f"{a.name}: synonym value(s) not in column {a.column!r}: {bad}")

    @classmethod
    def load(cls, path: Path) -> Catalog:
        """Read the definition, then the CSV it names."""
        spec = _spec(path)
        if missing := [k for k in ("name", "catalog", "id_column", "title_column", "attributes") if k not in spec]:
            raise ValueError(f"{path.name}: missing {', '.join(missing)}")
        if not isinstance(spec["attributes"], dict) or not spec["attributes"]:
            raise ValueError(f"{path.name}: attributes must list at least one attribute")
        attributes = {name: _attribute(name, raw or {}) for name, raw in spec["attributes"].items()}
        csv_file = path.parent / str(spec["catalog"])
        if not csv_file.is_file():
            raise ValueError(f"{path.name} names {spec['catalog']}, which is not next to it")
        opts = spec.get("csv") or {}
        with csv_file.open(encoding=opts.get("encoding", "utf-8-sig"), newline="") as f:
            reader = csv.DictReader(f, delimiter=opts.get("delimiter", ";"))
            rows = list(reader)
            header = reader.fieldnames or ()
        for column in (spec["id_column"], spec["title_column"], *(a.column for a in attributes.values() if a.column)):
            if column not in header:
                raise ValueError(f"column {column!r} is not in {spec['catalog']}")

        def cell(row: dict, column: str) -> str:
            return (row.get(column) or "").strip()  # a short row yields None for its missing cells

        def value(row: dict, a: Attribute) -> str:
            if a.kind != "text" or not a.pattern:
                return cell(row, a.column)
            m = re.search(a.pattern, cell(row, a.column))  # one column, several properties: "3D-Epoxy"
            return (m.group(1) or "").strip() if m else ""

        products = tuple(
            Product(
                id="".join(cell(row, spec["id_column"]).split()),  # `006 95 251`: a paper's number is matched as digits
                title=cell(row, spec["title_column"]),
                values={a.name: value(row, a) for a in attributes.values() if a.column},
            )
            for row in rows
        )
        words = spec.get("line_words") or []
        if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
            raise ValueError(f"{path.name}: line_words must be a list of words")  # an empty word matches anywhere
        words = [w.lower() for w in words]
        if twice := sorted({w for w in words if words.count(w) > 1}):
            raise ValueError(f"{path.name}: line_words has {', '.join(twice)} twice (case does not count)")
        return cls(spec["name"], spec.get("description", ""), tuple(spec.get("vendor_words") or ()), attributes, products,
                   str(spec.get("mention_noun") or "population"), tuple(words))

    @property
    def primary(self) -> list[Attribute]:
        return [a for a in self.attributes.values() if a.primary]

    def _distinct(self, name: str) -> set[str]:
        return {p.values[name] for p in self.products} - {""}

    def values(self, name: str) -> list[str]:
        """The legal catalogue values of an attribute, sorted; ids for a product number."""
        attr = self.attributes[name]
        if attr.kind == "product_number":
            return sorted(self.by_id)
        if attr.kind == "diameter":
            return sorted(self._distinct(name), key=lambda d: self.diameters[d].low_nm)
        return sorted(self._distinct(name))

    def variants(self, name: str, value: str) -> tuple[str, ...]:
        """The plain and prefixed forms of a value that exist in the catalogue, for
        an attribute with ``variant_prefix``; ``(value,)`` otherwise."""
        prefix = self.attributes[name].variant_prefix
        if not prefix:
            return (value,)
        family = value.removeprefix(prefix)
        legal = self._distinct(name)
        return tuple(v for v in (family, prefix + family) if v in legal)

    def matching(self, **constraints: str | None) -> tuple[Product, ...]:
        """Every product satisfying the constraints given; ``None`` is unknown.

        A paper identifies a slice of the catalogue, not a SKU. One result is
        an identification, six is a product group, zero is a contradiction.
        """
        wanted = {k: v for k, v in constraints.items() if v is not None}
        return tuple(p for p in self.products if all(p.values.get(k) == v for k, v in wanted.items()))


def _spec(path: Path) -> dict:
    """The definition file as a mapping; a missing or malformed file is named."""
    if not path.is_file():
        raise ValueError(f"no catalogue definition at {path}; make check places the repository's copy")
    try:
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ValueError(f"{path.name}: not valid YAML ({e})") from None
    if not isinstance(spec, dict):
        raise ValueError(f"{path.name}: expected key: value lines, see docs/extending.md")
    return spec


def csv_path(definition: Path) -> Path | None:
    """The CSV a definition names, without loading the catalogue; None when the
    definition is missing or names no file. For make check, which reports both."""
    if not definition.is_file():
        return None
    spec = _spec(definition)
    return definition.parent / str(spec["catalog"]) if spec.get("catalog") else None


def _attribute(name: str, raw: dict) -> Attribute:
    if not _NAME.match(name):
        raise ValueError(f"attribute name {name!r} must match {_NAME.pattern}")
    kind = raw.get("kind")
    if kind not in _KINDS:
        raise ValueError(f"{name}: unknown kind {kind!r}, expected one of {_KINDS}")
    if kind in ("text", "diameter") and not raw.get("column"):
        raise ValueError(f"{name}: kind {kind!r} needs a column")
    if kind == "product_number" and not raw.get("pattern"):
        raise ValueError(f"{name}: kind 'product_number' needs a pattern")
    for wording, value in (raw.get("synonyms") or {}).items():
        if not isinstance(wording, str) or not isinstance(value, str):
            # YAML reads on, off, yes, no and numbers as booleans and numbers
            raise ValueError(f"{name}: synonym {wording!r}: {value!r} must be text; quote it")
    if raw.get("pattern"):
        try:
            compiled = re.compile(raw["pattern"])
        except re.error as e:
            raise ValueError(f"{name}: pattern does not compile ({e})") from None
        if kind == "text" and compiled.groups != 1:
            raise ValueError(f"{name}: a text pattern needs exactly one group, the value")
    return Attribute(
        name=name, kind=kind, column=raw.get("column"), description=raw.get("description", ""),
        secondary=bool(raw.get("secondary")), synonyms=dict(raw.get("synonyms") or {}),
        strip_prefix=raw.get("strip_prefix"), variant_prefix=raw.get("variant_prefix"),
        pattern=raw.get("pattern"), prefix=int(raw.get("prefix") or 0),
    )


def _summary() -> None:
    from panda_db.config import selected_lines

    for line in selected_lines():
        catalog = line.catalog
        print(f"{line.name}: {len(catalog.products)} products, {len(catalog.by_id)} distinct ids of {catalog.id_length} digits")
        for a in catalog.attributes.values():
            n = len(catalog.values(a.name)) if a.kind != "free" else "-"
            print(f"  {a.name:16} {a.kind:15} {n:>4} values{'  (secondary)' if a.secondary else ''}")


if __name__ == "__main__":
    _summary()
