"""The cache report and the prune of removed papers, on a temporary data folder."""

import json

from panda_db import config, extract, run_pipeline
from panda_db.config import ProductLine


LINE = None


def _data(tmp_path, monkeypatch):
    global LINE
    LINE = ProductLine("beads", data=tmp_path)
    dirs = {"pdf": LINE.pdf_dir, "docling": LINE.docling_dir, "metadata": LINE.metadata_dir,
            "extracted": LINE.extracted_dir, "llm": LINE.llm_extracted_dir}
    for folder in dirs.values():
        folder.mkdir(parents=True)
    return dirs


def test_report_names_missing_pdfs_and_near_empty_conversions(tmp_path, monkeypatch, capsys):
    d = _data(tmp_path, monkeypatch)
    for stem in ("full", "scan", "new"):
        (d["pdf"] / f"{stem}.pdf").write_bytes(b"%PDF")
    (d["docling"] / "full.json").write_text(json.dumps({"texts": [{"text": "x" * 600}]}))
    (d["docling"] / "scan.json").write_text(json.dumps({"texts": [{"text": "a few words"}]}))
    (d["docling"] / "broken.json").write_text("{not json")

    run_pipeline.report_cache_state(LINE)

    out = capsys.readouterr().out
    assert "1 PDF(s) not converted yet" in out and "new.pdf" in out
    assert "scan.json: only 11 characters" in out
    assert "broken.json: not readable" in out
    assert "full.json" not in out


def test_prune_drops_build_files_of_papers_that_are_gone(tmp_path, monkeypatch):
    d = _data(tmp_path, monkeypatch)
    (d["pdf"] / "kept.pdf").write_bytes(b"%PDF")
    (d["docling"] / "json_only.json").write_text("{}")
    for folder in ("metadata", "extracted", "llm"):
        for stem in ("kept", "json_only", "gone"):
            (d[folder] / f"{stem}.json").write_text("{}")

    run_pipeline.prune_removed(LINE)

    for folder in ("metadata", "extracted", "llm"):
        assert sorted(p.stem for p in d[folder].glob("*.json")) == ["json_only", "kept"]

    (d["pdf"] / "kept.pdf").unlink()  # an empty PDF folder looks like a lost mount
    run_pipeline.prune_removed(LINE)
    assert (d["metadata"] / "kept.json").exists(), "nothing may be deleted then"


def test_each_line_reads_only_its_own_documents(two_lines):
    widgets = ProductLine("widgets", data=two_lines.data)
    beads = ProductLine("beads", data=two_lines.data)
    before = {p.name: p.read_text() for p in beads.extracted_dir.glob("*.json")}
    extract.extract_all(widgets, force=True)
    assert {p.stem for p in widgets.extracted_dir.glob("*.json")} == {"Widget_2020_Paper"}
    assert {p.name: p.read_text() for p in beads.extracted_dir.glob("*.json")} == before


def test_a_filtered_run_still_builds_the_database_from_every_line(two_lines, monkeypatch):
    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.setenv("PRODUCT_LINE", "widgets")
    ran, built = [], []
    monkeypatch.setattr(run_pipeline, "metadata_all", lambda line: ran.append(line.name))
    monkeypatch.setattr(run_pipeline, "extract_all", lambda line: ran.append(line.name))
    monkeypatch.setattr(run_pipeline.llm_extract, "extract_all", lambda line: ran.append(line.name))
    monkeypatch.setattr(run_pipeline.db, "create", lambda lines: built.extend(line.name for line in lines))
    run_pipeline.main()
    assert set(ran) == {"widgets"} and built == ["beads", "widgets"]
