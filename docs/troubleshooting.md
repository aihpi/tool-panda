# Troubleshooting

Paths such as `product_literature/product_literature.db` are relative to the data folder `PANDA_DATA`, see [How it works](how-it-works.md).

`make check` (without `make`: `uv run --env-file .env python -m panda_db.check`) prints the state of the data folder and creates missing subfolders.

## Setup

| Message or symptom | Cause | Fix |
|---|---|---|
| Share is mounted, the chat finds nothing | `SMB_MOUNT_TARGET` not set, or the PDFs sit in subfolders | Set `SMB_MOUNT_TARGET=/panda-data/documents/beads_literature`; for subfolders change `glob` in `panda.yaml` to `**/*.pdf`. |
| `PANDA_DATA is not set` | The command did not read `.env`: `uv run` without `--env-file .env`, run from another folder, or the file is not named exactly `.env` (Windows may save `.env.txt`) | Run from `tool-panda/` with `uv run --env-file .env ...`, the line `make` prints. `dir /a` or `ls -la` shows the file's exact name. |
| `UnicodeEncodeError: 'charmap' codec can't encode character` (Windows) | `.env` from before September 2026 without `PYTHONUTF8=1` | Add `PYTHONUTF8=1` to `.env` and rerun `make update`; completed steps are skipped. |
| `set PANDA_DATA in apps/chainlit/.env` | Template `.env` lacks `PANDA_DATA` or `COMPOSE_FILE` | Add both lines. `docker compose config` in `apps/chainlit/` shows the resolved mounts. On Windows check for CRLF line endings. |
| `Bind for 0.0.0.0:6333 failed: port is already allocated` | Port in use by another program | Set `QDRANT_PORT`, `APP_PORT` or `POSTGRES_PORT` in the template `.env`. |
| `make up` does not return | Waits for the first indexing to finish | Expected. `docker compose logs -f ingest` shows progress. |

## Conversion

| Message or symptom | Cause | Fix |
|---|---|---|
| `N PDF(s) not converted yet` | The chat has not run since the PDF was added | Start the chat or run `docker compose run --rm ingest` in the template. Wait for `converted <file>` in the log. Rerun `make update`. |
| `WARNING <file>.json: only N characters of text, a scan?` | PDF without text layer | Convert that file with OCR inside the chat container (in the template's `apps/chainlit/`): `docker compose exec chainlit docling --to json --ocr --image-export-mode placeholder --output /panda-data/docling/beads_literature /panda-data/documents/beads_literature/<file>.pdf`. The first use downloads the OCR models (about 20 MB). The resulting file has no `.stamp` and is not reconverted by the chat. Rerun `make update`. |
| `WARNING <file>.json: not readable as JSON` | Corrupt or incomplete file | Delete it. The chat converts the paper again. |
| Old text after a Docling upgrade | Converted file has no `.stamp` | Delete the file. Files with a stamp are reconverted automatically. |
| Ingest container exits with code 137 | Out of memory | Increase Docker memory (Docker Desktop: Settings, Resources). |
| Files in `docling/` owned by root (Linux) | Container writes as root | `sudo rm`, or `docker compose exec chainlit rm /panda-data/docling/beads_literature/<file>.json`. |

## Metadata

| Message or symptom | Cause | Fix |
|---|---|---|
| `no DOI found, keyed as local:<stem>` | No DOI in PDF metadata or first two pages; title search failed | Add `doi` to `build/metadata/<stem>.json` and run `make update`. |
| HTTP 429 or the metadata step raises | Crossref rate limit | Wait and rerun `make update`. Completed papers are skipped. |
| Wrong paper matched | Title search accepted a wrong record | Correct `build/metadata/<stem>.json`, run `make update`; the database is rebuilt from the files. |

## Extraction and database

| Message or symptom | Cause | Fix |
|---|---|---|
| `<attribute>: synonym value(s) not in column ...`, `column ... is not in`, `unknown kind`, `needs a column`, `pattern does not compile` | `product_literature/<line>/catalogue.yaml` does not fit the CSV | Fix the named attribute in the definition; values are spelled as in the CSV column. `uv run --env-file .env python -m panda_db.catalog` shows what loads. |
| `WARNING: the answer carried no record_populations call and no JSON` | The model returned prose, or a tool call under another name and no JSON | Nothing recorded for that paper, an empty file is written. Delete `build/llm_extracted/<stem>.json`, try `PAPER_EXTRACTION_JSON_SCHEMA=1` or another model, run `make update`. |
| `WARNING <stem>: the answer was cut off at N tokens` | The paper has more populations than fit the answer cap | The file is not written, so the next run retries. Raise `PAPER_EXTRACTION_MAX_TOKENS` in `.env` and run `make update`. |
| LLM step prints `skipped` | No model named, or no gateway configured; the message says which | Set `PAPER_EXTRACTION_BASE_URL`, `PAPER_EXTRACTION_API_KEY`, `PAPER_EXTRACTION_MODEL` in `.env` (or the template's `LITELLM_*` and `CHAT_MODEL` values). Rerun `make update`. |
| `SKIP <stem>: no metadata file` | Metadata step failed for this paper | See Metadata. Rerun `make update`. |
| `incompatible with SDK schema version` | `docling-core` older than the template's Docling | `uv lock --upgrade-package docling-core`, then `uv sync`. |
| Mention wrong or missing | Extractor output | Review the paper in `make review-app`, then `make update` (see [Review](review.md)). To improve the extractors instead, see [Extending](extending.md). |
| Catalogue changes not visible in the chat | The tools read the definitions from the database, which `make update` builds from the copies in `product_literature/<line>/` | Run `make check`, copy each definition it reports as `differs` from `catalogues/`, then `make update`. A new product line also needs a chat restart (`make down`, `make up`): the `line` choices are read when the chat starts. |
| `WARNING <stem>.json: not valid JSON` or `population N needs an integer 'page' and a non-empty 'quote'` | Hand-edited human file has a syntax or shape error | Fix the file at the position named. Until then the machine reading is used. |
| Reviewed paper still shows `source = model` | `reviewed_by` in the human file is empty | Fill it in, `make update`. |
| `human file without a converted paper of that name` | Filename in `human_extracted/` differs from the PDF's stem | Rename the file to the exact stem, as `make review` prints it. |

## Review app

| Message or symptom | Cause | Fix |
|---|---|---|
| `Address already in use` | Another program, or a second copy of the app, holds port 8765 | `uv run --env-file .env python -m panda_db.review_app --port 8766`, or stop the other copy. |
| `request did not come from the review app's own page` | The page was opened under another host name, or a different site tried to call the app | Open exactly the address the terminal prints (`http://127.0.0.1:8765/`). |
| A paper does not open; the header names its file and a reason | The file in `human_extracted/` fails the check | Fix it in a text editor as the message says, reload the page. Until then the machine reading is used. |
| The PDF pane stays empty | No PDF with that stem in `documents/<line>_literature/` | Check the file is there; the text pane and the cards work without it. |
| Browser does not open by itself | No default browser reachable from the terminal | Open the printed address by hand. |

## Chat and tool

| Message or symptom | Cause | Fix |
|---|---|---|
| Tool reports `PANDA_DB_PATH` error or cannot open the database | `product_literature/product_literature.db` does not exist | Run `make update`, then restart the chat once. |
| Tool reports `the database is older than the tool` | The database was built before the tool's tables existed | Run `make update`. |
| Tool reports `the product definitions predate the tool` | The data folder's definitions have no `line_words`; `make check` copies a definition only when it is missing | Run `make check`, copy each definition it reports as `differs` from `catalogues/` unless the difference is a deliberate local change, then `make update`. |
| `make check` or `make update` stops with `found bead_db/` | Data folder from before product lines | Move it once, see [Moving from `bead_db/`](extending.md#moving-from-bead_db). |
| Tool returns nothing for a known paper | No mention in the database, or wrong catalogue value | Query directly: `sqlite3 product_literature/product_literature.db "SELECT p.title, m.product_line, v.attribute, v.catalog, m.source FROM mention m JOIN paper p ON p.id = m.paper_id LEFT JOIN mention_value v ON v.mention_id = m.id WHERE p.title LIKE '%<word>%'"`. Then see Extraction. |
| Chat answers without calling the tool | Model decision | Check `find_papers`, `describe_paper`, `count_papers` and `lookup_product` are listed in `tools.enabled` in `panda.yaml`. Ask more specifically. |
| New PDF not noticed (Windows) | No file-change events from `C:` | The periodic re-check picks it up within a few minutes. |
