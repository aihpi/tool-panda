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
    monkeypatch.setattr(run_pipeline, "extract_all", lambda line, force=False: ran.append(line.name))
    monkeypatch.setattr(run_pipeline.llm_extract, "extract_all", lambda line: ran.append(line.name))
    monkeypatch.setattr(run_pipeline.db, "create", lambda lines: built.extend(line.name for line in lines))
    run_pipeline.main()
    assert set(ran) == {"widgets"} and built == ["beads", "widgets"]


def test_the_rules_run_again_on_every_update(two_lines, monkeypatch):
    """A synonym added to a definition must reach the rule readings too; the rules take seconds, no model call."""
    import json

    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.setenv("PRODUCT_LINE", "widgets")
    monkeypatch.setattr(run_pipeline, "metadata_all", lambda line: None)
    monkeypatch.setattr(run_pipeline.llm_extract, "extract_all", lambda line: None)
    monkeypatch.setattr(run_pipeline.db, "create", lambda lines: None)
    widgets = config.ProductLine("widgets", data=two_lines.data)
    stale = widgets.extracted_dir / f"{two_lines.widget_paper}.json"
    stale.write_text(json.dumps({"document": two_lines.widget_paper, "populations": []}), encoding="utf-8")
    run_pipeline.main()
    assert json.loads(stale.read_text(encoding="utf-8"))["populations"], "the stale rule file was written again"


def test_a_line_left_out_for_a_missing_csv_is_named_on_update(two_lines, monkeypatch, capsys):
    """A renamed CSV must not make a line vanish from the database without a word."""
    monkeypatch.setattr(config, "DATA", two_lines.data)
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    for step in ("metadata_all", "extract_all"):
        monkeypatch.setattr(run_pipeline, step, lambda line, force=False: None)
    monkeypatch.setattr(run_pipeline.llm_extract, "extract_all", lambda line: None)
    monkeypatch.setattr(run_pipeline.db, "create", lambda lines: None)
    (two_lines.data / "product_literature" / "widgets" / "widgets.csv").rename(
        two_lines.data / "product_literature" / "widgets" / "widgets_2027.csv")
    run_pipeline.main()
    assert "WARNING widgets: widgets.csv is not in product_literature/widgets/" in capsys.readouterr().out


def test_an_unreadable_converted_paper_does_not_stop_the_rules(two_lines, capsys):
    from panda_db.extract import extract_all

    widgets = config.ProductLine("widgets", data=two_lines.data)
    (widgets.docling_dir / "Broken_2020_Paper.json").write_text("{", encoding="utf-8")
    extract_all(widgets, force=True)
    assert "WARNING Broken_2020_Paper" in capsys.readouterr().out
    assert (widgets.extracted_dir / f"{two_lines.widget_paper}.json").exists()
