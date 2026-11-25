"""The ground-truth labels as an in-memory lookup.

Hand-authored fixtures under `tests/labels`, loaded read-only. Nothing in the
pipeline writes a label -- they change only when someone re-reads a paper.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from panda_db.config import ProductLine, selected_lines


def load(path: Path) -> dict[str, dict]:
    """Every label, keyed by document stem."""
    return {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(path.glob("*.json"))
    }


def polyan_populations(labels: dict[str, dict]) -> list[tuple[str, dict]]:
    """`(document, population)` for every PolyAn population -- what gets scored."""
    return [
        (stem, population)
        for stem, label in labels.items()
        for population in label["populations"]
        if population["vendor"].lower().startswith("polyan")
    ]


def disagreements(labels: dict[str, dict]) -> dict[str, str]:
    """Documents where my reading contradicts PolyAn's annotation."""
    return {
        stem: label["curated_disagreement"]
        for stem, label in sorted(labels.items())
        if label["curated_disagreement"]
    }


def _summary(line: ProductLine) -> None:
    labels = load(line.labels_dir)
    print(f"{line.name}: {len(labels)} labelled documents\n")

    for verdict, n in Counter(l["verdict"] for l in labels.values()).most_common():
        print(f"  {n:3}  {verdict}")

    mine = polyan_populations(labels)
    others = [
        p
        for label in labels.values()
        for p in label["populations"]
        if not p["vendor"].lower().startswith("polyan")
    ]
    print(f"\n{len(mine)} PolyAn populations, {len(others)} from other or unstated vendors")

    print("\nPolyAn populations stating each attribute (resolved to a catalog value):")
    for attribute in (a.name for a in line.catalog.attributes.values() if a.kind != "free"):
        stated = [p for _, p in mine if p.get(attribute)]
        resolved = [p for p in stated if p[attribute]["catalog"] is not None]
        print(f"  {attribute:15} {len(stated):3} stated, {len(resolved):3} resolved")

    conflicts = disagreements(labels)
    print(f"\n{len(conflicts)} documents disagree with PolyAn's annotation:")
    for stem, text in conflicts.items():
        print(f"\n  {stem}\n    {text}")


if __name__ == "__main__":
    for _line in selected_lines():
        if _line.labels_dir.is_dir():
            _summary(_line)
