"""Structural validation of the hand-authored ground-truth labels.

Nothing here scores anything -- there is no extractor yet. These tests only
guarantee a label file means what `labels/README.md` says it means, so a slip
in 84 hand-written files fails loudly now instead of quietly corrupting the
measurement later.

The one thing they deliberately do not check is whether a reading is *correct*.
That is what reviewing a batch against its quotes is for.
"""

import json

import pytest

from panda_db import labels as labels_module
from panda_db.catalog import Catalog
from panda_db.config import LABELS_ROOT, ProductLine
from tests.conftest import needs_docling

VERDICTS = {"identified", "polyan_unidentifiable", "polyan_non_bead", "no_polyan"}
ATTRIBUTES = ("product_number", "diameter", "dye", "surface", "format")

# `format` is excluded: micron vs submicron is the least discriminating thing a
# paper can say, it halves the catalog and pins nothing, and PolyAn's curated
# list already supplies it for every publication. So "microbeads (PolyAn GmbH)"
# and nothing else is still unidentifiable.
IDENTIFYING = ("product_number", "diameter", "dye", "surface")


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return ProductLine("beads").catalog


@pytest.fixture(scope="module")
def labels() -> dict[str, dict]:
    return {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((LABELS_ROOT / "beads").glob("*.json"))
    }


@pytest.fixture(scope="module")
def documents() -> set[str]:
    return {path.stem for path in ProductLine("beads").docling_dir.glob("*.json")}


def _vocabulary(catalog: Catalog, attribute: str) -> set[str]:
    return set(catalog.values(attribute))


@needs_docling
def test_every_label_names_a_real_document(labels, documents):
    """Also catches a mistyped filename, which would otherwise look like a
    labelled document that silently never gets scored."""
    for stem, label in labels.items():
        assert label["document"] == stem, f"{stem}: document field disagrees with filename"
        assert stem in documents, f"{stem}: no such converted paper in docling/"


@needs_docling
def test_every_document_is_labelled(labels, documents):
    """Step 3 is complete, so this is equality: no document unlabelled, no label
    without a document. It is what stops a later batch of extraction work from
    quietly scoring against a partial ground truth."""
    assert set(labels) == documents


def test_verdict_is_one_of_three(labels):
    for stem, label in labels.items():
        assert label["verdict"] in VERDICTS, f"{stem}: {label['verdict']!r}"


def test_pages_read_is_recorded_and_covers_every_quote(labels):
    """A quote from a page I did not record reading means the record is wrong,
    and the record is the only thing making a reading gap visible."""
    for stem, label in labels.items():
        pages_read = set(label["pages_read"])
        assert pages_read, f"{stem}: no pages recorded as read"
        for item in label["evidence"]:
            assert item["page"] in pages_read, f"{stem}: quote from unread page {item['page']}"


@needs_docling
def test_every_quote_appears_verbatim_on_the_page_it_cites(labels):
    """The check that makes 'traceable to a quote' mean something.

    Quotes are copied by hand, so this is where a transcription slip surfaces.
    Whitespace is normalised on both sides -- Docling's spacing is preserved in
    the quote but line breaks move around -- and nothing else is. A quote may
    run over a page break; the cited page is the one it starts on, so the text
    of the following page is allowed to complete it.
    """
    from panda_db import docling_io

    def flat(text: str) -> str:
        return " ".join(text.split())

    for stem, label in labels.items():
        if not label["evidence"]:
            continue
        pages = docling_io.pages(docling_io.load(stem, ProductLine("beads")))
        for item in label["evidence"]:
            page = pages.get(item["page"], "")
            with_next = page + " " + pages.get(item["page"] + 1, "")
            assert flat(item["quote"]) in flat(with_next), (
                f"{stem} p{item['page']}: quote not found on that page -- "
                f"{item['quote'][:80]!r}"
            )


def test_every_quote_is_non_empty_and_every_population_cites_one(labels):
    for stem, label in labels.items():
        evidence = label["evidence"]
        assert all(e["quote"].strip() for e in evidence), f"{stem}: empty quote"
        for i, population in enumerate(label["populations"]):
            refs = population["evidence"]
            assert refs, f"{stem}: population {i} cites no evidence"
            assert all(
                0 <= r < len(evidence) for r in refs
            ), f"{stem}: population {i} cites evidence index out of range"


def test_every_population_states_a_vendor(labels):
    """Beads from another supplier are labelled too, so the extractor can be
    scored on not mistaking them for PolyAn's."""
    for stem, label in labels.items():
        for i, population in enumerate(label["populations"]):
            assert population["vendor"], f"{stem}: population {i} has no vendor"


# Keys under which the PolyAn review supplied a value the paper never wrote.
POLYAN_SOURCED = ("catalog", "oem", "candidate", "oem_series")


def test_attributes_are_null_or_carry_a_raw_string(labels):
    """`raw` is what the paper wrote. It may be null only when PolyAn supplied
    the value during review, in which case one of POLYAN_SOURCED carries it."""
    for stem, label in labels.items():
        for i, population in enumerate(label["populations"]):
            for attribute in ATTRIBUTES:
                value = population.get(attribute)
                if value is None:
                    continue
                assert "catalog" in value, f"{stem}: population {i} {attribute} has no catalog key"
                has_raw = bool((value.get("raw") or "").strip())
                from_polyan = any(value.get(k) for k in POLYAN_SOURCED)
                assert has_raw or from_polyan, f"{stem}: population {i} {attribute} has no raw"


def test_catalog_values_come_from_the_catalog(catalog, labels):
    """`raw` present with `catalog: null` is the off-catalog signal -- a paper
    reporting 4.6 µm when no such product exists. A `catalog` value that is not
    in the catalog is just a typo, and would silently score as a miss."""
    for stem, label in labels.items():
        for i, population in enumerate(label["populations"]):
            for attribute in ATTRIBUTES:
                value = population.get(attribute)
                if value is None or value["catalog"] is None:
                    continue
                assert (
                    value["catalog"] in _vocabulary(catalog, attribute)
                ), f"{stem}: population {i} {attribute} = {value['catalog']!r} is not catalog vocabulary"


def test_spectra_record_the_statement_and_resolve_nothing(labels):
    """Excitation and emission are stored in the catalog as ranges per colour
    channel, so resolving a stated wavelength is an interval overlap. That is
    the extractor's job; the label only records what the paper said."""
    for stem, label in labels.items():
        for i, population in enumerate(label["populations"]):
            for key in ("spectra", "lifetime"):
                value = population.get(key)
                if value is None:
                    continue
                assert value.get("raw", "").strip(), f"{stem}: population {i} {key} has no raw"
                assert "catalog" not in value, f"{stem}: population {i} {key} resolves a value"


def test_surface_records_a_family_and_only_pins_a_variant_when_the_text_does(
    catalog, labels
):
    """A paper writing 'carboxylated' has not said whether it used Carboxy or
    3D-Carboxy. Refusing a `catalog` value on an ambiguous family with `is_3d`
    unknown is what stops a guess being recorded as an observation."""
    for stem, label in labels.items():
        for i, population in enumerate(label["populations"]):
            surface = population.get("surface")
            if surface is None:
                continue
            where = f"{stem}: population {i} surface"
            assert "family" in surface and "is_3d" in surface, f"{where} missing family/is_3d"
            assert surface["is_3d"] in (True, False, None), f"{where} is_3d is not tri-state"

            family_name = surface["family"]
            if family_name is None:
                assert surface["catalog"] is None, f"{where} has no family but names a product"
                continue
            variants = catalog.variants("surface", family_name)
            assert variants, f"{where} family {family_name!r} is not in the catalog"

            if surface["catalog"] is None:
                continue
            assert surface["is_3d"] is not None, f"{where} pins a variant without saying which"
            expected = f"3D-{family_name}" if surface["is_3d"] else family_name
            assert surface["catalog"] == expected, f"{where} disagrees with its family and is_3d"


def test_verdict_agrees_with_the_populations_recorded(labels):
    for stem, label in labels.items():
        polyan = [
            p
            for p in label["populations"]
            if p["vendor"].lower().startswith("polyan")
        ]
        identifying = [p for p in polyan if any(p.get(a) for a in IDENTIFYING)]
        verdict = label["verdict"]
        if verdict in ("no_polyan", "polyan_non_bead"):
            assert not polyan, f"{stem}: verdict {verdict} but PolyAn populations recorded"
        elif verdict == "polyan_unidentifiable":
            # No requirement that a PolyAn population exist. Hennig_2015 uses
            # PolyAn beads -- two PolyAn staff are co-authors and PolyAn lists
            # the paper in their own bibliography with a surface -- but the text
            # never names a supplier, so nothing in it can be attributed. The
            # verdict is a judgement about the publication; populations are
            # observations about the text, and the notes must say when they
            # diverge.
            assert not identifying, f"{stem}: population carries attributes, so it is identified"
        else:
            assert identifying, f"{stem}: verdict identified but nothing identifies a product"


def test_a_disagreement_is_stated_in_words_when_present(labels):
    for stem, label in labels.items():
        disagreement = label["curated_disagreement"]
        assert disagreement is None or disagreement.strip(), f"{stem}: empty disagreement"


def test_the_beads_labels_live_in_their_line_folder():
    assert ProductLine("beads").labels_dir == LABELS_ROOT / "beads"
    assert len(labels_module.load(ProductLine("beads").labels_dir)) == 84
