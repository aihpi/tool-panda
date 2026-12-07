# Reviewing a paper

The extractors read every paper twice, once with rules and once with a language model, and write what they find into `product_literature/<line>/build/`. A review checks that reading against the paper and records the correct one in `product_literature/<line>/human_extracted/<stem>.json`. Once that file is marked reviewed, it is the only reading of the paper the database uses, and the chat marks its results as `source = human`.

Paths are relative to the data folder `PANDA_DATA`. The stem is the PDF's filename without `.pdf`. Commands run in `tool-panda/` after the one-time setup in the [README](../README.md#adding-a-paper); on Windows without `make`, the equivalent `uv run --env-file .env python -m panda_db.review_app` and `... panda_db.review` commands are listed there.

## Steps

1. `make review-app` starts the review app on this machine (`http://127.0.0.1:8765/`; another port: `uv run --env-file .env python -m panda_db.review_app --port <port>`) and opens the browser. Ctrl-C in the terminal stops it.
2. The first screen lists the papers that still need a look, most urgent first (see [Backlog](#backlog)). Click one.
3. The PDF opens at the cited page; on the right, one card per product the extractors found (for beads: per bead population). Check each card against the paper, correct values, delete wrong populations, add missing ones (see [The app](#the-app)).
4. Type your initials in the header and click "Save as reviewed". The paper leaves the list. "Save draft" keeps unfinished work without marking the paper reviewed.
5. `make update`, when done for the day. The database now takes the reviewed papers' mentions from their files instead of the model's output.

A reviewed paper can be reopened from the "Reviewed" list at the bottom of the backlog and saved again, as a draft or as reviewed. "Tutorial" in the app's header repeats these steps.

## The app

- **Product line tabs**: one tab per product line in the header (Beads, Plates, Slides), each with its own backlog; the paper view shows the line as a badge. The app remembers the last line.
- **First screen**: the backlog of the chosen line, grouped as `make review` prints it, with a line under each heading saying what the group means and what to do. Every paper is a link. Below, a collapsed list of the reviewed papers.
- **Second screen, one paper**: the PDF on the left, opened at the page of the first population, with the page's text as Docling read it underneath. The quotes of the populations on that page are highlighted in it; "show page" on a card jumps the PDF there and scrolls to its quote. The grey bar between the columns can be dragged; the browser remembers the split. On the right the paper's notes and one card per population: page, quote, vendor, the line's attributes from its definition as "as written in the paper" plus a catalog value (beads: product number, diameter, dye, surface, format; slides: product number, surface, dimensionality, substrate, format; plates: product number, surface, dimensionality, substrate, wells, well format, color), attributes without catalog values such as spectra and lifetime as one field, notes, and Delete. "Add population" (slides and plates: "Add product") appends an empty card at the page currently shown; copy the sentence from the page text into its Quote.
- **Diameter** (beads): typed as a number, an optional second number for a range, and a unit (nm, µm, mm); the app composes the text, so no special character has to be typed. A value from a draft that does not fit that shape stays an editable text field.
- **Catalog values**: a dropdown of the catalog's values plus two entries: **auto**, the loader fills it in from the raw value, and **none in catalog**, the paper's value matches nothing (a 4.6 µm bead, for example). A product number's catalog value is typed with autocompletion over the catalog ids. Fields the form does not show, such as `family` and `is_3d`, are kept as they are in the file.
- **Saving**: nothing is written until "Save draft" or "Save as reviewed". "Save as reviewed" needs the initials and returns to the backlog. A refused save shows the reason in the header and keeps every edit on the page. A quote that is not found on its page is saved anyway and reported as a warning, with the card marked; the page then stays open so the quote can be fixed. Leaving the page with unsaved edits asks for confirmation.
- **No PolyAn product of this line**: delete every card, write why in the paper's notes, save as reviewed. That is a valid result and takes the paper off the list.
- Opening a paper that has no file yet writes the draft first, from the model's reading (the rules' if the model found nothing, an empty list if neither did).

## Without the app

If the app does not start or a file needs a repair the app refuses, the same review is done in a text editor. The file format is in [Editing the file](#editing-the-file).

1. `make review` prints the backlog in the terminal.
2. `make review STEM="<stem>"` writes `product_literature/<line>/human_extracted/<stem>.json` as a draft; the line is found by the stem. Always quote the stem, many contain spaces. An existing file is never overwritten; delete it first for a fresh draft, or edit it in place.
3. Edit the file: delete, correct and add populations until the list says what the paper says.
4. Write initials into `reviewed_by`. Without it the file is a draft and changes nothing.
5. `make update`. A file that cannot be read is reported with the reason and the paper keeps the machine reading until it is fixed.

## Backlog

The app's first screen and `make review` group the papers. A paper appears in one group, the first that applies:

| Group | Meaning | What to do |
|---|---|---|
| human file without a converted paper of that name | The filename in `human_extracted/` matches no paper with metadata in `build/metadata/`: a misspelled name, a paper whose metadata step failed, or a removed paper | Rename the file to the exact stem, fix the metadata step, or move the file of a removed paper out of the folder |
| human file broken | Not valid JSON, or a value the loader rejects; the reason is printed | Fix the file at the named position |
| nothing found by either extractor | Almost certainly a miss: papers are added because they use PolyAn products of their line | Read the paper, write the populations by hand, or record that there are none |
| rule found something, model nothing | One extractor may be wrong | Read the paper |
| draft not finished (reviewed_by empty) | A file exists but `reviewed_by` is empty | Finish it |
| not reviewed, model reading in use | The ordinary backlog | Review when time allows |

`make update` and `make check` print the same groups with counts, and name the papers of the first four.

## Editing the file

What the app saves, and what is edited by hand without it. A draft as the app or `make review STEM=` writes it:

```json
{
  "document": "Example_2024_Journal",
  "reviewed_by": null,
  "notes": null,
  "populations": [
    {
      "page": 3,
      "quote": "Carboxylated PMMA microparticles (12 µm; PolyAn GmbH, Berlin, Germany) were coupled to the antibody.",
      "vendor": "PolyAn",
      "product_number": null,
      "diameter": {"raw": "12 µm", "catalog": "12 µm"},
      "dye": null,
      "surface": {"raw": "Carboxylated", "catalog": null, "family": "Carboxy", "is_3d": null},
      "notes": null
    }
  ]
}
```

The same file after a review. The paper's methods section names the product number and the dye on page 4, and the surface turns out to be the 3D variant:

```json
{
  "document": "Example_2024_Journal",
  "reviewed_by": "AB",
  "notes": null,
  "populations": [
    {
      "page": 3,
      "quote": "Carboxylated PMMA microparticles (12 µm; PolyAn GmbH, Berlin, Germany) were coupled to the antibody.",
      "vendor": "PolyAn",
      "product_number": {"raw": "10542012", "catalog": "10542012"},
      "diameter": {"raw": "12 µm", "catalog": "12 µm"},
      "dye": {"raw": "PolyAn Red", "catalog": "PolyAn Red"},
      "surface": {"raw": "Carboxylated", "catalog": "3D-Carboxy"},
      "notes": "Product number and dye from Table 1 on page 4; 3D-Carboxy according to the number."
    }
  ]
}
```

What an edit looks like:

| Finding | Edit |
|---|---|
| A population is wrong (not PolyAn, not a bead, an affiliation) | Delete the entry from the list |
| A value is wrong | Change `raw` to what the paper says, or `catalog` to the catalog value, or both |
| Two entries describe one product | Keep one, merge the values, note it |
| A population is missing | Add an entry with `page` and the `quote` from the paper; every other field may be `null` |
| The paper uses PolyAn beads but says nothing that identifies them | Keep the quote that names PolyAn, leave all attributes `null`, say so in `notes` |
| The paper uses no PolyAn beads at all | Empty list `"populations": []`, the reason in the file's `notes` |
| Something to remember about a population | Its `notes`, stored with the mention in the database |

`page` must be a whole number and `quote` a non-empty string copied from the paper. Fields the extractors compute (`candidate_products`, `candidate_count`, `source`) do not belong in the file and are ignored if present.

## Attribute fields

Each attribute of the line's definition, for beads `product_number`, `diameter`, `dye` and `surface`, is either `null` (the paper does not state it) or an object with two fields:

- `raw`: the paper's wording. `"12 µm"`, `"streptavidin-coated"`, `"Red4"`, `"105-42-012"`. A diameter's unit is spelled `µm` or `nm` even where the converted text shows `µ m`; the quote stays verbatim.
- `catalog`: the value in PolyAn's catalog, spelled exactly as in the line's CSV, for beads `product_literature/beads/PolyAn_Katalog_Bead-Produkte.csv`; a product number may be pasted with spaces (`105 42 012`), the check keeps the digits. `"12 µm"`, `"Streptavidin"`, `"PolyAn Red4"`, `"10542012"`.

Three ways to fill them:

| Written | Effect |
|---|---|
| `{"raw": "6.5 µm"}` | `catalog` is filled in automatically, the same way as for the model's output |
| `{"raw": "6.5 µm", "catalog": "6.5 µm"}` | Kept as written |
| `{"raw": "4.6 µm", "catalog": null}` | Kept: the paper's value matches no catalog size, and that is the record |

A `catalog` value that is not in the catalog makes the file broken, with the value named, so a typo cannot slip through. Candidate products are computed from the catalog values: a product number pins one product, otherwise every product matching the given surface, size and dye is a candidate.

### Surface

Three surface chemistries exist twice in the catalog, plain and 3D: `Carboxy` and `3D-Carboxy`, `Aldehyde` and `3D-Aldehyde`, `Azide` and `3D-Azide`. A paper writing "carboxylated" has named the chemistry but not the variant. `surface` therefore has two extra fields:

- `family`: the chemistry, `"Carboxy"`, regardless of variant.
- `is_3d`: `true`, `false`, or `null` when the paper does not say.

| Paper says | `catalog` | `family` | `is_3d` | Candidates |
|---|---|---|---|---|
| "streptavidin-coated" | `"Streptavidin"` | `"Streptavidin"` | `false` | Streptavidin products |
| "carboxylated" | `null` | `"Carboxy"` | `null` | Carboxy and 3D-Carboxy products |
| "3D-Carboxy beads" | `"3D-Carboxy"` | `"Carboxy"` | `true` | 3D-Carboxy products |

When `catalog` has a value, `family` and `is_3d` follow from it and need not be written; a value left over from the draft is overwritten. They matter only with `catalog: null`, where they widen the candidate search to both variants.

### Other fields

`format` is a catalogue attribute like the four above: `{"raw": "microparticles"}` gets its catalogue value filled in, `Microparticles` or `Submicron particles`; it is not used to identify products. `spectra` (an excitation and emission statement) and `lifetime` (a fluorescence lifetime) may be added as `{"raw": "..."}` or as a plain string. They are stored with the mention and not matched.

## The first 84 drafts

`human_extracted/` was seeded once from the labels in `tool-panda/tests/labels/beads/`, written by a large language model (Claude Opus 5) while HPI built the extractors and checked in part by a PolyAn employee. Every one of the 84 papers has a draft with `reviewed_by` empty. Each draft's file `notes` starts with the label's verdict:

| Verdict | Meaning |
|---|---|
| `identified` | At least one PolyAn bead population with at least one attribute |
| `polyan_unidentifiable` | PolyAn beads are used but the paper gives nothing to identify them |
| `polyan_non_bead` | PolyAn products are used, none of them beads |
| `no_polyan` | No PolyAn beads in this paper |

Confirming a draft means checking its quotes against the paper and filling in `reviewed_by`. Values the paper never printed but PolyAn knows (`raw: null` with a `catalog` value) are legitimate and come from PolyAn's own annotations. Until a draft is confirmed, the database uses the model's reading of that paper.

## Common mistakes

The first five can only happen when editing the file by hand; the app composes the file and checks values before saving.

| Symptom | Cause | Fix |
|---|---|---|
| Paper stays on the backlog, database still says `source = model` | Saved as draft, or `reviewed_by` empty in the file | "Save as reviewed" in the app, or fill in `reviewed_by`; then `make update` |
| `not valid JSON (Expecting ',' delimiter: line 12 ...)` | A missing comma, quote or bracket | Fix the line named; an editor with JSON syntax checking shows it |
| `diameter catalog value '6,5 µm' is not in the catalog` | Spelling differs from the catalog | Copy the value from the catalog CSV; `6.5 µm` with a dot and the µ sign |
| `surface catalog value 'carboxy' is not in the catalog` | Lowercase | `Carboxy` |
| `population 2 needs an integer 'page' and a non-empty 'quote'` (slides and plates: `product 2 ...`) | `"page": "3"` in quotes, or a quote left empty | Page as a number, quote copied from the paper |
| `human file without a converted paper of that name` | Filename typed by hand | Open the paper in the app or use `make review STEM=`, both name the file; or copy the stem exactly |
| A population was deleted but still shows in the chat | `make update` not run, or the chat asked before it finished | Run `make update`, ask again |
| The app refuses to open a paper and names the file | Its file fails the check, for example after a hand edit | Fix the file in a text editor as the message says, reload |

## After the review

- The chat tool reports `source = human` for the paper and the tool description tells the model that this means confirmed by PolyAn.
- The file is the record. The database is rebuilt from the files on every `make update` and can be deleted at any time without losing a review. `build/` stays: it holds manual metadata fixes, and the model readings in it cost one model call per paper to rebuild.
- The machine readings in `build/extracted/` and `build/llm_extracted/` stay as they are, for the scorecard in `tests/extraction_comparison.md`.
