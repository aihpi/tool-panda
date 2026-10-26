# How it works

## Components

- **Chat**: the [Modular RAG Template](https://github.com/aihpi/pilotproject-rag-template). Indexes the PDFs, answers questions with citations, calls tools. Contains no PolyAn-specific code.
- **tool-panda** (this repository): the `search_bead_literature` tool, the pipeline that builds the database it queries, and the configuration that connects both to the template (`docker-compose.panda.yml`, `chainlit_tool/panda.yaml`).
- **Data folder**: PDFs, converted papers, product catalog and database. A folder outside both repositories; the environment variable `PANDA_DATA` holds its absolute path (in this repository's `.env` and in the template's `apps/chainlit/.env`). All paths below are relative to it.

```
PANDA_DATA/
  documents/<source>/            one folder per document set of the chat, each a data_sources entry in panda.yaml
    beads_literature/            the papers; the only folder the pipeline reads (input)
  docling/<source>/              converted documents, one JSON and one .stamp per PDF (written by the chat)
  bead_db/
    catalogue.yaml                     catalogue definition: the CSV to read, the attributes, their synonyms (input; make check places the repository's copy)
    PolyAn_Katalog_Bead-Produkte.csv   product catalog (input)
    panda.db                           database (output)
    build/                             pipeline cache: metadata/, extracted/, llm_extracted/
    human_extracted/                   reviewed papers, one JSON each, written by the review app or by hand (input)
```

## Data flow

```mermaid
flowchart LR
    pdf[documents/beads_literature/*.pdf]
    csv[bead_db/PolyAn_Katalog_Bead-Produkte.csv]
    yaml[bead_db/catalogue.yaml]
    json[docling/beads_literature/*.json + .stamp]
    index[(chat search index)]
    meta[build/metadata/]
    ext[build/extracted/]
    llm[build/llm_extracted/]
    human[bead_db/human_extracted/]
    db[(bead_db/panda.db)]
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
    db -->|search_bead_literature| answer
    index -->|search| answer
```

The arrows from the converted JSON into `build/` and from `build/` into `panda.db` are the four steps of `make update`; the chat performs the conversion and indexing.

1. A PDF is placed in `documents/beads_literature/` in the data folder.
2. The running chat converts it with Docling to `docling/beads_literature/<stem>.json`, a structured representation of the paper with page numbers. A `<stem>.json.stamp` beside it records the Docling version, the conversion settings and a checksum of the PDF (SHA-256). The checksum is a fingerprint computed from the file's bytes; it changes whenever the content changes, so a replaced PDF is detected even if its modification time is not newer. The paper is converted again when any of the three changes. The chat indexes the converted text.
3. `make update` runs four steps. The first three write to `bead_db/build/` and skip papers that already have output. The fourth rebuilds the mentions in `panda.db` from one reading per paper: the finished human file, else the model output, else the rule output.
4. The chat tool queries `bead_db/panda.db` read-only.

## Pipeline steps

### metadata (`panda_db/metadata.py`)

- Finds the DOI: PDF metadata fields, then the text of the first two pages including headers and footers, then a Crossref title search (accepted only on a close title match).
- Fetches title, journal, year and first author from Crossref; DataCite is the fallback registry.
- Output: `build/metadata/<stem>.json`. A paper without a DOI is keyed `local:<stem>`.
- Rate limiting (HTTP 429) is retried twice, then raised.
- `--force` re-fetches existing files.

### extract (`panda_db/extract.py`)

- Rule-based, no model. Processes the text around a vendor mention and matches the attributes of the catalogue definition there; the rules are in [Extraction](extraction.md#how-the-rule-extractor-reads-a-paper).
- Output: `build/extracted/<stem>.json`. `--force` re-extracts existing files, needed after a change to the definition or the catalogue.

### llm_extract (`panda_db/llm_extract.py`)

- Sends the whole paper to a language model through LiteLLM with an instruction rendered from the catalogue definition; the model answers with a tool call or a plain JSON object. Raw values are resolved with the same functions as in `extract.py`. Details in [Extraction](extraction.md#how-the-model-extractor-reads-a-paper).
- Output: `build/llm_extracted/<stem>.json`. Skipped when no model or no gateway is configured. `--force` re-extracts existing files.
- Configuration: `PAPER_EXTRACTION_MODEL`, `PAPER_EXTRACTION_BASE_URL`, `PAPER_EXTRACTION_API_KEY`; defaults to `CHAT_MODEL`, `LITELLM_BASE_URL`, `LITELLM_API_KEY`. Optional: `PAPER_EXTRACTION_MAX_TOKENS`, `PAPER_EXTRACTION_JSON_SCHEMA`.

### db (`panda_db/db.py`)

- Creates `bead_db/panda.db` if missing and loads the catalog and the metadata files. Products and papers are inserted once and never updated.
- Deletes all mentions and reloads them, one reading per paper, in this order of precedence: `human_extracted/<stem>.json` when `reviewed_by` is filled in, else `llm_extracted/<stem>.json`, else `extracted/<stem>.json`. Empty readings are skipped. `source` records which one was taken.
- Human populations pass through the same resolution as the model output (`extract.resolve_population`): an attribute with `raw` but no `catalog` key gets its catalog value from the finders, a present `catalog` value is kept, candidate products are computed.
- Prints the review backlog at the end, see [Review](#review).

## Review

`bead_db/human_extracted/<stem>.json` is the reviewed reading of one paper; the steps and worked examples are in [Review](review.md). A text editor and the local review app (`make review-app`, `panda_db/review_app.py`) are two clients of the same file. It has the structure of `build/llm_extracted/<stem>.json` without the computed fields:

```json
{
  "document": "Awan_2019_EXCLIJournal",
  "reviewed_by": "DG",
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
| Empty `populations` with `reviewed_by` filled in | Reviewed: no PolyAn bead mentions. Zero mentions load. |
| Population `notes` | Stored in `mention.note`. File-level `notes` stay in the file. |
| `format`, `spectra`, `lifetime` | Stored raw if present, not matched. `spectra` and `lifetime` may be a plain string. |

`make review` prints the backlog. Each paper appears in one group, the first applicable:

| Group | Meaning |
|---|---|
| human file without a converted paper of that name | Filename does not match a stem in `docling/beads_literature/`. |
| human file broken | Not valid JSON or a population without `page` or `quote`; the error is shown. |
| nothing found by either extractor | Most likely a miss: papers are added because they use PolyAn beads. |
| rule found something, model nothing | Suspicious either way. |
| draft not finished | A human file with empty `reviewed_by`. |
| not reviewed, model reading in use | The ordinary backlog. |

`make update` and `make check` print the same groups with counts, and the names for the first four. The review app writes a draft when a paper without a file is opened; `make review STEM="<stem>"` does the same from the terminal and refuses if the file already exists. Both take the model reading, the rule reading when the model found nothing, an empty list when neither did.

## Adding and removing papers

- A PDF copied into `documents/beads_literature/` is noticed by the chat within seconds on Linux and macOS (file-change events) and within a few minutes on Windows (periodic re-check), converted, and indexed. `make update` adds it to the database.
- Deleting a converted JSON makes the chat convert that paper again. A JSON without a `.stamp` (hand-converted) is left alone until deleted.
- Deleting a PDF and its JSON removes the paper from the chat index within seconds; `make update` removes its build files and rebuilds the mentions without it. A human file for the paper stays where it is.
- The chat container writes as root on Linux, so files in `docling/` belong to root.
- Further document sets go into further folders under `documents/`, one `data_sources` entry in `chainlit_tool/panda.yaml` each; see [Extending](extending.md).
- First start on a corpus: about 30 seconds of conversion per paper, then indexing; with the `semantic` chunking in `panda.yaml` about 50 minutes for 84 papers, because every sentence is embedded through the gateway. `heading` or `fixed_size` chunking indexes in minutes at some cost in retrieval quality.

## Catalogue and definition

- `bead_db/catalogue.yaml` is the catalogue definition: which CSV holds the products, which column is the id, the vendor words, and one entry per attribute the pipeline extracts, each with a kind, a column, a description and synonyms. `panda_db/catalog.py` reads both files; nothing about the attributes is written in the code. The CSV is the source of every vocabulary: a value is recognised by its catalogue spelling, and by the synonyms when papers say it differently.
- A definition that does not fit the CSV stops the pipeline at load with the attribute named.
- How the file is written from a CSV, and what each key does: [Extraction](extraction.md#from-the-csv-to-the-definition-file).

## Database schema

SQLite. All SQL is in `panda_db/db.py`.

```mermaid
erDiagram
    paper ||--o{ mention : "paper_id"
    mention ||--|{ evidence : "mention_id"
    mention ||--o{ mention_product : "mention_id"
    product ||--o{ mention_product : "product_id"

    paper {
        int id PK
        text doi UK
        text title
        int year
        text journal
        text first_author
    }
    product {
        text id PK "8 digits"
        text catalogue
        text title
        text format
        text surface
        text diameter
        text dye
        int is_current
    }
    mention {
        int id PK
        int paper_id FK
        text vendor
        text diameter_raw
        text diameter_catalog
        text dye_raw
        text dye_catalog
        text surface_raw
        text surface_catalog
        text product_number_raw
        text product_number_catalog
        text format_raw
        text format_catalog
        text spectra_raw
        text lifetime_raw
        int candidate_count
        text source "rule, model, human"
        text note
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
| `paper` | DOI | `doi`, `title`, `year`, `journal`, `first_author` |
| `product` | catalog product | `id`, `catalogue`, `title`, `format`, `surface`, `diameter`, `dye`, `is_current` |
| `mention` | bead population found in one paper by the reading that counts for it | `paper_id`, `vendor`, `diameter_raw`, `diameter_catalog`, `dye_raw`, `dye_catalog`, `surface_raw`, `surface_catalog`, `product_number_raw`, `product_number_catalog`, `format_raw`, `format_catalog`, `spectra_raw`, `lifetime_raw`, `candidate_count`, `source`, `note` |
| `evidence` | quote supporting a mention | `mention_id`, `source_file`, `page`, `quote` |
| `mention_product` | candidate product of a mention | `mention_id`, `product_id` |

- `*_raw` holds the value as written in the paper, with a diameter's unit spelled `µm` or `nm`; `*_catalog` holds the resolved catalog value.
- `candidate_count` is the number of rows in `mention_product` for the mention. 1 means a single identified product.
- `source` is `human`, `model` or `rule`: which reading of the paper was loaded. One paper has mentions from one source only.
- `note` is the population's `notes` from a human file.
- `paper` and `product` use `INSERT OR IGNORE`: new rows are added, existing rows are not updated.
- Indexes: `mention(paper_id)`, `mention(candidate_count)`, `mention_product(product_id)`.

## The chat tool

`chainlit_tool/panda_db.py` registers `search_bead_literature` through the template's `register_tool` decorator.

- Parameters: `surface`, `diameter`, `dye`, `product_id`, `limit`. The first three are enums read from the database when the schema is built.
- Queries with at most one attribute and no `product_id` return a list of papers grouped by DOI and attributes.
- Queries with a `product_id` or two or more attributes return full detail including quotes and a `confirmed` flag (true when the product number appears in the paper text).
- The result table is displayed in the chat's tool step. The tool description instructs the model to summarise rather than repeat it.
- The database is opened with `mode=ro`. The default rollback journal is used because WAL mode requires write access to the mount.

## Connection to the template

- `docker-compose.panda.yml` mounts `PANDA_DATA` read-only into the `chainlit` and `ingest` services, mounts `PANDA_DATA/docling` read-write, mounts `chainlit_tool/` as `/app/extra_tools/`, and sets `RAG_CONFIG=extra_tools/panda.yaml` and `PANDA_DB_PATH`.
- `chainlit_tool/panda.yaml` is the RAG configuration: the data source with `docling_json_dir`, chunking, retrieval settings, enabled tools, starter questions.
- The template's `apps/chainlit/.env` sets `COMPOSE_FILE=docker-compose.yml:../../../tool-panda/docker-compose.panda.yml` and `PANDA_DATA`. Every `docker compose` command then includes the override.

## Evaluation

- `tests/labels/` contains one label per paper, written by a large language model (Claude Opus 5) and checked in part by a PolyAn employee: the bead attributes stated in the paper and the quotes they appear in. See `tests/labels/README.md` for the format.
- `uv run --env-file .env python -m panda_db.compare` scores both extractors against the labels and regenerates `tests/extraction_comparison.md`.
- The labels are test fixtures. The database does not read them.
