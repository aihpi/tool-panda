# Quickstart: connecting tool-panda to the RAG template

## The connection

The chat application (rag-template) is not connected to tool-panda by default. The connection is two lines in one file, `pilotproject-rag-template/apps/chainlit/.env`:

```
COMPOSE_FILE=docker-compose.yml:../../../tool-panda/docker-compose.panda.yml
PANDA_DATA=/absolute/path/to/panda-data
```

- `COMPOSE_FILE` makes every `docker compose` and `make` command in `apps/chainlit/` load tool-panda's override `docker-compose.panda.yml` on top of the template's Compose file. The override mounts the data folder and `chainlit_tool/` into the containers and sets `RAG_CONFIG=extra_tools/panda.yaml`, so the app starts with tool-panda's configuration and tool.
- `PANDA_DATA` is the data folder the override mounts. Without it Compose stops with `set PANDA_DATA in apps/chainlit/.env`.

No other file in the template checkout is modified. tool-panda's own `.env` is separate: it configures the pipeline and is never read by Docker.

The steps below set everything up step by step.

## Prerequisites

- Docker with Compose (Docker Desktop on macOS and Windows).
- Git.
- Access to the LiteLLM gateway (URL and key), the same values the template uses.
- For the pipeline (`make check`, `make update`, the review app): Python 3.12 and [uv](https://docs.astral.sh/uv/). Running the chat needs neither.
- `make` is available on Linux and macOS. On Windows, run the command shown next to each `make` target.

## 1. Install the template

```bash
git clone https://github.com/aihpi/pilotproject-rag-template.git
cd pilotproject-rag-template/apps/chainlit
cp .env.example .env
```

Fill in `.env` as the template's README describes: `LITELLM_BASE_URL`, `LITELLM_API_KEY`, `CHAINLIT_AUTH_SECRET`, `CHAINLIT_AUTH_USERNAME`, `CHAINLIT_AUTH_PASSWORD`. Start once with the example configuration (`make up`, or `docker compose up -d --build`) and confirm that <http://localhost:8000> answers. Stop it with `make down`.

## 2. Clone tool-panda next to the template

```bash
cd ../../..          # the folder that contains pilotproject-rag-template/
git clone https://github.com/aihpi/tool-panda.git
```

Result:

```
<parent>/
  pilotproject-rag-template/
  tool-panda/
```

The relative path `../../../tool-panda/` in step 4 assumes this layout. Any other location works if that path is adjusted.

## 3. Create the data folder

Any location, for example `/home/<name>/panda-data` or `C:/Users/<name>/panda-data`. Layout:

```
panda-data/
  documents/beads_literature/                          PDFs, one per paper; likewise slides_literature/, plates_literature/
  docling/                                             empty; the chat fills it
  product_literature/beads/PolyAn_Katalog_Bead-Produkte.csv
  product_literature/slides/PolyAn_Katalog_Slide-Produkte.csv
  product_literature/plates/PolyAn_Katalog_Microplate-Produkte.csv
```

`make check` in step 5 verifies it and creates missing folders. It places the catalogue definitions `product_literature/<line>/catalogue.yaml` from the repository's `catalogues/<line>.yaml` (beads, slides, plates). A product line counts once its product CSV from PolyAn is next to the definition (for beads `PolyAn_Katalog_Bead-Produkte.csv`); until then `make check` names the CSV and `make update` leaves the line out. A data folder that still has `bead_db/` from before product lines is moved once, see [Moving from `bead_db/`](extending.md#moving-from-bead_db).

## 4. Configure the template

File: `pilotproject-rag-template/apps/chainlit/.env`. Add two lines:

Linux and macOS:

```
COMPOSE_FILE=docker-compose.yml:../../../tool-panda/docker-compose.panda.yml
PANDA_DATA=/home/<name>/panda-data
```

Windows:

```
COMPOSE_FILE=docker-compose.yml;../../../tool-panda/docker-compose.panda.yml
PANDA_DATA=C:/Users/<name>/panda-data
```

- `COMPOSE_FILE` makes every `docker compose` and `make` command in `apps/chainlit/` load the template's Compose file and this repository's override. The separator is `:` on Linux and macOS, `;` on Windows. The path is relative to `apps/chainlit/`.
- `PANDA_DATA` is the absolute path to the data folder. Forward slashes work on all systems.
- `RAG_CONFIG` in this `.env` is ignored: the override sets `RAG_CONFIG=extra_tools/panda.yaml` for both services.
- If a port is taken (message `port is already allocated`), set `APP_PORT`, `QDRANT_PORT` or `POSTGRES_PORT` in the same file.

Check the result:

```bash
docker compose config
```

The output must show, for the services `chainlit` and `ingest`, the mounts `/panda-data` (read-only), `/panda-data/docling` (read-write) and `/app/extra_tools`, and the environment `RAG_CONFIG=extra_tools/panda.yaml`. Without `PANDA_DATA` the command stops with `set PANDA_DATA in apps/chainlit/.env`.

### Documents on a Windows share

If the PDFs live on a Windows file server instead of a local folder, the template can mount that share straight onto PANDA's documents path. `PANDA_DATA` itself stays on local disk: `docling/` and `product_literature/` are written to, and a read-only share cannot hold them.

Four more lines in the same `.env`, and the template's SMB override added to `COMPOSE_FILE`:

```
COMPOSE_FILE=docker-compose.yml:docker-compose.smb.yml:../../../tool-panda/docker-compose.panda.yml
SMB_SHARE=//fileserver/documents
SMB_USER=rag-reader
SMB_PASSWORD='...'
SMB_MOUNT_TARGET=/panda-data/documents/beads_literature
```

- `SMB_MOUNT_TARGET` moves the mount off the template's default `/data/documents`, which `panda.yaml` never reads, onto the path it does read. Without it the share is mounted and nothing is indexed from it, with no error.
- `documents/beads_literature/` has to exist under `PANDA_DATA` before the first start. Docker cannot create a mount point inside the read-only `/panda-data`, and the container then refuses to start, naming the path. `make check` creates the folder.
- Several document sets on one share: give the share one folder per set (`beads_literature/`, `slides_literature/`, `plates_literature/`, `brochures/`) and set `SMB_MOUNT_TARGET=/panda-data/documents`.
- **PDFs in subfolders of the share are not found.** `panda.yaml` uses `glob: "*.pdf"`, which does not descend. Change it to `**/*.pdf` if the share is organised in folders.
- The share is mounted read-only, so papers are added on the server as before. `make update` still runs locally against `product_literature/`.

Setting the share up on the Windows side, meaning the read-only account, both permission layers and the firewall, is the template's [Documents on a Windows share (SMB)](https://aihpi.github.io/pilotproject-rag-template/adding-data/#documents-on-a-windows-share-smb).

Same check as above; `docker compose config` must now show the share mounted at `/panda-data/documents/beads_literature`.

## 5. Configure tool-panda

File: `tool-panda/.env`, created from the example:

```bash
cd tool-panda
cp .env.example .env
```

Required: the same path as in step 4, and UTF-8 for Python's file and console output (needed on Windows, harmless elsewhere):

```
PANDA_DATA=/home/<name>/panda-data
PYTHONUTF8=1
```

Optional, the gateway and model for the LLM extraction step. Left empty, `make update` skips that step and loads rule-based mentions only. Example values; any LiteLLM-compatible gateway and any model it serves can be entered:

```
PAPER_EXTRACTION_BASE_URL=https://<gateway>/         # gateway URL
PAPER_EXTRACTION_API_KEY=your-key                    # key for that gateway
PAPER_EXTRACTION_MODEL=gemma-4-31b                   # any model name the gateway serves
```

When these are empty, the step falls back to `LITELLM_BASE_URL`, `LITELLM_API_KEY` and `CHAT_MODEL` if they are set in the environment.

Install and verify:

```bash
make setup      # uv sync
make check      # uv run --env-file .env python -m panda_db.check
```

`make check` prints one line per expected path and creates missing subfolders. The data folder itself must exist.

## 6. Start the chat

In `pilotproject-rag-template/apps/chainlit/`:

```bash
make up         # docker compose up -d --build
```

The first start converts every PDF (about 30 seconds per paper) and indexes it (about 35 seconds per paper with the `semantic` chunking). `make up` returns when indexing is complete. Progress:

```bash
docker compose logs -f ingest
```

Then open <http://localhost:8000>. The starter questions come from `chainlit_tool/panda.yaml`; "Which papers used 3D-Epoxy slides?" calls `find_papers`, "Which PolyAn products did Warmt et al. (2021) use?" `describe_paper`, "How many papers per year used PolyAn slides?" `count_papers`, "What is the PolyAn product 104 00 201?" `lookup_product`; the fifth combines `find_papers` with the full-text search `rag_retrieve`.

## 7. Build the database

In `tool-panda/`, after the conversion in step 6 has finished:

```bash
make update     # uv run --env-file .env python -m panda_db.run_pipeline
```

Creates `panda-data/product_literature/product_literature.db`. The chat tool reads it on the next question. After the very first build, restart the chat once (`make down`, `make up`): the `line` choices of the tools are read from the folders next to the database when the chat starts.

## Checking the installation

- Ask a product question, for example which papers use a certain bead size, 3D-Epoxy slides or NHS plates.
- Add a paper ([Running PANDA](operations.md#routine)) and ask about it; run `make update` and ask again for the database side.
- Review it in `make review-app`, run `make update`, ask again: the tool step now shows `source = human`.
- Remove it again and confirm it is gone.

## Files involved

| File | Repository | Role |
|---|---|---|
| `apps/chainlit/.env` | template | `COMPOSE_FILE` and `PANDA_DATA`, the only edit in the template checkout |
| `docker-compose.panda.yml` | tool-panda | Compose override: mounts the data folder and `chainlit_tool/`, sets `RAG_CONFIG` and `PANDA_DB_PATH` |
| `chainlit_tool/panda.yaml` | tool-panda | RAG configuration the chat runs with: data source, chunking, enabled tools, starter questions |
| `chainlit_tool/panda_db.py` | tool-panda | The four database tools, loaded by the template from `/app/extra_tools/` |
| `.env` | tool-panda | `PANDA_DATA` and gateway settings for the pipeline |
| `panda_db/config.py` | tool-panda | Derives every pipeline path from `PANDA_DATA` |

## Updating

- Template: `git pull` in `pilotproject-rag-template/`, then `make up` in `apps/chainlit/`. The two `.env` lines are untouched by a pull.
- tool-panda, in `tool-panda/`:
  1. `git pull`, and `make setup` if `pyproject.toml` changed.
  2. `make check`. It names every definition in `product_literature/<line>/` that `differs` from `catalogues/<line>.yaml`; copy each of them over, unless the difference is a deliberate local change.
  3. `make update`. The database takes the definitions from the copies in the data folder.
  4. `make down` and `make up` in the template (the tool folder is mounted, so a restart is enough).
