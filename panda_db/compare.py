"""Deterministic comparison of rule and LLM extraction pipelines against ground truth.

Reads:
  tests/labels/*.json  -- ground-truth labels
  build/extracted/*.json         -- rule pipeline output
  build/llm_extracted/*.json     -- LLM pipeline output

Usage:
    uv run python -m panda_db.compare
"""

import json
from pathlib import Path

from panda_db import review
from panda_db.config import ProductLine, selected_lines

_FP_VERDICTS = {"no_polyan", "polyan_non_bead"}


def _load_dir(source_dir: Path) -> dict[str, list[dict]]:
    """stem -> list of extracted populations; empty list if file missing."""
    out: dict[str, list[dict]] = {}
    if source_dir.exists():
        for f in source_dir.glob("*.json"):
            out[f.stem] = json.loads(f.read_text(encoding="utf-8"))["populations"]
    return out


def _model_readings(line: ProductLine) -> dict[str, list[dict]]:
    """The model's readings translated with the current definition, as the database loads them."""
    return {stem: review.translated(pops, line) for stem, pops in _load_dir(line.llm_extracted_dir).items()}


def _catalog_val(pop: dict, attr: str) -> str | None:
    field = pop.get(attr)
    if not field:
        return None
    return field.get("catalog")


def _is_clean_id(s: str | None, length: int) -> bool:
    return bool(s) and len(s) == length and s.isdigit()


def compare(line: ProductLine) -> None:
    catalog = line.catalog
    # The attributes the extractors identify a product by; the product number is scored on its own below.
    scored = [a.name for a in catalog.primary if a.kind in ("text", "diameter")]
    labels: dict[str, dict] = {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(line.labels_dir.glob("*.json"))
    }
    rule = _load_dir(line.extracted_dir)
    model = _model_readings(line)

    all_stems = sorted(labels)

    # Papers with populations (detection denominator)
    with_pops = [s for s in all_stems if labels[s].get("populations")]
    # Papers where pipeline output would be a false positive
    fp_eligible = [s for s in all_stems if labels[s].get("verdict") in _FP_VERDICTS]

    # ── SECTION 1: Detection ─────────────────────────────────────────────────
    print("=" * 60)
    print("DETECTION  (paper-level)")
    print("=" * 60)
    print(f"Papers with labeled populations : {len(with_pops)} of {len(all_stems)}")
    print()

    for name, pops_by_stem in (("rule", rule), ("model", model)):
        detects = [s for s in with_pops if pops_by_stem.get(s)]
        misses = [s for s in with_pops if not pops_by_stem.get(s)]
        fps = [s for s in fp_eligible if pops_by_stem.get(s)]
        recall = len(detects) / len(with_pops) if with_pops else 0
        print(
            f"{name:8}  detected {len(detects):2}/{len(with_pops)}  "
            f"({recall:.0%} recall)  |  {len(fps)} false positive(s)"
        )

    print()
    for name, pops_by_stem in (("rule", rule), ("model", model)):
        misses = [s for s in with_pops if not pops_by_stem.get(s)]
        n_pops = {s: len(labels[s]["populations"]) for s in misses}
        print(f"{name} misses ({len(misses)}):")
        for s in misses:
            print(f"  {s}  [{n_pops[s]} labeled pop(s)]")
        fps = [s for s in fp_eligible if pops_by_stem.get(s)]
        if fps:
            print(f"{name} false positives ({len(fps)}):")
            for s in fps:
                print(f"  {s}  (verdict={labels[s]['verdict']})")
        print()

    # ── SECTION 2: Attribute recall ──────────────────────────────────────────
    print("=" * 60)
    print("ATTRIBUTE RECALL  (paper-level)")
    print("=" * 60)
    print(
        "For each labeled population with a non-null catalog value for an\n"
        "attribute: does any extracted population in that paper share it?\n"
    )
    print(f"{'Attribute':12} {'Labeled':>7}  {'Rule hits':>9} {'Rule%':>6}  {'Model hits':>10} {'Model%':>6}")
    print("-" * 60)

    for attr in scored:
        pairs = [
            (s, _catalog_val(pop, attr))
            for s in all_stems
            for pop in labels[s].get("populations", [])
            if _catalog_val(pop, attr) is not None
        ]
        rule_hits = sum(
            1 for s, v in pairs
            if any(_catalog_val(p, attr) == v for p in rule.get(s, []))
        )
        model_hits = sum(
            1 for s, v in pairs
            if any(_catalog_val(p, attr) == v for p in model.get(s, []))
        )
        n = len(pairs)
        r_pct = rule_hits / n if n else 0
        m_pct = model_hits / n if n else 0
        print(
            f"{attr:12} {n:>7}  {rule_hits:>9} {r_pct:>6.0%}  {model_hits:>10} {m_pct:>6.0%}"
        )

    print()

    # ── SECTION 3: Product ID recall ─────────────────────────────────────────
    print("=" * 60)
    print("PRODUCT ID RECALL")
    print("=" * 60)

    pid_pairs: list[tuple[str, str]] = []
    excluded = []
    for s in all_stems:
        for pop in labels[s].get("populations", []):
            pn = pop.get("product_number") or {}
            cat = pn.get("catalog")
            if cat:
                if _is_clean_id(cat, catalog.id_length):
                    pid_pairs.append((s, cat))
                else:
                    excluded.append((s, cat))

    print(
        f"Labeled populations with clean 8-digit catalog ID: {len(pid_pairs)}"
    )
    if excluded:
        print(f"Excluded (non-matchable catalog values): {len(excluded)}")
        for s, cat in excluded:
            print(f"  {s}: {cat!r}")
    print()

    rule_cands = {
        s: {pid for p in pops for pid in p.get("candidate_products", [])}
        for s, pops in rule.items()
    }
    model_cands = {
        s: {pid for p in pops for pid in p.get("candidate_products", [])}
        for s, pops in model.items()
    }

    rule_misses_pid: list[tuple[str, str]] = []
    model_misses_pid: list[tuple[str, str]] = []
    rule_hits = model_hits = combined_hits = 0
    for s, pid in pid_pairs:
        rh = pid in rule_cands.get(s, set())
        mh = pid in model_cands.get(s, set())
        if rh:
            rule_hits += 1
        else:
            rule_misses_pid.append((s, pid))
        if mh:
            model_hits += 1
        else:
            model_misses_pid.append((s, pid))
        if rh or mh:
            combined_hits += 1

    n = len(pid_pairs)
    print(f"{'Source':10} {'Hits':>5} {'Total':>6} {'Recall':>7}")
    print("-" * 30)
    for name, hits in (("rule", rule_hits), ("model", model_hits), ("combined", combined_hits)):
        print(f"{name:10} {hits:>5} {n:>6} {hits/n:>7.0%}")

    print()
    for name, misses in (("Rule", rule_misses_pid), ("Model", model_misses_pid)):
        if misses:
            print(f"{name} misses ({len(misses)}):")
            for s, pid in misses:
                print(f"  {s}: {pid}")
            print()


if __name__ == "__main__":
    for _line in selected_lines():
        if _line.labels_dir.is_dir():
            print(f"# {_line.name}\n")
            compare(_line)
