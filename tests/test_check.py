"""make check on a temporary data folder: creates the folders, names the files, names the move from bead_db/."""

import pytest

from panda_db import check, config


def _point_at(monkeypatch, data):
    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(config, "LITERATURE", data / "product_literature")
    monkeypatch.setattr(config, "DB_PATH", data / "product_literature" / "product_literature.db")
    monkeypatch.setattr(config, "OLD_BEAD_DB", data / "bead_db")
    monkeypatch.delenv("PRODUCT_LINE", raising=False)
    for var in ("PAPER_EXTRACTION_API_KEY", "PAPER_EXTRACTION_BASE_URL", "LITELLM_API_KEY", "LITELLM_BASE_URL"):
        monkeypatch.delenv(var, raising=False)


def test_check_creates_missing_folders_and_names_missing_files(tmp_path, monkeypatch, capsys):
    _point_at(monkeypatch, tmp_path)

    check.main()
    out = capsys.readouterr().out
    assert "created  product_literature/slides/catalogue.yaml" in out, \
        "every definition is placed: the chat registers a tool per definition and panda.yaml enables them"
    assert "put PolyAn_Katalog_Bead-Produkte.csv into product_literature/beads/" in out
    assert "put PolyAn_Katalog_Slide-Produkte.csv into product_literature/slides/" in out
    assert config.product_lines() == [], "a line without its CSV is left out, so make update does not fail"

    (tmp_path / "product_literature" / "beads" / "PolyAn_Katalog_Bead-Produkte.csv").write_text("ID;Title\n", encoding="utf-8")
    check.main()
    created = lambda text: [l for l in text.splitlines() if l.lstrip().startswith("created")]
    out = capsys.readouterr().out
    assert (tmp_path / "documents" / "beads_literature").is_dir()
    assert (tmp_path / "docling" / "beads_literature").is_dir()
    assert "ok       product_literature/beads/PolyAn_Katalog_Bead-Produkte.csv" in out
    assert "MISSING  product_literature/product_literature.db" in out
    assert "not configured" in out and "beads review backlog: empty" in out
    assert [l.name for l in config.product_lines()] == ["beads"]

    check.main()
    assert created(capsys.readouterr().out) == [], "a second run finds everything in place"

    (tmp_path / "product_literature" / "beads" / "catalogue.yaml").write_text("name: [\n", encoding="utf-8")
    check.main()
    assert "BROKEN   catalogue.yaml: not valid YAML" in capsys.readouterr().out


def test_an_old_bead_db_names_the_move_and_creates_nothing(tmp_path, monkeypatch):
    _point_at(monkeypatch, tmp_path)
    (tmp_path / "bead_db").mkdir()
    with pytest.raises(SystemExit, match="product_literature/beads"):
        check.main()
    assert not (tmp_path / "product_literature").exists()
    with pytest.raises(SystemExit, match="product_literature/beads"):
        config.check_layout()


def test_check_stops_when_the_data_folder_itself_is_missing(tmp_path, monkeypatch):
    """A typo in PANDA_DATA must not be materialised as an empty folder tree."""
    _point_at(monkeypatch, tmp_path / "panda-dat")
    with pytest.raises(SystemExit):
        check.main()
    assert not (tmp_path / "panda-dat").exists()


def test_check_names_a_definition_that_differs_from_the_repository_copy(tmp_path, monkeypatch, capsys):
    _point_at(monkeypatch, tmp_path)
    check.main()
    capsys.readouterr()
    assert "differs" not in (check.main(), capsys.readouterr().out)[1]

    live = tmp_path / "product_literature" / "slides" / "catalogue.yaml"
    live.write_text(live.read_text(encoding="utf-8") + "# local change\n", encoding="utf-8")
    check.main()
    out = capsys.readouterr().out
    assert "  differs  product_literature/slides/catalogue.yaml  the repository copy is newer or changed; " \
           "copy catalogues/slides.yaml over it unless the difference is a deliberate local change" in out
    assert "differs  product_literature/beads" not in out
