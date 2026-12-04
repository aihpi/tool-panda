"""Report the data folder: what is there, what is missing, how much of it.

    uv run python -m panda_db.check        (make check)

Missing subfolders are created, an empty folder is harmless; a missing data folder is an error. A definition in the
repository's catalogues/ that the data folder lacks is copied there, one that differs is named; a line whose product CSV is not next to its
definition yet is left out of make update, and check names the CSV and the folder for it.
Missing files are named with where they come from. Paste the output when reporting a problem.
"""

import os
import shutil

from panda_db import catalog, config, review


def main() -> None:
    print(f"PANDA_DATA = {config.DATA}")
    if not config.DATA.is_dir():
        raise SystemExit("  the data folder does not exist; check the path in .env (or is the drive not mounted?)")
    config.check_layout()
    for template in sorted((config.REPO_ROOT / "catalogues").glob("*.yaml")):
        target = config.LITERATURE / template.stem / "catalogue.yaml"
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(template, target)
            print(f"  created  {target.relative_to(config.DATA)}  "
                  f"from {template.relative_to(config.REPO_ROOT)} in the repository")
        elif target.read_bytes() != template.read_bytes():
            print(f"  differs  {target.relative_to(config.DATA)}  the repository copy is newer or changed; "
                  f"copy {template.relative_to(config.REPO_ROOT)} over it unless the difference is a deliberate local change")
    lines = config.product_lines()
    for name, csv in config.left_out():
        print(f"  not set  {name}: put {csv} into product_literature/{name}/; the line is left out until then")
    for line in lines:
        print(f"  {line.name}:")
        pdfs = {p.stem for p in line.pdf_dir.glob("*.pdf")}
        jsons = {p.stem for p in line.docling_dir.glob("*.json")}
        folders = (
            (line.pdf_dir, f"{len(pdfs)} PDFs, the chat indexes and cites them"),
            (line.docling_dir, f"{len(jsons)} converted, {len(pdfs - jsons)} PDF(s) not converted yet"
                               " (the running chat converts them)"),
            (line.human_extracted_dir, f"{len(list(line.human_extracted_dir.glob('*.json')))} human file(s), finished or draft"),
        )
        for folder, note in folders:
            if folder.is_dir():
                print(f"    ok       {folder.relative_to(config.DATA)}/  {note}")
            else:
                folder.mkdir(parents=True)
                print(f"    created  {folder.relative_to(config.DATA)}/  was missing, now empty")
        files = [(line.definition, "the catalogue definition, names the product CSV next to it")]
        try:
            if csv := catalog.csv_path(line.definition):
                files.append((csv, "the product catalog, comes from PolyAn"))
        except ValueError as e:
            print(f"    BROKEN   {e}")
        for path, note in files:
            state = "ok      " if path.is_file() else "MISSING "
            print(f"    {state} {path.relative_to(config.DATA)}  {note}")
    state = "ok      " if config.DB_PATH.is_file() else "MISSING "
    print(f"  {state} {config.DB_PATH.relative_to(config.DATA)}  the database of all product lines, built by make update")
    # Same test as llm_extract.extract_all: key or base URL means the step runs.
    llm = any(os.environ.get(v) for v in ("PAPER_EXTRACTION_API_KEY", "PAPER_EXTRACTION_BASE_URL",
                                          "LITELLM_API_KEY", "LITELLM_BASE_URL"))
    print(f"  {'ok      ' if llm else 'not set '} LLM extractor "
          f"{'configured' if llm else 'not configured in .env, make update runs the rules only'}")
    for line in lines:
        review.print_backlog(line)


if __name__ == "__main__":
    main()
