# Every target runs the exact command a Windows user without make types:
# `uv run --env-file .env ...`. make prints that line before running it, so
# the two forms never differ. .env is read by uv only.

.PHONY: help setup check update db review review-app test

help:
	@echo "  make setup        # install into .venv with uv"
	@echo "  make check        # report the data folder: what is there, what is missing"
	@echo "  make update       # bring the database up to date with the PDFs of every product line"
	@echo "  make db           # only the last step: rebuild the database from the extraction output and the reviews"
	@echo "  make review       # list the papers that still need a review, by priority"
	@echo "  make review STEM=\"<stem>\"   # write product_literature/<line>/human_extracted/<stem>.json to edit"
	@echo "  make review-app   # the same review in the browser: PDF next to the populations, saves the same file"
	@echo "  make test         # run the test suite"
	@echo "  Without make: run the uv command a target prints, from this folder."

setup:
	uv sync

check:
	uv run --env-file .env python -m panda_db.check

update:
	uv run --env-file .env python -m panda_db.run_pipeline

db:
	uv run --env-file .env python -m panda_db.db

review:
	uv run --env-file .env python -m panda_db.review "$(STEM)"

review-app:
	uv run --env-file .env python -m panda_db.review_app

test:
	uv run --env-file .env pytest -q
