import json
import shutil
from types import SimpleNamespace

import pytest

from panda_db import config
from panda_db.config import REPO_ROOT, ProductLine


def pytest_sessionstart(session):
    """Many tests read the beads line of the data folder; one message beats a page of FileNotFoundErrors."""
    if (config.DATA / "bead_db").is_dir() and not config.LITERATURE.exists():
        pytest.exit("PANDA_DATA still has bead_db/ from before product lines; move it first "
                    "(docs/extending.md, 'Moving from bead_db/')", returncode=4)

# The converted papers are in the data folder, not in the repository. Tests that read
# them are skipped, not failed, when the data folder has no converted papers.
needs_docling = pytest.mark.skipif(
    not any(ProductLine("beads").docling_dir.glob("*.json")),
    reason="needs converted papers in docling/beads_literature/",
)

def beads_line(data) -> ProductLine:
    """A beads product line in a temporary data folder, with the live definition and CSV."""
    line, live = ProductLine("beads", data=data), ProductLine("beads")
    line.folder.mkdir(parents=True, exist_ok=True)
    for name in ("catalogue.yaml", "PolyAn_Katalog_Bead-Produkte.csv"):
        shutil.copy(live.folder / name, line.folder)
    return line


_BEAD_PAPER = "Abdukhakimova_2021_FrontMedicine"
_WIDGET_PAPER = "Widget_2020_Paper"
_WIDGETS_YAML = """\
name: widgets
description: A made-up second product line for the tests.
vendor_words: [PolyAn]
catalog: widgets.csv
id_column: ID
title_column: Title
attributes:
  product_number:
    kind: product_number
    pattern: '\\b(9\\d{2})[-\\s]?(\\d{2})[-\\s]?(\\d{3})\\b'
    prefix: 3
    description: "Product number as written"
  color:
    kind: text
    column: Color
    description: "Color as written, e.g. 'red'"
"""
_WIDGETS_CSV = "ID;Title;Color\n90000001;Red widget;Red\n90000002;Blue widget;Blue\n90000003;Green widget;Green\n"


def _reading(stem: str, attribute: str, raw: str, catalog: str, candidates: list[str]) -> dict:
    pop = {"page": 1, "quote": f"{raw} products (PolyAn)", "vendor": "PolyAn", "product_number": None,
           attribute: {"raw": raw, "catalog": catalog},
           "candidate_products": candidates, "candidate_count": len(candidates), "source": "rule"}
    return {"document": stem, "populations": [pop]}


@pytest.fixture
def two_lines(tmp_path):
    """A data folder with two product lines: beads (one real converted paper) and widgets
    (a made-up catalogue, the same paper under another name, same DOI)."""
    if not any(ProductLine("beads").docling_dir.glob("*.json")):
        pytest.skip("needs converted papers in docling/beads_literature/")
    live = ProductLine("beads")
    beads, widgets = ProductLine("beads", data=tmp_path), ProductLine("widgets", data=tmp_path)
    for line in (beads, widgets):
        for folder in (line.folder, line.docling_dir, line.pdf_dir, line.metadata_dir, line.extracted_dir):
            folder.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "catalogues" / "beads.yaml", beads.definition)
    shutil.copy(live.folder / "PolyAn_Katalog_Bead-Produkte.csv", beads.folder)
    widgets.definition.write_text(_WIDGETS_YAML, encoding="utf-8")
    (widgets.folder / "widgets.csv").write_text(_WIDGETS_CSV, encoding="utf-8")

    meta = json.loads((live.metadata_dir / f"{_BEAD_PAPER}.json").read_text(encoding="utf-8"))
    for line, stem in ((beads, _BEAD_PAPER), (widgets, _WIDGET_PAPER)):
        shutil.copy(live.docling_dir / f"{_BEAD_PAPER}.json", line.docling_dir / f"{stem}.json")
        (line.pdf_dir / f"{stem}.pdf").write_bytes(b"%PDF")
        (line.metadata_dir / f"{stem}.json").write_text(json.dumps({**meta, "stem": stem}), encoding="utf-8")
    (beads.extracted_dir / f"{_BEAD_PAPER}.json").write_text(
        json.dumps(_reading(_BEAD_PAPER, "surface", "streptavidin", "Streptavidin", [])), encoding="utf-8")
    (widgets.extracted_dir / f"{_WIDGET_PAPER}.json").write_text(
        json.dumps(_reading(_WIDGET_PAPER, "color", "red", "Red", ["90000001"])), encoding="utf-8")
    return SimpleNamespace(data=tmp_path, red_id="90000001", doi=meta["doi"], bead_paper=_BEAD_PAPER, widget_paper=_WIDGET_PAPER)
