# Extraction

How a paper becomes a list of product mentions: what the pipeline needs from the catalogue, how the definition file is written from it, and by which rules the two extractors read a paper. Paths are relative to the data folder `PANDA_DATA`; commands run in `tool-panda/`.

## What extraction produces

For every converted paper, one JSON file per extractor: `build/extracted/<stem>.json` from the rules, `build/llm_extracted/<stem>.json` from the model. Both have the same shape: a list of populations, one per bead product the paper used. Each population carries the page and the verbatim sentence it was found in, and each attribute twice: as the paper wrote it (`raw`) and as the catalogue spells it (`catalog`). From the catalogue values the pipeline computes the candidate products, the catalogue rows that fit everything the paper said.

```json
{
  "page": 2,
  "quote": "Protein A/G coated PolyAn beads (8.8 µm, Red) were used as calibrators.",
  "vendor": "PolyAn",
  "product_number": null,
  "diameter": {"raw": "8.8 µm", "catalog": "9 µm"},
  "dye": {"raw": "Red", "catalog": "PolyAn Red"},
  "surface": {"raw": "Protein A/G coated", "catalog": "Protein A/G", "family": "Protein A/G", "is_3d": false},
  "candidate_products": ["10544009"],
  "candidate_count": 1,
  "source": "model"
}
```

A product number pins one product. Without one, every product matching the given surface, diameter and dye is a candidate: one candidate is an identification, six is a product group, zero means the attributes contradict each other and the population needs a look. A population whose attributes are all `null` names the vendor and nothing else; all products remain candidates.

## The catalogue CSV

The pipeline reads the product catalogue as a CSV file and needs three things from it:

| Needed | In the beads catalogue |
|---|---|
| An id column, one value per product, all of the same length | `ID`, 8 digits |
| A title column | `Title` |
| One column per attribute, with a small closed set of values | `Surface modification` (15 values), `Mean diameter` (25), `Dye / Color` (16), `Format` (2) |

Every other column is ignored. The values in the attribute columns are the vocabulary: the only catalogue values an extractor can assign, and the dropdown entries in the review app. The pipeline has no list of its own. When PolyAn adds a product with a new dye to the CSV, the next run already knows that dye: it appears in the model's instruction, the rule extractor searches for it, and the review app offers it. Nobody has to edit the program. A blank cell is allowed and means the product has no value for that attribute; the multiplex kits, for example, have a blank surface cell because they have no surface modification.

## From the CSV to the definition file

`product_literature/<line>/catalogue.yaml` tells the pipeline which CSV to read and which columns are attributes, one file per product line. The files are versioned as `catalogues/beads.yaml`, `slides.yaml` and `plates.yaml` in the repository; `make check` copies them into the data folder when they are missing, and a line counts once its CSV is next to its definition. Writing one for another catalogue is five decisions.

1. **Name the files and the vendor.** `name` and `description` are used in the instruction to the model. `vendor_words` are the words that mark a mention of the vendor in a paper; the rule extractor looks only at text near them. `catalog`, `id_column` and `title_column` name the CSV and its two fixed columns; spaces in an id (`006 95 251`) are dropped, because a paper's number is matched as digits. `mention_noun` is the instruction's word for one mention, default `population` (the usual term for a bead type); slides and plates use `product`, because in papers about cells "population" reads as a cell population.

   ```yaml
   name: beads
   description: PolyAn makes fluorescent PMMA microspheres used in flow cytometry, microscopy and related assays.
   vendor_words: [PolyAn]
   catalog: PolyAn_Katalog_Bead-Produkte.csv
   id_column: ID
   title_column: Title
   ```

2. **Decide the attributes and their kind.** One entry per attribute, in the order they should appear in outputs and prompts. The kind says how paper wording is matched to catalogue values:

   | Kind | Matching | Beads example |
   |---|---|---|
   | `text` | Whole words, case-insensitive: the catalogue's own spelling and the synonyms listed for a value, longer wordings first | `dye`, `surface`, `format` |
   | `diameter` | A size: µm values and nm ranges in the text are compared with the column's values by nanometres, ±1 µm for micron sizes, inside the range for nanometre ranges | `diameter` |
   | `product_number` | A pattern in the text; the digits of a match form the id, and the match counts when its first `prefix` digits open a catalogue id | `product_number` |
   | `free` | Raw value only, no catalogue value, never matched | `spectra`, `lifetime` |

   A product number's `prefix` must be long enough that numbers in reference lists do not count: slide ids start with `000`, which DOI and ORCID numbers also do (`10.1097/00002030-...`), so slides use `prefix: 6`; beads and plates use 3.

3. **Name the column and describe the field.** `column` is the CSV column with the values. `description` is one line for the model, saying what to write and giving an example; it becomes the field's explanation in the answer form.

   ```yaml
   diameter:
     kind: diameter
     column: Mean diameter
     description: "Diameter as written, with the unit as 'µm' or 'nm', e.g. '6.5 µm'"
   ```

   When one column holds two properties, a `pattern` with one group cuts each out of the cell. The slide and plate CSVs write `3D-Epoxy`; the definitions split it, so the chat can filter by surface and by 2D/3D separately and a paper that writes only "epoxy" matches both:

   ```yaml
   surface:
     kind: text
     column: Surface modification
     pattern: '^(?:[23]D-)?(.+)$'      # 3D-Epoxy -> Epoxy
   dimensionality:
     kind: text
     column: Surface modification
     pattern: '^([23]D)-'              # 3D-Epoxy -> 3D; a cell without the prefix has no value
   ```

   The same key keeps a value out of the search: slides use `pattern: '^(?!Buffer$)(.+)$'` on the substrate, because "buffer" stands next to the vendor in almost every methods section.

4. **Write down how papers say it.** Every text value is recognised by the catalogue's own spelling, so a value that papers write as the catalogue does needs nothing. Papers often say it differently: `synonyms` maps such wording to a column value, `carboxylated` to `Carboxy`, `SAV` to `Streptavidin`. Spellings and synonyms form one list and longer wordings are tried first, so `3D-Aldehyde` wins over `aldehyde`. A wording counts when no letter or digit stands directly before or after it and no decimal point before it, so `NHS (hydrophilic)` is found and `0.96` is no 96-well plate. Take synonyms from the wording next to the vendor in the papers, and only wordings that name the product: a bare `amine` would also match "amine-modified oligonucleotides" printed next to an epoxy slide, so the slides definition lists `2d-amine` and `3d-amine` instead. German wordings follow the same rule and are listed only when they name a value: `Deckgläser` and `Deckgläschen` for `Coverslip`, `Glas` for `Glass`, `Epoxid`, `Aldehyd` and `Azid` for the surfaces, `dreidimensional` and `zweidimensional` with their endings (`-e`, `-en`) for `3D` and `2D`, `Flachboden` and `U-Boden` for the well bottoms; there is no `amin` for the reason above. The catalogue's own spelling always counts, so `Amino`, `Thiol`, `3D` or `96` can still be read from unrelated words ("amino-modified DNA", "3D cell culture", "96 °C"); the rules cannot exclude a spelling yet. The model reads the context, and its reading replaces the rule reading for every paper it processes. `strip_prefix` covers the common case of a brand prefix: with `strip_prefix: "PolyAn "`, `PolyAn Red4` is also found as `Red4`. `variant_prefix` marks values that come in pairs, `Carboxy` and `3D-Carboxy`: wording that names only the chemistry yields both as candidates.

   ```yaml
   surface:
     kind: text
     column: Surface modification
     variant_prefix: "3D-"
     description: "Surface chemistry as written, e.g. 'streptavidin-coated'"
     synonyms:
       carboxylated: Carboxy
       streptavidin: Streptavidin
       sav: Streptavidin
   ```

   The price of one rule: a catalogue cell that is a description rather than a name, `Low Aggregation` in the beads catalogue, is a wording like any other and can match ordinary prose near a vendor mention. The rule extractor then records a surface that is not one; the reviewer sees it on the card and deletes it, and the scorecard shows how often it happens.

5. **Mark what is stored but not extracted.** `secondary: true` keeps an attribute in the file format and the validation but leaves it out of the model's form and the scorecard. `format` is secondary: micron or submicron is the least a paper can say, and it never pins a product.

The finished files are in `catalogues/`. When it does not fit the CSV, loading stops with the attribute named: a column that is not in the CSV, a synonym whose value is not in its column, an unknown kind, a pattern that does not compile, a text pattern without exactly one group, an attribute name that is not a lower-case identifier, ids of unequal length. `uv run --env-file .env python -m panda_db.catalog` shows what loads: the product count and the number of values per attribute.

## How the rule extractor reads a paper

`panda_db/extract.py`, deterministic, no model. For every page of the converted paper:

1. **Chunks.** The page text is split into sentences; a table row from Docling (cells separated by `|`) stays one chunk.
2. **Trigger.** A chunk is processed only when it names the vendor or contains a product number with a known prefix. Everything else on the page is ignored.
3. **Window.** For a sentence, the sentence before and after are added, so an attribute stated in the next sentence is still found. A table row stands alone.
4. **Finders, one per kind.** In the window: every product number; the first size (`9 µm`, `9 µ m` as Docling sometimes writes it, `100-150 nm`, `500 nm`), resolved to the closest catalogue size and, where nanometre ranges overlap, to the range whose midpoint is closest; for each text attribute the first wording found, catalogue spellings and synonyms together, longer wordings first.
5. **Populations.** Each product number in the window becomes one population with that product as its single candidate. Without a product number, the window becomes one population whose candidates are computed from the attributes found.

The rules find what stands next to the vendor name. A bead size stated three pages away in a methods table is missed; that is the gap the model closes.

## How the model extractor reads a paper

`panda_db/llm_extract.py`. The whole paper, page by page, is sent to a language model with an instruction rendered from the definition:

- who the vendor is and what the product line is (`name`, `description`, `vendor_words`),
- the rules: one entry per population or product number, each population once, only the vendor's products, an empty list when there are none, units written as µm or nm,
- one line per primary attribute with its `description`,
- the vocabulary, one line per text or diameter attribute with the column's values, and the product number format,
- the answer form: page, quote, and one `<attribute>_raw` field per primary attribute.

`uv run --env-file .env python -m panda_db.llm_extract --prompt` prints this instruction as the model receives it; a run prints it once before the first paper.

The model answers with a tool call, or with a plain JSON object when the server or the model does not support tools; both are read. The answer length is capped (`PAPER_EXTRACTION_MAX_TOKENS`, default 10000) and a cut-off answer is reported and retried on the next run instead of being stored as empty. An Ollama model receives a context length sized to the paper with every request; without it Ollama cuts a long paper to 4k tokens silently. `PAPER_EXTRACTION_JSON_SCHEMA=1` asks for the answer as JSON constrained to the form, for servers that support it.

What the model writes is raw wording. The pipeline then resolves it exactly as it resolves the rules' findings, and resolves it again from the raw words whenever the database is built, so a synonym added later applies without a new model call.

## What both extractors share

`resolve_population` in `extract.py` takes a population with raw values and fills in the rest: the catalogue value per attribute through the same finders, and the candidate products. It runs on the model's answer, again on every database build for the model's stored readings (their stored catalogue values dropped first), and when the database loads a human file, so a reviewer may write `{"raw": "6.5 µm"}` and leave the catalogue value to the pipeline. A catalogue value written by a person is kept as written, even `null`, because a person may have decided that a value does not resolve.

## Measuring a change

`tests/labels/<line>/` holds one reference reading per paper, produced by a large language model (Claude Opus 5) reading the papers while the extractors were built, and checked in part by a PolyAn employee. They are not verified ground truth everywhere; they are the best reading available and the fixed yardstick. `uv run --env-file .env python -m panda_db.compare` scores both extractors against them: papers detected, attribute values found, product numbers found. Any change to the definition, the rules or the model is judged by that scorecard, not by reading a few outputs.

The routine for a change without touching the live data: a throwaway data folder with the papers linked in and the catalogue, definition, metadata and human files copied; `extract --force` and `llm_extract` there; `compare`; and `panda_db.db` to rebuild the database and diff it against the live one. Labels change only after re-reading a paper, never to improve a score.
