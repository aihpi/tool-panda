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
    subgraph chat["the chat, on its own"]
        pdf[documents/line_literature/*.pdf] -->|Docling| json[docling/line_literature/*.json]
        json --> index[(search index)]
    end
    subgraph update["make update, per product line"]
        meta[build/metadata/]
        rules[build/extracted/]
        model[build/llm_extracted/]
    end
    subgraph review["review"]
        human[human_extracted/]
    end
    definition[catalogue.yaml and CSV]
    db[(product_literature.db)]
    answer[chat answer]
    json -->|DOI, Crossref, DataCite| meta
    json -->|rules| rules
    json -->|language model| model
    definition --> rules
    definition --> model
    model -->|draft| human
    human -->|1 reviewed| db
    model -->|2| db
    rules -->|3| db
    meta --> db
    definition --> db
    db -->|database tools| answer
    index -->|rag_retrieve| answer
```

The chat converts and indexes every PDF on its own; `make update` runs the metadata, rules and model steps for every product line and then builds the database. The numbers on the arrows into the database are the order of precedence for a paper's reading: the reviewed file, else the model reading, else the rule reading.

1. A PDF is placed in `documents/<line>_literature/` in the data folder.
2. The running chat converts it with Docling to `docling/<line>_literature/<stem>.json`, a structured representation of the paper with page numbers. A `<stem>.json.stamp` beside it records the Docling version, the conversion settings and a checksum of the PDF; the paper is converted again when any of the three changes, so a replaced PDF is detected whatever its date. The chat indexes the converted text.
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
- Configuration: [Extending](extending.md#extraction-model).

### db (`panda_db/db.py`)

- Rebuilds `product_literature/product_literature.db` completely on every run, in one transaction: all tables are dropped, created again and loaded. A run that fails halfway leaves the previous database unchanged, and readers see the old content until the new one is committed.
- Per product line: stores the definition (tables `product_line`, `attribute`, `synonym`, `line_word`, `vendor_word`) and the products of the CSV (`product`, `product_value`).
- Loads one paper row per DOI from the metadata files of all lines.
- Loads the mentions per line, one reading per paper, in this order of precedence: `human_extracted/<stem>.json` when `reviewed_by` is filled in, else `llm_extracted/<stem>.json`, else `extracted/<stem>.json`. Empty readings are skipped. `source` records which one was taken.
- Human and model readings are resolved like the rule reading: an attribute with `raw` but no `catalog` gets its catalogue value, and the candidate products are computed. The model's catalogue values are recomputed from its raw words on every build, so a synonym added later needs no new model call; a `catalog` value in a human file is kept as the reviewer wrote it.
- Prints the review backlog at the end, see [Review](#review).

## Review

`product_literature/<line>/human_extracted/<stem>.json` is the reviewed reading of one paper, written by the review app (`make review-app`) or a text editor. With `reviewed_by` filled in, the database takes it instead of the model or rule reading; a draft or a file that fails the check leaves the machine reading in use, and the check's reason is printed. The file format, the rules, the backlog groups and worked examples: [Review](review.md).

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
    product_line ||--o{ attribute : defines
    product_line ||--o{ synonym : words
    product_line ||--o{ line_word : names
    product_line ||--o{ vendor_word : marks
    product_line ||--o{ product : lists
    product ||--o{ product_value : has
    paper ||--o{ mention : contains
    product_line ||--o{ mention : of
    mention ||--o{ mention_value : states
    mention ||--|{ evidence : quotes
    mention ||--o{ mention_product : candidates
    product ||--o{ mention_product : matches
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


## The chat tool

`chainlit_tool/panda_db.py` registers four tools through the template's `register_tool` decorator. They read every product line of the database, so a new line needs no new tool. `panda.yaml` enables them in `tools.enabled` and holds their descriptions in `tools.descriptions`, the only copy. What they answer, the tiers and how to read a result: [Using the chat](chat.md).

| Tool | Answers | Input |
|---|---|---|
| `find_papers` | Which papers used products like these | `product` in the user's words, or `product_number`; optional `line`, `year_from`, `year_to`, `limit` |
| `describe_paper` | Which products one paper used, every line, with quotes | `paper` as written: DOI, `Author et al. (2021)`, surname or title words |
| `count_papers` | How many papers, grouped | `group_by` year, journal, line or a property; optional `product`, `product_number`, `line`, years |
| `lookup_product` | What a product number is; which catalogue products match, and their values | `product_number` or `product`; optional `line`, `limit` |

- **Wording.** The user's words are mapped to catalogue values with the synonyms, line words and vendor words in the database (`synonym`, `line_word`, `vendor_word`). Nothing understood: an error with the line's properties and example values. Words that filter nothing next to understood ones are named in the note `Not used as a filter: ...`, articles and prepositions excepted. A line named without a property next to a line with one ("NHS slides and beads") is an error.
- **Full text.** Each `find_papers` row carries the index file name (`<stem>.pdf`) for the template's full-text tool `rag_retrieve` (config key `search`) with `document`.
- **Lists.** At most `limit` rows: the papers of `find_papers` in ranked order, the products of `lookup_product` per line, the candidates of an ambiguous `describe_paper` reference (no argument there). The default `_LIMIT` is 20, about the papers or products one answer of at most 250 words can name; missing, empty or below 1 means the default, and there is no maximum. Every list carries its total (`total`, per line `total`, `matches`) and `listed`. Counts, the mentions of one paper and the value overview of `lookup_product` are never cut.
- **Tool step.** Each result is shown as a markdown table with numbered rows (`#`), the DOI as a link to doi.org and without the file name, which stays in the data for the model. Errors show no table.
- **Line choices.** The `line` enum lists the product lines in the database, read when the chat starts.
- **Errors.** A database older than the tool, or built from definitions without `line_words`, makes every tool answer with the steps to fix it. A bad argument (a year or a limit in words, a list where text is expected) gives an `invalid argument` error, never a failed chat turn; an empty string counts as not given.
- **Read-only.** The database is opened with `mode=ro`.
- **System prompt.** `chainlit_tool/system_prompt.md` (`prompt.system_prompt_path`, `auto_generate: false`) holds the routing between the database tools and `rag_retrieve`, the tier wording and the answer rules. It is English, like the descriptions; only the heading `Anschlussfragen:` stays German, because the template's follow-up parser requires it with `language: de`. Its citation token `Source N: <section> (S.<page>)` must match the template's default citation format; if the template changes that format, this file follows.

## Connection to the template

The two lines in the template's `.env`, the Compose override and `panda.yaml`: [Quickstart](quickstart.md#files-involved).

## Evaluation

`tests/labels/<line>/` holds reference readings, test fixtures the database does not read (format and origin: `tests/labels/README.md`). `uv run --env-file .env python -m panda_db.compare` scores both extractors against them and regenerates `tests/extraction_comparison.md`.
