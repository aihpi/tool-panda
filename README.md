# tool-panda

The product literature tool of PANDA, the PolyAn Document Assistant.

PANDA is a chat assistant for PolyAn GmbH built on the [Modular RAG Template](https://github.com/aihpi/pilotproject-rag-template). This repository adds a database of the scientific papers that used PolyAn products (beads, slides, plates), the pipeline that builds it from the papers, a review app for checking what the pipeline read, and four database tools the chat queries it with.

Pilot project of PolyAn GmbH and the AI Service Centre Berlin-Brandenburg (HPI), under the MIT license (see [LICENSE](LICENSE)).

![PANDA chat](docs/images/screenshot_panda_chat.png)

## Documentation

| Task | Page |
|---|---|
| Use the chat: what the tools answer, how to read a result | [Using the chat](docs/chat.md) |
| Install PANDA | [Quickstart](docs/quickstart.md) |
| Add papers, back up, move, change models | [Running PANDA](docs/operations.md) |
| Check what the pipeline read in a paper | [Review](docs/review.md) |
| Fix an error | [Troubleshooting](docs/troubleshooting.md) |
| Understand or change the pipeline and the tools | [How it works](docs/how-it-works.md), [Extraction](docs/extraction.md), [Extending](docs/extending.md) |

## The parts

tool-panda does not change the template's code; it replaces the template's configuration. Connected, the chat runs entirely on the configuration, system prompt and tools from `chainlit_tool/` in this repository.

```mermaid
flowchart LR
    subgraph data["Data folder (PANDA_DATA)"]
        docs[documents/: PDFs]
        docling[docling/: converted papers]
        lit[product_literature/: catalogues, readings, reviews, database]
    end
    subgraph tool["tool-panda"]
        update[make update: the pipeline]
        app[make review-app, port 8765]
        override[docker-compose.panda.yml]
        config[chainlit_tool/panda.yaml: chat configuration]
        prompt[chainlit_tool/system_prompt.md: system prompt]
        tools[chainlit_tool/panda_db.py: database tools]
    end
    subgraph template["pilotproject-rag-template, in Docker"]
        env[apps/chainlit/.env: COMPOSE_FILE, PANDA_DATA, gateway, models]
        ingest[ingest: converts into docling/ and indexes]
        index[(search index)]
        chat[chat, port 8000]
    end
    gateway[LLM gateway]
    lit ~~~ override
    lit ~~~ prompt
    lit ~~~ tools
    config ~~~ env
    config ~~~ ingest
    docs --> ingest
    docling --> update
    lit <--> update
    lit <--> app
    lit --> chat
    override ---|COMPOSE_FILE| env
    override -->|RAG_CONFIG| config
    override -->|mounts as /app/extra_tools| chat
    config --> chat
    prompt --> chat
    tools --> chat
    ingest --> index
    index --> chat
    chat --> gateway
    update --> gateway
```

Where PANDA is configured:

| File | Repository | Sets | In place of |
|---|---|---|---|
| `chainlit_tool/panda.yaml` | tool-panda | The chat's whole configuration: data sources, chunking, models, retrieval, enabled tools and their descriptions, profiles, starter questions, answer rating | the template's `config/default.yaml` |
| `chainlit_tool/system_prompt.md` | tool-panda | The system prompt (`prompt.system_prompt_path`, `auto_generate: false`) | the prompt the template generates from the documents |
| `chainlit_tool/panda_db.py` | tool-panda | The four database tools, loaded next to the template's own tools | nothing; the template's tools stay |
| `docker-compose.panda.yml` | tool-panda | Mounts the data folder and `chainlit_tool/` as `/app/extra_tools/`; sets `RAG_CONFIG=extra_tools/panda.yaml` and `PANDA_DB_PATH` | nothing; it is loaded on top of the template's Compose file |
| `apps/chainlit/.env` | template checkout, not committed | `COMPOSE_FILE` and `PANDA_DATA`, the only change in the template checkout; gateway and keys; model names (`CHAT_MODEL`, `FALLBACK_CHAT_MODEL`, `EMBED_MODEL`, `EVALUATION_JUDGE_MODEL`) that override `panda.yaml` | |
| `tool-panda/.env` | tool-panda, not committed | `PANDA_DATA` and the model for `make update`; never read by Docker | |

- The template runs the chat in Docker: it converts and indexes every PDF in `documents/` and answers questions. It contains no PolyAn code.
- tool-panda builds the database from the converted papers (`make update`) and holds the review app.
- The data folder sits outside both repositories; `PANDA_DATA` points to it. Its layout: [How it works](docs/how-it-works.md#components). Setting up the connection: [Quickstart](docs/quickstart.md).

## Commands

Every target runs the command in the second column; without `make` (Windows), type that command in this folder.

| Target | Command | Does |
|---|---|---|
| `make setup` | `uv sync` | installs into `.venv` |
| `make check` | `uv run --env-file .env python -m panda_db.check` | reports the data folder: what is there, what is missing |
| `make update` | `uv run --env-file .env python -m panda_db.run_pipeline` | brings the database up to date with the PDFs and the reviews |
| `make review-app` | `uv run --env-file .env python -m panda_db.review_app` | the review in the browser |
| `make review` | `uv run --env-file .env python -m panda_db.review` | lists the papers that still need a review |
| `make review STEM="<stem>"` | `uv run --env-file .env python -m panda_db.review "<stem>"` | writes a review file for one paper to edit by hand |
| `make test` | `uv run --env-file .env pytest -q` | runs the tests |

`--env-file .env` reads the settings; without it the pipeline stops with `PANDA_DATA is not set`. The single pipeline steps: [Extending](docs/extending.md#pipeline-commands).

![PANDA review app](docs/images/screenshot_panda_review.png)

## What is where

| Path | Content |
|---|---|
| `panda_db/` | The pipeline: metadata, rules, model, review, review app, database, check |
| `chainlit_tool/` | The four database tools (`panda_db.py`), the chat's configuration (`panda.yaml`) and system prompt |
| `catalogues/` | The definitions `beads.yaml`, `slides.yaml`, `plates.yaml`; `make check` places them in the data folder |
| `docker-compose.panda.yml` | The Compose override that connects this repository to the template |
| `tests/labels/<line>/` | Reference readings per paper, written by a language model and checked in part by PolyAn; test fixtures only |
| `tests/extraction_comparison.md` | Scorecard of both extractors against the labels; its first lines name the model it was measured with |
| `docs/` | The pages above |

## Terms

| Term | Meaning |
|---|---|
| product line | beads, slides or plates; one folder `product_literature/<line>/` each |
| catalogue | PolyAn's product list of a line, a CSV export |
| definition | `catalogue.yaml` of a line: which CSV, which properties, the wordings papers use for them |
| stem | the PDF's file name without `.pdf`; it names the paper in every folder |
| extractor | what reads a paper: the rules (`extract`) or a language model (`llm_extract`) |
| reading | what an extractor or a reviewer recorded for one paper, one JSON file |
| review | a person's checked reading in `human_extracted/`; it takes precedence over the extractors |
| mention | one use of a PolyAn product in one paper, a row in the database |
| population | a mention of beads: one set of beads with its size, dye and surface |
| tool step | the collapsible block above a chat answer: the tool's arguments and its table |
| tier | how directly a paper shows the use of the asked products, see [Using the chat](docs/chat.md#tiers) |
