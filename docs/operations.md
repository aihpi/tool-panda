# Running PANDA

The routine, what to back up, what never to do, moving to another machine, the models, and catalogue updates. Commands without a folder run in `tool-panda/`; template commands run in `pilotproject-rag-template/apps/chainlit/`.

## Routine

1. Copy the PDF into `documents/<line>_literature/` of the data folder, for example `documents/slides_literature/`; brochures and flyers go into `documents/brochures/`. Use a file name without spaces, for example `<FirstAuthor>_<Year>_<Journal>.pdf`: the name without `.pdf` (the stem) identifies the paper in every later step.
2. Wait for the conversion. The running chat converts and indexes the PDF on its own, within seconds on Linux and macOS and within a few minutes on Windows. Progress: `docker compose logs -f ingest` in the template.
3. `make update`: metadata, the readings of the rules and the model, the database.
4. Review the paper in `make review-app`, see [Review](review.md).
5. `make update` again: the database uses the reviewed reading, and the chat shows `source = human`.

Brochures need steps 1 and 2 only; they are in the full-text search, not in the database. The chat reads the database on every question; it needs a restart (`make down`, `make up` in the template) only after a product line was added.

Removing a paper: delete its PDF and its converted JSON in `docling/<line>_literature/`, then `make update`. A reviewed file in `human_extracted/` stays and appears in the backlog; move it out of the folder.

## Data folder and backups

| Path in the data folder | Written by | Rebuilt by | Back up |
|---|---|---|---|
| `documents/` | you | nothing | yes |
| `product_literature/<line>/human_extracted/` | the review app or a text editor | nothing: the reviews exist only here | yes, always |
| `product_literature/<line>/<catalogue CSV>` | PolyAn's catalogue export | a new export | yes |
| `product_literature/<line>/catalogue.yaml` | `make check`, copied from `catalogues/` | `make check`, unless changed on purpose | if changed on purpose |
| `product_literature/<line>/build/metadata/` | `make update` (Crossref, DataCite) | `make update`; manual DOI corrections are lost | yes |
| `product_literature/<line>/build/llm_extracted/` | `make update` (language model) | `make update`, one model call per paper | yes, saves the model calls |
| `product_literature/<line>/build/extracted/` | `make update` (rules) | every `make update` | no |
| `product_literature/product_literature.db` | `make update` | `make update`, in seconds | no |
| `docling/` | the chat | converting again, about 30 seconds per paper | recommended |

Outside the data folder, in Docker volumes of the template:

| Volume | Holds | Rebuilt by |
|---|---|---|
| `qdrant_data` | the search index | indexing again from `docling/`, about 35 seconds per paper with the `semantic` chunking |
| `postgres_data` | chat history and saved settings, such as an edited system prompt | nothing |

## Never

- `make reingest` in the template without a reason: it drops the search index and indexes every document again.
- `docker compose down -v`: it deletes both volumes, the search index and the chat history. `make down` keeps them.
- Editing or deleting files in `build/` by hand, except a DOI correction in `build/metadata/` ([Troubleshooting](troubleshooting.md#metadata)). Editing the database: `make update` rebuilds it from the files.
- Copying `catalogues/<line>.yaml` over a definition in the data folder that was changed on purpose: `make check` reports both as `differs`.
- Correcting data in `tests/labels/`: these are test fixtures, the database does not read them.
- Committing an `.env` file or anything from the data folder.

## Moving to another machine

1. Install the template and tool-panda as in the [Quickstart](quickstart.md), steps 1, 2, 4 and 5.
2. Copy the whole data folder, including every `build/` and `human_extracted/` folder. Without `build/`, `make update` calls the model again for every paper.
3. Set `PANDA_DATA` to the new path in both `.env` files: `tool-panda/.env` and the template's `apps/chainlit/.env`.
4. `make check`.
5. `make up` in the template. The converted papers are reused; the search index is built again, about 35 seconds per paper.
6. `make update`. Nothing new is read; the database is rebuilt.

## Models and settings

| What | Where | Note |
|---|---|---|
| Chat model and fallback | `chainlit_tool/panda.yaml`, `models.chat_model` and `models.fallback_chat_model` | Served by the gateway in the template's `.env` (`LITELLM_BASE_URL`); the fallback answers when the chat model fails, so both must exist on the gateway. |
| Embedding model | `panda.yaml`, `models.embed_model` | A different model needs a new search index: `make reingest` in the template. |
| Answer rating | `panda.yaml`, `evaluation` | One extra model call per answer for the "Relevanz" badge; `enabled: false` turns it off. |
| Extraction model | `tool-panda/.env`, `PAPER_EXTRACTION_MODEL` and gateway | Read by `make update`; see [Extending](extending.md#extraction-model). |
| Tool descriptions and system prompt | `panda.yaml`, `tools.descriptions`; `chainlit_tool/system_prompt.md` | The only copies; the chat reads them at start, so restart it after a change. |

## A new catalogue export

1. Replace the CSV in `product_literature/<line>/` under the same file name, or name the new file in `catalog:` of that line's `catalogue.yaml`. A line whose CSV is missing is left out of the database.
2. `make check`, then `make update`. A definition that no longer fits the CSV stops the build and names the attribute.
3. New values need nothing else. Wordings that papers use instead of the catalogue spelling go into the definition's synonyms, see [Extending](extending.md#new-dye-surface-or-size).

## Checks and logs

| Command | Where | Shows |
|---|---|---|
| `make check` | tool-panda | The data folder: what is there, what is missing, definitions that differ from `catalogues/`, the review backlog |
| `make check` | template | The template's setup, including the search index |
| `make logs` | template | The chat's log |
| `docker compose logs -f ingest` | template | Conversion and indexing |
| `make review` | tool-panda | The papers that still need a review |
