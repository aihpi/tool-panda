# tool-panda

The product literature tool of PANDA, the PolyAn Document Assistant.

PANDA is a chat assistant for PolyAn GmbH built on the [Modular RAG Template](https://github.com/aihpi/pilotproject-rag-template). This repository adds a database of the scientific publications that used PolyAn products, recording for every publication which products of each product line (beads, slides, plates) were used, and four database tools (`find_papers`, `describe_paper`, `count_papers`, `lookup_product`) through which the chat queries it, across all product lines.

Pilot project of PolyAn GmbH and the AI Service Centre Berlin-Brandenburg (HPI), under the MIT license (see [LICENSE](LICENSE)).

## First steps

- New installation: [docs/quickstart.md](docs/quickstart.md), from cloning to the first answer in the chat.
- Daily use: [Adding a paper](#adding-a-paper) and [Reviewing a paper](#reviewing-a-paper) below; the review in detail: [docs/review.md](docs/review.md).
- Using the chat: [docs/chat.md](docs/chat.md), what the tools answer and how to read a result.
- Running it: [docs/operations.md](docs/operations.md), the routine, backups, what never to do, moving, models.
- Something does not work: [docs/troubleshooting.md](docs/troubleshooting.md).
- How the parts fit together and how to change them: [docs/how-it-works.md](docs/how-it-works.md), [docs/extending.md](docs/extending.md).

## The three parts

```
<parent>/
  pilotproject-rag-template/   the chat, generic, unchanged
  tool-panda/                  this repo: the tool, its pipeline and its configuration
<anywhere>/panda-data/         the data folder, PANDA_DATA points here
  documents/<source>/          one folder per document set of the chat, declared in chainlit_tool/panda.yaml
    <line>_literature/         the papers of a product line, e.g. beads_literature/; this pipeline reads them
  docling/<source>/            the converted documents, written by the running chat
  product_literature/          product_literature.db (output), one folder per product line
    <line>/                    definition and product catalog (input), build/ (cache),
                               human_extracted/ (reviewed papers, one JSON each)
```

## Adding a paper

Once: Python 3.12 and [uv](https://docs.astral.sh/uv/), then `make setup` in this folder and a `.env` with `PANDA_DATA` (copy `.env.example`).

1. Copy the PDF into `documents/<line>_literature/`, e.g. `documents/beads_literature/`. The running chat converts and indexes it within one to two minutes.
2. Run `make update` in this folder. It reads the converted paper, fetches its metadata, extracts the product mentions and loads them into `product_literature/product_literature.db`.

To remove a paper, delete its PDF and its converted JSON, then run `make update`.

```bash
make check                  # report the data folder: what is there, what is missing
make update                 # bring the database up to date with the PDFs and the reviews
make review-app             # review in the browser: one tab per product line, the backlog, then the PDF next to the extracted products
make review                 # without the app: list the papers that still need a review
make review STEM="<stem>"   # without the app: write product_literature/<line>/human_extracted/<stem>.json to edit by hand
make test
```

Without `make` (Windows), type the command a target runs, from this folder; `make` prints it, and `make help` lists the targets: `uv run --env-file .env python -m panda_db.check`, `... panda_db.run_pipeline`, `... panda_db.review_app`, `... panda_db.review`, `... panda_db.review "<stem>"`, `uv run --env-file .env pytest -q`. The `--env-file .env` part is what reads the settings; without it the pipeline stops with `PANDA_DATA is not set`.

## Reviewing a paper

The extractors propose which PolyAn products a paper used; a person confirms or corrects that, paper by paper. `make review-app` opens the review in the browser: one tab per product line, the papers that still need a look, most urgent first, and for each paper the PDF next to the proposals. Correct them there, mark the paper reviewed, and run `make update` when done. From then on the database uses the reviewed reading of that paper and the chat reports its results as confirmed by PolyAn. The steps, what the fields mean, and the text-editor fallback are in [docs/review.md](docs/review.md).

## Testing PANDA

- Ask a product question, for example which papers use a certain bead size, 3D-Epoxy slides or NHS plates.
- Add a paper as described above and ask about it; run `make update` and ask again for the database side.
- Review it in `make review-app`, run `make update`, ask again: the tool step now shows `source = human`.
- Remove it again and confirm it is gone.

## What is where

| Path | Content |
|---|---|
| `panda_db/` | Pipeline: metadata, extract (rules), llm_extract, review, review_app, compare, db, check |
| `chainlit_tool/` | the four database tools in `panda_db.py` and `panda.yaml`, the RAG configuration the chat runs with |
| `docker-compose.panda.yml` | Compose override that connects this repository to the template |
| `tests/labels/<line>/` | Reference reading per paper, one JSON each, written by a language model and checked in part by PolyAn. Test fixtures only. See its README. |
| `tests/extraction_comparison.md` | Scorecard of both extractors against the labels, regenerated by `panda_db.compare`; its first lines name the model it was measured with |
| `catalogues/` | The catalogue definitions `beads.yaml`, `slides.yaml`, `plates.yaml`; `make check` places them in the data folder, and a line counts once its product CSV is next to its definition. See [extraction](docs/extraction.md). |
| `docs/` | [Quickstart](docs/quickstart.md), [review](docs/review.md), [how it works](docs/how-it-works.md), [extraction](docs/extraction.md), [troubleshooting](docs/troubleshooting.md), [extending](docs/extending.md) |
