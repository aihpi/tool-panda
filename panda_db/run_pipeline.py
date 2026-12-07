"""The one command that brings the database up to date with the PDF folder.

    uv run python -m panda_db.run_pipeline

The conversion itself is not here any more: the running chat converts a new
PDF into docling/ the moment it appears (the template's docling_json_dir
fills itself), so this pipeline only reads. A PDF without a JSON yet is
reported and skipped; start PANDA (make up in the template) and rerun.

Runs, in order, for every product line: metadata, rule extraction, LLM
extraction; then rebuilds the database from the files of all lines. Metadata
and the LLM skip what they have already done; the rules run again every time
(seconds, no model call), so a changed definition reaches them, and the model's
raw words are translated anew when the database is built. The rebuild takes one reading per paper
(a finished human file in human_extracted/, else the model's, else the rules'),
so a second run changes nothing unless a file changed. The LLM step is skipped
with a note when no gateway is configured in .env.
"""

from panda_db import config, db, llm_extract
from panda_db.config import ProductLine, product_lines, selected_lines
from panda_db.docling_io import text_length
from panda_db.extract import extract_all
from panda_db.metadata import build_all as metadata_all


_MIN_CHARS = 500  # a converted paper with less text than this is almost certainly a scan


def report_cache_state(line: ProductLine) -> None:
    """Say which PDFs of a line still lack a converted file, and which converted files are
    unreadable or carry almost no text (a scan; see docs/troubleshooting.md, OCR by hand)."""
    have = {path.stem for path in line.docling_dir.glob("*.json")}
    missing = sorted(pdf.name for pdf in line.pdf_dir.glob("*.pdf") if pdf.stem not in have)
    if missing:
        print(f"{len(missing)} PDF(s) not converted yet, skipped this time; PANDA converts them "
              f"while it runs (make up in the template): {', '.join(missing)}")
    for path in sorted(line.docling_dir.glob("*.json")):
        try:
            chars = text_length(path)
        except ValueError:
            print(f"  WARNING {path.name}: not readable as JSON; delete it, the chat converts the paper again")
            continue
        if chars < _MIN_CHARS:
            print(f"  WARNING {path.name}: only {chars} characters of text, a scan? See docs/troubleshooting.md, OCR by hand")


def prune_removed(line: ProductLine) -> None:
    """Drop the build files of papers whose PDF and JSON are both gone, so that
    the database is rebuilt without them."""
    pdfs = {path.stem for path in line.pdf_dir.glob("*.pdf")}
    if not pdfs:
        return  # an empty PDF folder is more likely unmounted than a corpus of zero
    kept = pdfs | {path.stem for path in line.docling_dir.glob("*.json")}
    for folder in (line.metadata_dir, line.extracted_dir, line.llm_extracted_dir):
        for path in folder.glob("*.json"):
            if path.stem not in kept:
                path.unlink()
                print(f"  removed {folder.name}/{path.name}: paper gone, its mentions are dropped from the database")


def main() -> None:
    """The three steps for the selected lines (PRODUCT_LINE), then the database from every line."""
    for name, csv in config.left_out():
        # a renamed CSV would otherwise drop the line and its reviews from the database without a word
        print(f"WARNING {name}: {csv} is not in product_literature/{name}/; the line is left out of the database")
    for line in selected_lines():
        print(f"== {line.name}")
        report_cache_state(line)
        prune_removed(line)
        metadata_all(line)
        extract_all(line, force=True)
        llm_extract.extract_all(line)
    db.create(product_lines())


if __name__ == "__main__":
    main()
