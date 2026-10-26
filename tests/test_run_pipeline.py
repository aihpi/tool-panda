"""The cache report and the prune of removed papers, on a temporary data folder."""

import json

from panda_db import config, run_pipeline


def _data(tmp_path, monkeypatch):
    dirs = {name: tmp_path / name for name in ("pdf", "docling", "metadata", "extracted", "llm")}
    for folder in dirs.values():
        folder.mkdir()
    for attr, name in (("PDF_DIR", "pdf"), ("DOCLING_DIR", "docling"), ("METADATA_DIR", "metadata"),
                       ("EXTRACTED_DIR", "extracted"), ("LLM_EXTRACTED_DIR", "llm")):
        monkeypatch.setattr(config, attr, dirs[name])
    return dirs


def test_report_names_missing_pdfs_and_near_empty_conversions(tmp_path, monkeypatch, capsys):
    d = _data(tmp_path, monkeypatch)
    for stem in ("full", "scan", "new"):
        (d["pdf"] / f"{stem}.pdf").write_bytes(b"%PDF")
    (d["docling"] / "full.json").write_text(json.dumps({"texts": [{"text": "x" * 600}]}))
    (d["docling"] / "scan.json").write_text(json.dumps({"texts": [{"text": "a few words"}]}))
    (d["docling"] / "broken.json").write_text("{not json")

    run_pipeline.report_cache_state()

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

    run_pipeline.prune_removed()

    for folder in ("metadata", "extracted", "llm"):
        assert sorted(p.stem for p in d[folder].glob("*.json")) == ["json_only", "kept"]

    (d["pdf"] / "kept.pdf").unlink()  # an empty PDF folder looks like a lost mount
    run_pipeline.prune_removed()
    assert (d["metadata"] / "kept.json").exists(), "nothing may be deleted then"
