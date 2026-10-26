"""Report the data folder: what is there, what is missing, how much of it.

    uv run python -m panda_db.check        (make check)

Missing subfolders are created, an empty folder is harmless; a missing data folder is an error. Missing files are
named with where they come from. Paste the output when reporting a problem.
"""

import os
import shutil

from panda_db import catalog, config, review


def main() -> None:
    print(f"PANDA_DATA = {config.DATA}")
    if not config.DATA.is_dir():
        raise SystemExit("  the data folder does not exist; check the path in .env (or is the drive not mounted?)")
    pdfs = {p.stem for p in config.PDF_DIR.glob("*.pdf")}
    jsons = {p.stem for p in config.DOCLING_DIR.glob("*.json")}
    folders = (
        (config.PDF_DIR, f"{len(pdfs)} PDFs, the chat indexes and cites them"),
        (config.DOCLING_DIR, f"{len(jsons)} converted, {len(pdfs - jsons)} PDF(s) not converted yet"
                             " (the running chat converts them)"),
        (config.BEAD_DB, "what this tool owns"),
        (config.HUMAN_EXTRACTED_DIR, f"{len(list(config.HUMAN_EXTRACTED_DIR.glob('*.json')))} human file(s), finished or draft"),
    )
    for folder, note in folders:
        if folder.is_dir():
            print(f"  ok       {folder.relative_to(config.DATA)}/  {note}")
        else:
            folder.mkdir(parents=True)
            print(f"  created  {folder.relative_to(config.DATA)}/  was missing, now empty")
    if not config.CATALOGUE_YAML.exists() and config.CATALOGUE_TEMPLATE.is_file():
        shutil.copy(config.CATALOGUE_TEMPLATE, config.CATALOGUE_YAML)
        print(f"  created  {config.CATALOGUE_YAML.relative_to(config.DATA)}  "
              f"from {config.CATALOGUE_TEMPLATE.relative_to(config.REPO_ROOT)} in the repository")
    files = [(config.CATALOGUE_YAML, "the catalogue definition, names the product CSV next to it")]
    try:
        if csv := catalog.csv_path(config.CATALOGUE_YAML):
            files.append((csv, "the product catalog, comes from PolyAn"))
    except ValueError as e:
        print(f"  BROKEN   {e}")
    files.append((config.DB_PATH, "the database, built by make update"))
    for path, note in files:
        state = "ok      " if path.is_file() else "MISSING "
        print(f"  {state} {path.relative_to(config.DATA)}  {note}")
    # Same test as llm_extract.extract_all: key or base URL means the step runs.
    llm = any(os.environ.get(v) for v in ("PAPER_EXTRACTION_API_KEY", "PAPER_EXTRACTION_BASE_URL",
                                          "LITELLM_API_KEY", "LITELLM_BASE_URL"))
    print(f"  {'ok      ' if llm else 'not set '} LLM extractor "
          f"{'configured' if llm else 'not configured in .env, make update runs the rules only'}")
    review.print_backlog()


if __name__ == "__main__":
    main()
