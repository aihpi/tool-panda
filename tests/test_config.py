"""Where a product line's files live, and which product lines exist."""

import pytest

from panda_db.config import ProductLine, product_lines, selected_lines


def _line_folder(data, name):
    folder = data / "product_literature" / name
    folder.mkdir(parents=True)
    (folder / "catalogue.yaml").write_text("name: x\n", encoding="utf-8")


def test_paths_follow_the_line_name(tmp_path):
    line = ProductLine("beads", data=tmp_path)
    assert line.definition == tmp_path / "product_literature" / "beads" / "catalogue.yaml"
    assert line.pdf_dir == tmp_path / "documents" / "beads_literature"
    assert line.docling_dir == tmp_path / "docling" / "beads_literature"
    assert line.extracted_dir == tmp_path / "product_literature" / "beads" / "build" / "extracted"
    assert line.human_extracted_dir == tmp_path / "product_literature" / "beads" / "human_extracted"


def test_lines_are_the_folders_with_a_definition(tmp_path, monkeypatch):
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    _line_folder(tmp_path, "slides")
    _line_folder(tmp_path, "beads")
    (tmp_path / "product_literature" / "empty").mkdir()
    assert [line.name for line in product_lines(tmp_path)] == ["beads", "slides"]
    monkeypatch.setenv("PRODUCT_LINE", "slides")
    assert [line.name for line in selected_lines(tmp_path)] == ["slides"]
    assert [line.name for line in product_lines(tmp_path)] == ["beads", "slides"], "the database always sees every line"


def test_a_line_name_unusable_in_sql_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    _line_folder(tmp_path, "Slides-2")
    with pytest.raises(ValueError, match="Slides-2"):
        product_lines(tmp_path)


def test_an_unknown_product_line_is_named(tmp_path, monkeypatch):
    _line_folder(tmp_path, "beads")
    monkeypatch.setenv("PRODUCT_LINE", "plates")
    with pytest.raises(SystemExit, match="beads"):
        selected_lines(tmp_path)


def test_a_line_is_one_object_per_process(tmp_path, monkeypatch):
    """One object per line, so its catalogue is read once and every caller sees the same one."""
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    _line_folder(tmp_path, "beads")
    assert product_lines(tmp_path)[0] is product_lines(tmp_path)[0]


def test_an_old_layout_stops_every_entry_point(tmp_path):
    (tmp_path / "bead_db").mkdir()
    with pytest.raises(SystemExit, match="product_literature/beads"):
        product_lines(tmp_path)
