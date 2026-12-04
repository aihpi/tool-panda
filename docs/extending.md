# Extending

Paths such as `product_literature/product_literature.db` are relative to the data folder `PANDA_DATA`, see [How it works](how-it-works.md).

## The catalogue definition

`product_literature/<line>/catalogue.yaml` tells the pipeline what to extract for a product line; how it is written from a CSV and what each key does is in [Extraction](extraction.md#from-the-csv-to-the-definition-file). The reference copies are `catalogues/<line>.yaml` in the repository (beads, slides, plates); `make check` copies one into the data folder when it is missing there. A line without the product CSV next to its definition is left out of `make update` until the CSV is there. A change that should reach every installation goes into the repository copy; a local change into the data folder copy.

Keys at a glance:

| Key | Meaning |
|---|---|
| `name`, `description`, `vendor_words` | Product line, one sentence about it, the words that mark a vendor mention |
| `line_words` | The line's generic nouns in English and German, lower case (`slides`, `objektträger`, `platten`); optional, empty when missing. Specific forms such as `coverslip` stay values or synonyms |
| `mention_noun` | What the model prompt calls one mention; default `population` (beads), `product` for slides and plates |
| `catalog`, `csv`, `id_column`, `title_column` | The CSV, its dialect when not `;` and `utf-8-sig`, and its two fixed columns |
| `attributes.<name>.kind` | `text`, `diameter`, `product_number` or `free` |
| `column`, `description` | The CSV column with the values; one line for the model |
| `synonyms`, `strip_prefix`, `variant_prefix` | How papers write the values when not as the catalogue spells them; the spelling itself is always recognised |
| `pattern`, `prefix` | Product numbers: how they look in text, how many leading digits identify one |
| `pattern` on a `text` attribute | A regular expression with one group that cuts the value out of the cell, so one column can hold several properties: `'^([23]D)-'` gives `3D` for `3D-Epoxy`, a cell without a match has no value |
| `secondary: true` | Stored and validated, not asked from the model, not scored |

## New dye, surface or size

1. Add the product to the CSV named in `catalogue.yaml`. The extractors read their vocabulary from it.
2. New paper wording for an existing value: add it under `synonyms` of that attribute in `catalogue.yaml`.
3. `make update`. The rules run again, the model's stored readings are translated with the current definition, and the database is rebuilt, so the new product and the new wording are in it afterwards. A new model run (`llm_extract --force`) is needed only when the instruction should change, for example for a new attribute.

## Adding a product line

A product line (slides, plates, ...) needs no code change. Name it in lower case letters, digits and `_`, e.g. `slides`.

| Step | Where |
|---|---|
| Papers | `documents/slides_literature/` in the data folder |
| Definition and CSV | `product_literature/slides/catalogue.yaml` and the CSV it names; the walk-through is in [Extraction](extraction.md#from-the-csv-to-the-definition-file). Version the definition as `catalogues/slides.yaml` in the repository so that `make check` places it in every installation; the line counts once the CSV is next to it. |
| Chat sources | a `data_sources` entry in `chainlit_tool/panda.yaml` with `path: /panda-data/documents/slides_literature` and `docling_json_dir: /panda-data/docling/slides_literature` |
| Chat tool | none: `find_papers`, `describe_paper`, `count_papers` and `lookup_product` read every line in the database, so the new line is picked up after `make update` and a chat restart |
| Build | `make update` processes every line; `PRODUCT_LINE=slides make update` restricts the first three steps to one line |

All lines share `product_literature/product_literature.db`, see [How it works](how-it-works.md#database-schema). The review app shows the new line as a tab and builds its cards from the definition.

### Moving from `bead_db/`

Before product lines, the data folder had `bead_db/` with `panda.db`. `make check`, `make update`, `make db` and `make test` stop when they find it; the first two print these steps. Move it before the next `make up`: the tools read the lines from `product_literature/<line>/`.

1. Back up `bead_db/`.
2. Move `bead_db/catalogue.yaml`, the product CSV, `build/` and `human_extracted/` to `product_literature/beads/`.
3. `make update` builds `product_literature/product_literature.db`. No paper is extracted again.
4. Restart the chat (`make down`, `make up` in the template): the tools read the new database.

`bead_db/` with the old `panda.db` is no longer read and can be removed once the new database is checked.

## Pipeline commands

`make update` runs the four steps in order. Each can be run alone, for example to redo one with `--force`:

```bash
uv run --env-file .env python -m panda_db.metadata [--force]      # DOI and registries -> build/metadata/
uv run --env-file .env python -m panda_db.extract [--force]       # rules -> build/extracted/
uv run --env-file .env python -m panda_db.llm_extract [--force]   # model -> build/llm_extracted/
uv run --env-file .env python -m panda_db.llm_extract --prompt    # print the instruction the model receives, no model call
uv run --env-file .env python -m panda_db.review_app [--port N]   # the review app (make review-app)
uv run --env-file .env python -m panda_db.review [<stem>]         # backlog, or a draft for one paper (make review)
uv run --env-file .env python -m panda_db.db                      # rebuild the database from build/ and human_extracted/ (make db)
uv run --env-file .env python -m panda_db.compare                 # scorecard against tests/labels/<line>/
uv run --env-file .env python -m panda_db.catalog                 # the definition as loaded: products and values per attribute
```

`.env` is read by `uv` through `--env-file .env`, in the `make` targets and on the command line alike; a bare `uv run` does not read it and stops with `PANDA_DATA is not set`.

## Extraction rules

- Rules are in `panda_db/extract.py`, one finder per kind; how they read a paper is in [Extraction](extraction.md#how-the-rule-extractor-reads-a-paper). Patterns are built from the definition and the CSV at load time.
- After a rule change run `make update` (it runs the rules for every paper) or `uv run --env-file .env python -m panda_db.extract --force`, then measure it with `... panda_db.compare`, which regenerates `tests/extraction_comparison.md`.
- Labels in `tests/labels/<line>/` change only after re-reading the paper, not to improve a score.
- `make test` runs the unit tests.

## Extraction model

`PAPER_EXTRACTION_MODEL`, `PAPER_EXTRACTION_BASE_URL` and `PAPER_EXTRACTION_API_KEY` in `.env` select a model and gateway for extraction independently of the chat. Rerun `llm_extract` with `--force` to re-extract existing papers. `--prompt` prints the instruction the model receives.

- `PAPER_EXTRACTION_MAX_TOKENS` caps the answer length, default 10000. A model that rambles stops there instead of running for an hour.
- `PAPER_EXTRACTION_JSON_SCHEMA=1` asks for the answer as a JSON object constrained to the schema instead of a tool call. For servers that support it; the answer is read either way.
- An Ollama model (`ollama/<name>`) receives the context length with every request, sized to the paper. Without it Ollama cuts the paper to its default 4k tokens without a message.

## Review step

The review is a file per paper in `product_literature/<line>/human_extracted/`. Three pieces of code touch it: `panda_db/review.py` (the check every file passes, the backlog, the draft writer), `panda_db/review_app.py` with `review_app.html` (the browser editor), and the loader in `panda_db/db.py`. The reviewer's guide is [Review](review.md), the loader rules are in [How it works](how-it-works.md#review).

- The check validates every attribute of the definition: a catalogue value must be one of the column's values, a `free` attribute may be a plain string.
- The app is a standard-library HTTP server on localhost and one HTML file with plain JavaScript. Routes: the page, `/api/lines`, `/api/<line>/backlog`, `/api/<line>/paper/<stem>` (read and save), `/pdf/<line>/<stem>`. A paper's answer carries the line's attributes in definition order (`form`), and the page builds the card fields from them. It reads the page texts through `docling_io` and validates a save with `review.check()`, the same function `make update` uses.
- The text-editor route stays the fallback and needs no code: `make review STEM=` writes the draft, the loader checks the file.
- The labels in `tests/labels/<line>/`, written by a language model and checked in part by PolyAn, are the same reading in a richer format (several quotes per population, other vendors, PolyAn's annotations). They are test fixtures and are not read by the database.

## Additional document set

- Add a folder under `PANDA_DATA/documents/` and a second `data_sources` entry in `chainlit_tool/panda.yaml` with its own `docling_json_dir`. The chat converts and indexes it on the next start.
- Product data for the new set requires a product line, see [Adding a product line](#adding-a-product-line).

## Additional tool

- One Python file in `chainlit_tool/`. A handler decorated with `register_tool("<name>", build_schema=...)` receives the model's arguments and a `ToolContext` and returns a `ToolResult`. Types are documented in the template's `tools/base.py`; `chainlit_tool/panda_db.py` is a complete example.
- Add the name to `tools.enabled` in `panda.yaml`. The template loads every `.py` in the mounted `extra_tools/` folder at start.
- Open the database with `mode=ro`; the mount is read-only.

## Reuse for another corpus

Domain-independent: the template, the Compose override pattern, `metadata.py`, `docling_io.py`, `catalog.py`, `extract.py`, `llm_extract.py`, `review.py`, `review_app.py`, the label format and `compare.py`. The product knowledge lives in the definition file and the CSV.

Shaped for beads and kept for them: the `diameter` kind with the size widget in the review app, and the keys `family` and `is_3d` of `variant_prefix`. Slides and plates split 2D/3D from the surface with `pattern` instead.
