# Extending

Paths such as `bead_db/panda.db` are relative to the data folder `PANDA_DATA`, see [How it works](how-it-works.md).

## The catalogue definition

`bead_db/catalogue.yaml` tells the pipeline what to extract; how it is written from a CSV and what each key does is in [Extraction](extraction.md#from-the-csv-to-the-definition-file). The reference copy is `catalogues/beads.yaml` in the repository; `make check` copies it into the data folder when it is missing. A change that should reach every installation goes into the repository copy; a local change into the data folder copy.

Keys at a glance:

| Key | Meaning |
|---|---|
| `name`, `description`, `vendor_words` | Product line, one sentence about it, the words that mark a vendor mention |
| `catalog`, `csv`, `id_column`, `title_column` | The CSV, its dialect when not `;` and `utf-8-sig`, and its two fixed columns |
| `attributes.<name>.kind` | `text`, `diameter`, `product_number` or `free` |
| `column`, `description` | The CSV column with the values; one line for the model |
| `synonyms`, `strip_prefix`, `variant_prefix` | How papers write the values when not as the catalogue spells them; the spelling itself is always recognised |
| `pattern`, `prefix` | Product numbers: how they look in text, how many leading digits identify one |
| `secondary: true` | Stored and validated, not asked from the model, not scored |

## New dye, surface or size

1. Add the product to the CSV named in `catalogue.yaml`. The extractors read their vocabulary from it.
2. New paper wording for an existing value: add it under `synonyms` of that attribute in `catalogue.yaml`.
3. Rebuild: back up `panda.db`, delete it, then `uv run --env-file .env python -m panda_db.extract --force` and `... panda_db.llm_extract --force`. Then `make update`.

## Second catalogue

For the extraction step, a second product line is a definition file plus its CSV, with its own attribute names and synonyms; the walk-through is in [Extraction](extraction.md#from-the-csv-to-the-definition-file). The database, the chat tool and the review app's card fields are still shaped for the beads attributes; whether a second catalogue shares the database or gets its own, and how the folders are laid out, is decided when it exists.

## Pipeline commands

`make update` runs the four steps in order. Each can be run alone, for example to redo one with `--force`:

```bash
uv run --env-file .env python -m panda_db.metadata [--force]      # DOI and registries -> build/metadata/
uv run --env-file .env python -m panda_db.extract [--force]       # rules -> build/extracted/
uv run --env-file .env python -m panda_db.llm_extract [--force]   # model -> build/llm_extracted/
uv run --env-file .env python -m panda_db.llm_extract --prompt    # print the instruction the model receives, no model call
uv run --env-file .env python -m panda_db.review_app [--port N]   # the review app (make review-app)
uv run --env-file .env python -m panda_db.review [<stem>]         # backlog, or a draft for one paper (make review)
uv run --env-file .env python -m panda_db.db                      # load build/ and human_extracted/ into panda.db (make db)
uv run --env-file .env python -m panda_db.compare                 # scorecard against tests/labels/
uv run --env-file .env python -m panda_db.catalog                 # the definition as loaded: products and values per attribute
```

`.env` is read by `uv` through `--env-file .env`, in the `make` targets and on the command line alike; a bare `uv run` does not read it and stops with `PANDA_DATA is not set`.

## Extraction rules

- Rules are in `panda_db/extract.py`, one finder per kind; how they read a paper is in [Extraction](extraction.md#how-the-rule-extractor-reads-a-paper). Patterns are built from the definition and the CSV at load time.
- After a rule change run `uv run --env-file .env python -m panda_db.extract --force`, then measure it with `... panda_db.compare`, which regenerates `tests/extraction_comparison.md`.
- Labels in `tests/labels/` change only after re-reading the paper, not to improve a score.
- `make test` runs the unit tests.

## Extraction model

`PAPER_EXTRACTION_MODEL`, `PAPER_EXTRACTION_BASE_URL` and `PAPER_EXTRACTION_API_KEY` in `.env` select a model and gateway for extraction independently of the chat. Rerun `llm_extract` with `--force` to re-extract existing papers. `--prompt` prints the instruction the model receives.

- `PAPER_EXTRACTION_MAX_TOKENS` caps the answer length, default 10000. A model that rambles stops there instead of running for an hour.
- `PAPER_EXTRACTION_JSON_SCHEMA=1` asks for the answer as a JSON object constrained to the schema instead of a tool call. For servers that support it; the answer is read either way.
- An Ollama model (`ollama/<name>`) receives the context length with every request, sized to the paper. Without it Ollama cuts the paper to its default 4k tokens without a message.

## Review step

The review is a file per paper in `bead_db/human_extracted/`. Three pieces of code touch it: `panda_db/review.py` (the check every file passes, the backlog, the draft writer), `panda_db/review_app.py` with `review_app.html` (the browser editor), and the loader in `panda_db/db.py`. The reviewer's guide is [Review](review.md), the loader rules are in [How it works](how-it-works.md#review).

- The check validates every attribute of the definition: a catalogue value must be one of the column's values, a `free` attribute may be a plain string.
- The app is a standard-library HTTP server on localhost with five routes (the page, the backlog, one paper, the PDF, save) and one HTML file with plain JavaScript. It reads the dropdown values through `review.catalog()`, the page texts through `docling_io`, and validates a save with `review.check()`, the same function `make update` uses. The card fields are still written out per beads attribute in the HTML.
- The text-editor route stays the fallback and needs no code: `make review STEM=` writes the draft, the loader checks the file.
- The labels in `tests/labels/`, written by a language model and checked in part by PolyAn, are the same reading in a richer format (several quotes per population, other vendors, PolyAn's annotations). They are test fixtures and are not read by the database.

## Additional document set

- Add a folder under `PANDA_DATA/documents/` and a second `data_sources` entry in `chainlit_tool/panda.yaml` with its own `docling_json_dir`. The chat converts and indexes it on the next start.
- A database for the new set requires its own catalogue definition, see [Second catalogue](#second-catalogue).

## Additional tool

- One Python file in `chainlit_tool/`. A handler decorated with `register_tool("<name>", build_schema=...)` receives the model's arguments and a `ToolContext` and returns a `ToolResult`. Types are documented in the template's `tools/base.py`; `chainlit_tool/panda_db.py` is a complete example.
- Add the name to `tools.enabled` in `panda.yaml`. The template loads every `.py` in the mounted `extra_tools/` folder at start.
- Open the database with `mode=ro`; the mount is read-only.

## Reuse for another corpus

Domain-independent: the template, the Compose override pattern, `metadata.py`, `docling_io.py`, `catalog.py`, `extract.py`, `llm_extract.py`, `review.py`, `review_app.py`, the label format and `compare.py`. The product knowledge lives in the definition file and the CSV.

Still shaped for beads: the fixed attribute columns in `db.py` and the ER diagram, the parameters and SQL in `chainlit_tool/panda_db.py`, the card fields in `review_app.html`.
