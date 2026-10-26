"""make check on a temporary data folder: creates the folders, names the files."""

import pytest

from panda_db import check, config


def test_check_creates_missing_folders_and_names_missing_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "PDF_DIR", tmp_path / "documents" / "beads_literature")
    monkeypatch.setattr(config, "DOCLING_DIR", tmp_path / "docling" / "beads_literature")
    monkeypatch.setattr(config, "BEAD_DB", tmp_path / "bead_db")
    monkeypatch.setattr(config, "CATALOGUE_YAML", tmp_path / "bead_db" / "catalogue.yaml")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "bead_db" / "panda.db")
    monkeypatch.setattr(config, "HUMAN_EXTRACTED_DIR", tmp_path / "bead_db" / "human_extracted")
    for attr in ("METADATA_DIR", "EXTRACTED_DIR", "LLM_EXTRACTED_DIR"):
        monkeypatch.setattr(config, attr, tmp_path / "bead_db" / "build" / attr.lower())
    for var in ("PAPER_EXTRACTION_API_KEY", "PAPER_EXTRACTION_BASE_URL", "LITELLM_API_KEY", "LITELLM_BASE_URL"):
        monkeypatch.delenv(var, raising=False)

    check.main()

    created = lambda text: [l for l in text.splitlines() if l.startswith("  created")]
    out = capsys.readouterr().out
    assert (tmp_path / "documents" / "beads_literature").is_dir()
    assert (tmp_path / "docling" / "beads_literature").is_dir()
    assert len(created(out)) == 5, "four folders and the definition copied from the repository"
    assert "created  bead_db/catalogue.yaml" in out
    assert "MISSING  bead_db/PolyAn_Katalog_Bead-Produkte.csv" in out and "MISSING  bead_db/panda.db" in out
    assert "not configured" in out and "review backlog: empty" in out

    check.main()
    assert created(capsys.readouterr().out) == [], "a second run finds everything in place"

    (tmp_path / "bead_db" / "catalogue.yaml").write_text("name: [\n", encoding="utf-8")
    check.main()
    assert "BROKEN   catalogue.yaml: not valid YAML" in capsys.readouterr().out


def test_check_stops_when_the_data_folder_itself_is_missing(tmp_path, monkeypatch):
    """A typo in PANDA_DATA must not be materialised as an empty folder tree."""
    monkeypatch.setattr(config, "DATA", tmp_path / "panda-dat")
    with pytest.raises(SystemExit):
        check.main()
    assert not (tmp_path / "panda-dat").exists()
