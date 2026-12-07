# How it works

## Components

- **Chat**: the [Modular RAG Template](https://github.com/aihpi/pilotproject-rag-template). Indexes the PDFs, answers questions with citations, calls tools. Contains no PolyAn-specific code.
- **tool-panda** (this repository): four database tools, the pipeline that builds the database they query, and the configuration that connects both to the template (`docker-compose.panda.yml`, `chainlit_tool/panda.yaml`).
- **Data folder**: PDFs, converted papers, product catalog and database. A folder outside both repositories; the environment variable `PANDA_DATA` holds its absolute path (in this repository's `.env` and in the template's `apps/chainlit/.env`). All paths below are relative to it.

```
PANDA_DATA/
  documents/<source>/            one folder per document set of the chat, each a data_sources entry in panda.yaml
    <line>_literature/           the papers of a product line, e.g. beads_literature/; the pipeline reads these (input)
  docling/<source>/              converted documents, one JSON and one .stamp per PDF (written by the chat)
  product_literature/
    product_literature.db        database of all product lines (output)
    <line>/                      one folder per product line, e.g. beads/
      catalogue.yaml                     catalogue definition: the CSV to read, the attributes, their synonyms (input; make check places the repository's copy)
      PolyAn_Katalog_Bead-Produkte.csv   product catalog (input), named in catalogue.yaml
      build/                             pipeline cache: metadata/, extracted/, llm_extracted/
      human_extracted/                   reviewed papers, one JSON each, written by the review app or by hand (input)
```

A product line is a folder `product_literature/<line>/` with a `catalogue.yaml` and the product CSV it names; a definition without its CSV is left out until the CSV is there (`make check` names it, `make update` warns). The lines are beads, slides and plates; their papers are in `documents/<line>_literature/`. The name is lower case letters, digits and `_`. `PRODUCT_LINE=<line>` before a command restricts the per-line steps and the review app to one line; the database is always rebuilt from every line.

## Data flow

```mermaid
flowchart LR
    pdf[documents/line_literature/*.pdf]
    csv[product_literature/line/CSV]
    yaml[product_literature/line/catalogue.yaml]
    json[docling/line_literature/*.json + .stamp]
    index[(chat search index)]
    meta[build/metadata/]
    ext[build/extracted/]
    llm[build/llm_extracted/]
    human[product_literature/line/human_extracted/]
    db[(product_literature/product_literature.db)]
    answer[chat answer]

    pdf -->|chat converts with Docling| json
    json -->|chat indexes| index
    json -->|metadata: DOI, Crossref, DataCite| meta
    json -->|extract: rules| ext
    json -->|llm_extract: model via gateway| llm
    csv --> ext
    csv --> llm
    yaml --> ext
    yaml --> llm
    llm -->|review app or make review: draft| human
    meta --> db
    ext -->|else| db
    llm -->|else| db
    human -->|finished| db
    csv --> db
    db -->|find_papers, describe_paper, count_papers, lookup_product| answer
    index -->|search| answer
```

The arrows from the converted JSON into `build/` and from `build/` into the database are the four steps of `make update`, run for every product line; the chat performs the conversion and indexing.

1. A PDF is placed in `documents/<line>_literature/` in the data folder.
2. The running chat converts it with Docling to `docling/<line>_literature/<stem>.json`, a structured representation of the paper with page numbers. A `<stem>.json.stamp` beside it records the Docling version, the conversion settings and a checksum of the PDF (SHA-256). The checksum is a fingerprint computed from the file's bytes; it changes whenever the content changes, so a replaced PDF is detected even if its modification time is not newer. The paper is converted again when any of the three changes. The chat indexes the converted text.
3. `make update` runs four steps. The first three run per product line and write to `product_literature/<line>/build/`; metadata and the model skip papers that already have output, the rules run again for every paper (seconds, no model call), so a changed definition reaches them. The fourth rebuilds the whole database from the files of all lines, with one reading per paper: the finished human file, else the model output, else the rule output.
4. The chat tools query `product_literature/product_literature.db` read-only.

## Pipeline steps

### metadata (`panda_db/metadata.py`)

- Finds the DOI: PDF metadata fields, then the text of the first two pages including headers and footers, then a Crossref title search (accepted only on a close title match).
- Fetches title, journal, year and first author from Crossref; DataCite is the fallback registry.
- Output: `build/metadata/<stem>.json`. A paper without a DOI is keyed `local:<stem>`.
- Rate limiting (HTTP 429) is retried twice, then raised.
- `--force` re-fetches existing files.

### extract (`panda_db/extract.py`)

- Rule-based, no model. Processes the text around a vendor mention and matches the attributes of the catalogue definition there; the rules are in [Extraction](extraction.md#how-the-rule-extractor-reads-a-paper).
- Output: `build/extracted/<stem>.json`, written again for every paper on each `make update`. Run alone, the module skips existing files unless `--force` is given.

### llm_extract (`panda_db/llm_extract.py`)

- Sends the whole paper to a language model through LiteLLM with an instruction rendered from the catalogue definition; the model answers with a tool call or a plain JSON object. Raw values are resolved with the same functions as in `extract.py`. Details in [Extraction](extraction.md#how-the-model-extractor-reads-a-paper).
- Output: `build/llm_extracted/<stem>.json`. Skipped when no model or no gateway is configured. `--force` re-extracts existing files; needed only for a changed instruction, not for a changed synonym (see db).
- Configuration: `PAPER_EXTRACTION_MODEL`, `PAPER_EXTRACTION_BASE_URL`, `PAPER_EXTRACTION_API_KEY`; defaults to `CHAT_MODEL`, `LITELLM_BASE_URL`, `LITELLM_API_KEY`. Optional: `PAPER_EXTRACTION_MAX_TOKENS`, `PAPER_EXTRACTION_JSON_SCHEMA`.

### db (`panda_db/db.py`)

- Rebuilds `product_literature/product_literature.db` completely on every run, in one transaction: all tables are dropped, created again and loaded. A run that fails halfway leaves the previous database unchanged, and readers see the old content until the new one is committed.
- Per product line: stores the definition (tables `product_line`, `attribute`, `synonym`, `line_word`, `vendor_word`) and the products of the CSV (`product`, `product_value`).
- Loads one paper row per DOI from the metadata files of all lines.
- Loads the mentions per line, one reading per paper, in this order of precedence: `human_extracted/<stem>.json` when `reviewed_by` is filled in, else `llm_extracted/<stem>.json`, else `extracted/<stem>.json`. Empty readings are skipped. `source` records which one was taken.
- Human and model populations pass through the same resolution (`extract.resolve_population`): an attribute with `raw` but no `catalog` key gets its catalog value from the finders, a present `catalog` value is kept, candidate products are computed. A model file's stored `catalog` values are dropped first (`review._machine`), so the model's raw words are translated with the current definition and a synonym added later needs no new model call; a `catalog` value in a human file is kept as the reviewer wrote it.
- Prints the review backlog at the end, see [Review](#review).

## Review

`product_literature/<line>/human_extracted/<stem>.json` is the reviewed reading of one paper; the steps and worked examples are in [Review](review.md). A text editor and the local review app (`make review-app`, `panda_db/review_app.py`) are two clients of the same file. It has the structure of `build/llm_extracted/<stem>.json` without the computed fields:

```json
{
  "document": "Awan_2019_EXCLIJournal",
  "reviewed_by": "AB",
  "notes": "Only 'Reference microbeads (PolyAn GmbH)', no attribute given.",
  "populations": [
    {
      "page": 3,
      "quote": "verbatim, as Docling renders it",
      "vendor": "PolyAn",
      "product_number": {"raw": "10512011"},
      "diameter": {"raw": "6.5 µm", "catalog": "6.5 µm"},
      "dye": null,
      "surface": {"raw": "streptavidin-coated", "catalog": "Streptavidin"},
      "notes": null
    }
  ]
}
```

| Rule | Effect |
|---|---|
| `reviewed_by` empty or missing | The file is a draft. The paper loads from the machine reading and stays on the backlog. |
| Population without an integer `page` or a non-empty `quote`, a `catalog` value that is not in the catalog, or a file that is not valid JSON | The file is reported as broken with the reason, the machine reading is used until it is fixed. |
| Attribute `null` | The paper does not state it. |
| Attribute with `raw` only | `catalog` is filled in from the raw value, as for the model output. |
| Attribute with `catalog` present, also `null` | Kept as written. `null` means the value does not resolve to the catalog, for example a 4.6 µm bead. |
| `surface` with a `catalog` value | Exact: `Carboxy` is not `3D-Carboxy`. Ambiguous wording is written as `{"raw": "carboxylated", "catalog": null, "family": "Carboxy", "is_3d": null}` and yields both variants as candidates. |
| `candidate_products`, `candidate_count`, `source` in the file | Ignored, computed at load time. |
| Empty `populations` with `reviewed_by` filled in | Reviewed: no PolyAn mentions of this line. Zero mentions load. |
| Population `notes` | Stored in `mention.note`. File-level `notes` stay in the file. |
| `format`, `spectra`, `lifetime` | Stored raw if present, not matched. `spectra` and `lifetime` may be a plain string. |

`make review` prints the backlog. Each paper appears in one group, the first applicable:

| Group | Meaning |
|---|---|
| human file without a converted paper of that name | The filename matches no paper with metadata in `build/metadata/`: a misspelled name, a paper whose metadata step failed, or a removed paper whose human file stayed. |
| human file broken | Not valid JSON or a population without `page` or `quote`; the error is shown. |
| nothing found by either extractor | Most likely a miss: papers are added because they use PolyAn products of their line. |
| rule found something, model nothing | Suspicious either way. |
| draft not finished | A human file with empty `reviewed_by`. |
| not reviewed, model reading in use | The ordinary backlog. |

`make update` and `make check` print the same groups with counts per product line, and the names for the first four. The review app writes a draft when a paper without a file is opened; `make review STEM="<stem>"` does the same from the terminal, finds the line by the stem and refuses if the file already exists. The review app has one tab per product line (all lines, or the one named in `PRODUCT_LINE`), each with its own backlog; the card fields come from the line's definition. Both take the model reading, the rule reading when the model found nothing, an empty list when neither did.

## Adding and removing papers

- A PDF copied into `documents/<line>_literature/` is noticed by the chat within seconds on Linux and macOS (file-change events) and within a few minutes on Windows (periodic re-check), converted, and indexed. `make update` adds it to the database.
- Deleting a converted JSON makes the chat convert that paper again. A JSON without a `.stamp` (hand-converted) is left alone until deleted.
- Deleting a PDF and its JSON removes the paper from the chat index within seconds; `make update` removes its build files and rebuilds the mentions without it. A human file for the paper stays where it is.
- The chat container writes as root on Linux, so files in `docling/` belong to root.
- Further document sets go into further folders under `documents/`, one `data_sources` entry in `chainlit_tool/panda.yaml` each; see [Extending](extending.md).
- First start on a corpus: about 30 seconds of conversion per paper, then indexing; with the `semantic` chunking in `panda.yaml` about 35 seconds per paper, because every sentence is embedded through the gateway. `heading` or `fixed_size` chunking indexes in minutes at some cost in retrieval quality.

## Catalogue and definition

- `product_literature/<line>/catalogue.yaml` is the catalogue definition of a product line: which CSV holds the products, which column is the id, the vendor words, and one entry per attribute the pipeline extracts, each with a kind, a column, a description and synonyms. `panda_db/catalog.py` reads both files; nothing about the attributes is written in the code. The CSV is the source of every vocabulary: a value is recognised by its catalogue spelling, and by the synonyms when papers say it differently.
- A definition that does not fit the CSV stops the pipeline at load with the attribute named.
- How the file is written from a CSV, and what each key does: [Extraction](extraction.md#from-the-csv-to-the-definition-file).

## Database schema

SQLite. All SQL that writes is in `panda_db/db.py`; the chat tool only reads.

Properties are stored one row per property, not one column per property, so every product line fits the same tables. The definition files are stored too, so the chat tool needs nothing but the database.

```mermaid
erDiagram
    product_line ||--o{ attribute : "product_line"
    product_line ||--o{ line_word : "product_line"
    product_line ||--o{ vendor_word : "product_line"
    product_line ||--o{ product : "product_line"
    product ||--o{ product_value : "product_id"
    paper ||--o{ mention : "paper_id"
    product_line ||--o{ mention : "product_line"
    mention ||--o{ mention_value : "mention_id"
    mention ||--|{ evidence : "mention_id"
    mention ||--o{ mention_product : "mention_id"
    product ||--o{ mention_product : "product_id"

    product_line {
        text name PK
        text description
    }
    attribute {
        text product_line PK, FK
        text name PK
        text kind
        text description
        int position
        int is_primary
        text strip_prefix
        text variant_prefix
    }
    synonym {
        text product_line PK
        text attribute PK
        text wording PK
        text value
    }
    line_word {
        text product_line PK, FK
        text word PK
    }
    vendor_word {
        text product_line PK, FK
        text word PK
    }
    product {
        text id PK
        text product_line FK
        text title
    }
    product_value {
        text product_id PK, FK
        text attribute PK
        text value PK
    }
    paper {
        int id PK
        text doi UK
        text title
        int year
        text journal
        text first_author
    }
    mention {
        int id PK
        int paper_id FK
        text product_line FK
        text vendor
        int candidate_count
        text source "rule, model, human"
        text note
    }
    mention_value {
        int mention_id FK
        text attribute
        text raw
        text catalog
    }
    evidence {
        int id PK
        int mention_id FK
        text source_file
        int page
        text quote
    }
    mention_product {
        int mention_id PK, FK
        text product_id PK, FK
    }
```

| Table | One row per | Columns |
|---|---|---|
| `product_line` | product line | `name`, `description` |
| `attribute` | attribute of a line's definition | `product_line`, `name`, `kind`, `description`, `position` (order in the definition), `is_primary`, `strip_prefix`, `variant_prefix` (NULL when unset) |
| `synonym` | wording that maps to a catalogue value | `product_line`, `attribute`, `wording`, `value` |
| `line_word` | word naming the line in user questions | `product_line`, `word` |
| `vendor_word` | vendor word of the definition, lower case; ignored in user questions | `product_line`, `word` |
| `product` | catalog product | `id`, `product_line`, `title` |
| `product_value` | property of a product | `product_id`, `attribute`, `value`; no row for a blank CSV cell |
| `paper` | DOI | `doi`, `title`, `year`, `journal`, `first_author` |
| `mention` | product population found in one paper by the reading that counts for it | `paper_id`, `product_line`, `vendor`, `candidate_count`, `source`, `note` |
| `mention_value` | property of a mention | `mention_id`, `attribute`, `raw`, `catalog`; a row only when the reading states the property |
| `evidence` | quote supporting a mention | `mention_id`, `source_file`, `page`, `quote` |
| `mention_product` | candidate product of a mention | `mention_id`, `product_id` |

- `raw` holds the value as written in the paper, with a diameter's unit spelled `µm` or `nm`; `catalog` holds the resolved catalog value.
- `candidate_count` is the number of rows in `mention_product` for the mention. 1 means a single identified product.
- `source` is `human`, `model` or `rule`: which reading of the paper was loaded. One paper has mentions from one source per line.
- `note` is the population's `notes` from a human file.
- A paper used by two product lines is one `paper` row with mentions of both lines.
- Product ids must be unique across lines; a collision stops the build with the line named.

Views: two per product line, generated from its attributes. A view is a saved query that reads like a table.

| View | Columns |
|---|---|
| `product_<line>` | `id`, `title`, one column per attribute with a CSV column, e.g. `product_beads.surface` |
| `mention_<line>` | `id`, `paper_id`, `vendor`, `candidate_count`, `source`, `note`, `<attribute>_raw` and `<attribute>_catalog` per attribute (`_raw` only for kind `free`), e.g. `mention_beads.surface_catalog` |

For beads the views have the columns the database had before product lines (`surface_catalog`, `diameter_raw`, ...).

## The chat tool

`chainlit_tool/panda_db.py` registers four tools through the template's `register_tool` decorator. They read every product line of the database; a new line needs no new tool. All four are listed in `tools.enabled` in `panda.yaml` next to the template's tools.

| Tool | Answers | Input |
|---|---|---|
| `find_papers` | Which papers used products like these | `product` in the user's words, or `product_number`; optional `line`, `year_from`, `year_to`, `limit` |
| `describe_paper` | Which products one paper used, every line, with quotes | `paper` as written: DOI, `Author et al. (2021)`, surname or title words |
| `count_papers` | How many papers, grouped | `group_by` year, journal, line or a property; optional `product`, `product_number`, `line`, years |
| `lookup_product` | What a product number is; which catalogue products match, and their values | `product_number` or `product`; optional `line`, `limit` |

- The user's wording is mapped to catalogue values with the synonyms, line words and vendor words stored in the database (`synonym`, `line_word`, `vendor_word`). If nothing is understood, the tool answers with the line's properties and example values. Words that filter nothing next to understood ones are named in the note (`Not used as a filter: ...`), a size the catalogue lacks as written (`100 µm`); the system prompt tells the model to say so. A line named without a property next to a line with one ("NHS slides and beads") is an error naming that line, never its whole line.
- `find_papers` ranks papers in tiers: `stated` (the paper states every requested property), `from_product` (the paper names one product that has them), `partly` (nothing contradicts, some properties are not stated; the model says "possibly"). For a product number the tiers are `printed` and `possible`; a `possible` paper is never described as having used the product. Their rows carry no `matched`, `not_stated` or `number_printed`: no property is compared, and the tier says whether the number is printed.
- Each `find_papers` row carries the index file name (`<stem>.pdf`). Content questions about those papers go to the template's full-text tool `rag_retrieve` (config key `search`) with `document` set to that name.
- Counts come from `count_papers` and are never estimated by the model. `possible` and `partly` papers are not counted in groups.
- The lines offered to the model (the `line` enum) are the product lines in the database, read when the chat starts; a definition whose CSV is missing is not in the database and not offered.
- A database without the tables `line_word`, `vendor_word` and `synonym` is older than the tool: every tool answers `the database is older than the tool; run make update`. A database with an empty `line_word` table was built from data-folder definitions without `line_words`: every tool answers `the product definitions predate the tool: run make check, copy each definition it reports as differs, then make update`.
- A bad argument from the model (a year or a limit in words, a list where text is expected) gives an `invalid argument` error, never a failed chat turn; an empty string counts as not given.
- Lists hold at most `limit` rows: the papers of `find_papers` in their ranked order, the products of `lookup_product` per line, and the candidates of an ambiguous `describe_paper` reference (no argument there). The default is 20 (`_LIMIT`), about the papers or products one answer of at most 250 words can name; a missing, empty, zero or negative `limit` means the default, and there is no maximum. Every cut list carries its total (`total` in `find_papers`, per line in `lookup_product`, `matches` for candidates) and `listed`, and the tool step shows the same rows under "k of n" (per tier for `find_papers`). Counts and the mentions of one paper are never cut. For a description or a line, `lookup_product` also returns every value of the matching products per property, with its number of products, never cut. The system prompt tells the model to give both numbers when a list is cut.
- Every tool shows its result as a markdown table in the chat's tool step: `find_papers` the tiers, `describe_paper` one row per mention (or the candidates), `count_papers` the counts per line and key plus the figures kept out of the counts, `lookup_product` the product, or per line the count, the values and the listed products. Each table numbers its rows from 1 in a first column `#`. In these tables the DOI is a link to doi.org; the file name is left out, it stays in the data for the model. Errors show no table. The descriptions in `tools.descriptions` in `panda.yaml` (English) instruct the model to summarise rather than repeat them and carry the routing rules between the database tools and `rag_retrieve`.
- The chat uses the fixed system prompt `chainlit_tool/system_prompt.md` (`prompt.system_prompt_path` in `panda.yaml`, resolved relative to the config file, so `/app/extra_tools/system_prompt.md` in the container), not the generated one. It carries the routing rules between the database tools and `rag_retrieve`, the tier wording and the answer rules. It is written in English, as are the tool descriptions in `panda.yaml`; only the heading `Anschlussfragen:` stays German, because the template's follow-up parser requires it with `language: de`. Its citation token (`Source N: <section> (S.<page>)`) must match the template's default citation format (`citation.token_word` "Source"; `S.` is accepted as page abbreviation); if the template changes that format, this file follows.
- `make check` names a definition in `product_literature/<line>/` that differs from `catalogues/<line>.yaml`.
- The database is opened with `mode=ro`. The default rollback journal is used because WAL mode requires write access to the mount.

## Connection to the template

- `docker-compose.panda.yml` mounts `PANDA_DATA` read-only into the `chainlit` and `ingest` services, mounts `PANDA_DATA/docling` read-write, mounts `chainlit_tool/` as `/app/extra_tools/`, and sets `RAG_CONFIG=extra_tools/panda.yaml` and `PANDA_DB_PATH`.
- `chainlit_tool/panda.yaml` is the RAG configuration: one data source per document set with its `docling_json_dir`, chunking, retrieval settings, enabled tools, starter questions.
- The template's `apps/chainlit/.env` sets `COMPOSE_FILE=docker-compose.yml:../../../tool-panda/docker-compose.panda.yml` and `PANDA_DATA`. Every `docker compose` command then includes the override.

## Evaluation

- `tests/labels/<line>/` contains one label per paper of a product line (beads only so far), written by a large language model (Claude Opus 5) and checked in part by a PolyAn employee: the bead attributes stated in the paper and the quotes they appear in. See `tests/labels/README.md` for the format.
- `uv run --env-file .env python -m panda_db.compare` scores both extractors against the labels of every line that has them and regenerates `tests/extraction_comparison.md`.
- The labels are test fixtures. The database does not read them.
