# Reference labels

One folder per product line, `beads/` for the beads. One JSON file per converted document (`docling/beads_literature/` in the data folder), named for its stem. They were written by a large language model (Claude Opus 5) reading the papers while the extractors were built, and checked in part by a PolyAn employee. They are not verified ground truth everywhere, they are not rebuildable from source, and they are the fixed yardstick: everything the extractor does is scored against them by `panda_db.compare`.

They are test fixtures and nothing else. The database is built from the PDFs and the catalog alone, so a new paper needs no label to enter it. A label is written when someone checks a paper by hand and wants the extractors measured against that reading.

**Never edit a label to make a test pass.** The only justification for changing one is re-reading the paper and finding the label wrong, and the reason goes in `notes`.

## What a label records

Observations, not conclusions. What the paper *says* is expensive to produce and never changes; which product that is, is cheap and gets re-derived every time the catalog or the matching improves. So a label carries the attributes a paper states and the quotes they came from — never a candidate product list, never a SKU. If the two were mixed, every improvement to matching would mean re-reading all 84 papers.

## Schema

```json
{
  "document": "Alpsoy_2023_ApplMaterInterfaces",
  "doi": "10.1021/acsami.3c12122",
  "verdict": "identified",
  "pages_read": [1, 3, 4],
  "evidence": [
    {"page": 3, "quote": "verbatim, as Docling renders it"}
  ],
  "populations": [
    {
      "evidence": [0],
      "vendor": "PolyAn",
      "product_number": {"raw": "10670009"},
      "diameter": {"raw": "9.6 μm", "catalog": null},
      "dye": {"raw": "PolyAn Pink 20", "catalog": "PolyAn Pink"},
      "surface": null,
      "format": {"raw": "microparticles", "catalog": "Microparticles"},
      "notes": "text says 'green' but names 'PolyAn Pink'"
    }
  ],
  "curated": {"Size": "Micro", "Bead-Dye": "Pink", "Bead-Surface": "---"},
  "curated_disagreement": null,
  "notes": null
}
```

### Fields

`document` — the Docling stem. Must match the filename.

`doi` — the publication's DOI, which is how a document links to its paper in the database. A supplementary-information file carries its parent publication's DOI, so the two aggregate together. `null` only if the document states no DOI anywhere.

`verdict` — one of three:

- `identified` — the paper gives at least one attribute of at least one PolyAn bead population
- `polyan_unidentifiable` — PolyAn beads were used but the paper gives nothing to identify them by. `Awan_2019` says only "Reference microbeads (PolyAn GmbH, Berlin, Germany)". This is a legitimate reportable answer, not a failure, and a blind spot reported honestly is worth more than a confident wrong link.
- `polyan_non_bead` — PolyAn products are used, but none of them is a bead, so there is no bead population to find. `Brunner_2015` studies PolyAn's `PolyAn-Green` and `PolyAn-Red` dyes in solution and calibration slides PolyAn made, with no beads anywhere; PolyAn's own annotation for it reads "Dyes only (Green, Red)". Structurally this looks like `no_polyan` — no populations — but the reason is different and reporting it as "no PolyAn" would be wrong.
- `no_polyan` — no PolyAn beads in this paper

`pages_read` — the pages I actually read. 84 documents is more text than fits in one context window, so reading is targeted: the whole Methods/Materials section, every table, and every page matching a generous keyword net. Recording the pages makes a gap visible rather than silent.

`evidence` — a document-level list of `{page, quote}`. Quotes are verbatim as Docling renders the text, including its spacing artefacts, so they can be found again mechanically. One sentence naming five bead sizes is written once here and referenced by five populations.

`populations` — one entry per distinct bead product the study used. **A population is a product, not an experimental group.** Where a paper's "five bead populations" are dye-ratio variants of one catalog product, that is one population — `Atiyas_2025` names five groups and one product number, and `Egia-Mendikute_2021` cites a product that is itself a ten-population multiplex kit. Where they are genuinely different products, they are separate entries even if the paper describes them collectively: `Choi_2019` counts five and gives no per-population attribute, so it gets five identical entries, because the count is itself an observation. `Alam_2026` listing 2.0, 3.5, 5.5, 7.0 and 8.5 µm is five populations; `Abdukhakimova_2021` with one dye and "sizes 9 and 15 µm" is two populations sharing a dye. Each population's `evidence` is a list of indices into the document-level list, which is what makes every claim traceable to a quote.

Attributes are `product_number`, `diameter`, `dye`, `surface`, `format`, each either `null` (the paper does not say) or an object with:

- `raw` — the string the paper used, verbatim
- `catalog` — the catalog value it maps to, or `null` when nothing in the catalog matches

`raw` present with `catalog: null` *is* the off-catalog signal; no extra flag is needed. `Braun_2017` reports 4.6 µm and the catalog's nearest legal value is 5 µm — the label records 4.6 and refuses to snap. Same rule as product-number digits: never correct, always flag.

The reverse case, `raw: null` with a value, exists since PolyAn reviewed the labels: they know product numbers and surfaces the papers never printed. Such a value goes in `catalog` when it is a listed product, or in `oem`, `candidate` or `oem_series` when it is not, always with a note that names the source (`PolyAn (DG)`). `raw: null` therefore means "the paper does not say it, PolyAn does", and the extractor cannot be expected to find it.

`surface` carries two extra keys, because a chemistry named in prose usually cannot be narrowed to one product. The catalog holds both a plain and a `3D-` variant of Aldehyde, Azide and Carboxy, so a paper writing "carboxylated" has genuinely not said which it used:

```json
"surface": {"raw": "carboxyl-derivatized", "catalog": null, "family": "Carboxy", "is_3d": null}
"surface": {"raw": "3D Carboxy", "catalog": "3D-Carboxy", "family": "Carboxy", "is_3d": true}
```

`family` is the catalog surface family, or `null` when the chemistry is not one at all (`PAA custom`). `is_3d` is `true`, `false`, or `null` for "the paper does not say". `catalog` may only be filled when the text actually pins a variant — the validator refuses a `catalog` value on an ambiguous family with `is_3d: null`, so a guess cannot be recorded as an observation.

`spectra` — an optional extra key on a population, `{"raw": "..."}`, holding an excitation/emission statement. Three of the first twelve documents identify their beads partly this way, and `Abdukhakimova_2021` gives "excitation 610 nm and emission 690 nm" alongside a dye name (`Red 550`) that is not in the catalog at all — so the spectra are its only resolvable dye evidence. It carries no `catalog` field on purpose: the catalog stores excitation and emission as ranges per colour channel, so resolving them is an interval overlap and therefore the extractor's job, not an observation.

`lifetime` — an optional extra key, `{"raw": "..."}`, holding a stated fluorescence lifetime. Unlike spectra this is *directly* catalog vocabulary: the catalog encodes lifetime in the dye name itself (`FLT_1.7ns` … `FLT_7.9ns`), and eleven bibliography rows are annotated `FLT`. `Kage_2018` is the case that matters — its four lifetime codes measure 1.72, 2.71, 5.54 and 7.91 ns, which pick out the four catalog `FLT_*` products exactly, while the dye names it prints ("Red5", "Pink") would map to entirely different products and its diameters mostly miss the catalog. Recorded, not resolved: the lifetime-to-dye match is the extractor's job.

`curated` — a verbatim snapshot of PolyAn's annotation columns for this publication. Their assertion, recorded as theirs. Never merged into the attributes above.

`curated_disagreement` — prose, when my reading and PolyAn's annotation actually contradict each other. Not filled in for their format merely compressing: their list is one row per publication, so a paper using six populations has them flattened into one cell, and finding five populations where they list two dyes is compression, not conflict. Reserved for a real contradiction — a surface they name that the paper contradicts, a dye that is not there.

`notes` — anything a reviewer needs: an internal contradiction in the paper, an ambiguity I could not resolve, why a judgement went the way it did.

## Conventions

When the labels were written, the document stems carried filename annotations (`_Red4 Multiplex SAV`, `_kein PolyAn`, `_3D-ALD-Beads`); some `notes` still refer to them. They were treated as somebody's prior annotation, not evidence: verified against the text like anything else, and disagreement is recorded.

A paper naming a second vendor's beads in the same paragraph gets those recorded as populations with `vendor` set to that vendor, so the extractor can be scored on not confusing them.

Where a paper contradicts itself — the `Anyanwu` supplement says "Nanobeads" and "Size, 5 µm", which the format vocabulary says cannot both be true — both go in and the conflict goes in `notes`. Contradictions are data.
