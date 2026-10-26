"""The one command that brings the database up to date with the PDF folder.

    uv run python -m panda_db.run_pipeline

The conversion itself is not here any more: the running chat converts a new
PDF into docling/ the moment it appears (the template's docling_json_dir
fills itself), so this pipeline only reads. A PDF without a JSON yet is
reported and skipped; start PANDA (make up in the template) and rerun.

Runs, in order: metadata, rule extraction, LLM extraction, load into
panda.db. The first three skip what they have already done; the load always
rebuilds the mentions from the files, one reading per paper (a finished human
file in bead_db/human_extracted/, else the model's, else the rules'), so a
second run changes nothing unless a file changed. The LLM step is skipped
with a note when no gateway is configured in .env.
"""

from panda_db import config, db, llm_extract
from panda_db.docling_io import text_length
from panda_db.extract import extract_all
from panda_db.metadata import build_all as metadata_all


_MIN_CHARS = 500  # a converted paper with less text than this is almost certainly a scan


def report_cache_state() -> None:
    """Say which PDFs still lack a converted file, and which converted files are
    unreadable or carry almost no text (a scan; see README, OCR by hand)."""
    have = {path.stem for path in config.DOCLING_DIR.glob("*.json")}
    missing = sorted(pdf.name for pdf in config.PDF_DIR.glob("*.pdf") if pdf.stem not in have)
    if missing:
        print(f"{len(missing)} PDF(s) not converted yet, skipped this time; PANDA converts them "
              f"while it runs (make up in the template): {', '.join(missing)}")
    for path in sorted(config.DOCLING_DIR.glob("*.json")):
        try:
            chars = text_length(path)
        except ValueError:
            print(f"  WARNING {path.name}: not readable as JSON; delete it, the chat converts the paper again")
            continue
        if chars < _MIN_CHARS:
            print(f"  WARNING {path.name}: only {chars} characters of text, a scan? See README, OCR by hand")


def prune_removed() -> None:
    """Drop the build files of papers whose PDF and JSON are both gone, so that
    the database is rebuilt without them."""
    pdfs = {path.stem for path in config.PDF_DIR.glob("*.pdf")}
    if not pdfs:
        return  # an empty PDF folder is more likely unmounted than a corpus of zero
    kept = pdfs | {path.stem for path in config.DOCLING_DIR.glob("*.json")}
    for folder in (config.METADATA_DIR, config.EXTRACTED_DIR, config.LLM_EXTRACTED_DIR):
        for path in folder.glob("*.json"):
            if path.stem not in kept:
                path.unlink()
                print(f"  removed {folder.name}/{path.name}: paper gone, its mentions are dropped from the database")


if __name__ == "__main__":
    report_cache_state()
    prune_removed()
    metadata_all()
    extract_all()
    llm_extract.extract_all()
    db.create()
