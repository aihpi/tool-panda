"""Where everything lives.

One environment variable, PANDA_DATA, points at the data folder. Every path
below is derived from it, so the code never needs to know where the data is.
Set it in .env (read by the Makefile) or export it before `uv run`.

The data folder holds one folder per product line (beads, slides, ...) under
product_literature/, and one database for all of them:

    documents/<line>_literature/       the papers, the chat indexes them (input)
    docling/<line>_literature/         converted papers, written by the chat
    product_literature/
        product_literature.db          the database (output)
        <line>/catalogue.yaml          the definition, names the product CSV next to it
        <line>/build/                  pipeline cache: metadata/, extracted/, llm_extracted/
        <line>/human_extracted/        reviewed papers, one JSON each
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from panda_db.catalog import Catalog

REPO_ROOT = Path(__file__).resolve().parent.parent

_data = os.environ.get("PANDA_DATA")
if not _data:
    raise SystemExit("PANDA_DATA is not set. Point it at the data folder, see docs/quickstart.md.")
DATA = Path(_data).expanduser().resolve()

DOCUMENTS  = DATA / "documents"
LITERATURE = DATA / "product_literature"

# The chat reads the database through a read-only mount (PANDA_DB_PATH).
DB_PATH = LITERATURE / "product_literature.db"

# The layout before product lines: one folder for beads only. make check and
# make update name the move when they find it.
OLD_BEAD_DB = DATA / "bead_db"

# Reference labels are test fixtures, so they live in the repository, one folder per line.
LABELS_ROOT = REPO_ROOT / "tests" / "labels"

# A line name becomes part of SQL view names (mention_<line>), so it must be a plain identifier.
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class ProductLine:
    """One product line: its definition, its papers and everything the pipeline writes for it."""

    name: str
    data: Path = field(default_factory=lambda: DATA)

    @property
    def folder(self) -> Path:
        return self.data / "product_literature" / self.name

    @property
    def definition(self) -> Path:
        return self.folder / "catalogue.yaml"

    @property
    def pdf_dir(self) -> Path:
        return self.data / "documents" / f"{self.name}_literature"

    @property
    def docling_dir(self) -> Path:
        """One Docling JSON per PDF with the same stem, written by the chat; this tool only reads."""
        return self.data / "docling" / f"{self.name}_literature"

    @property
    def build_dir(self) -> Path:
        """Generated from the inputs. Safe to delete, the pipeline rebuilds it."""
        return self.folder / "build"

    @property
    def metadata_dir(self) -> Path:
        return self.build_dir / "metadata"

    @property
    def extracted_dir(self) -> Path:
        return self.build_dir / "extracted"

    @property
    def llm_extracted_dir(self) -> Path:
        return self.build_dir / "llm_extracted"

    @property
    def human_extracted_dir(self) -> Path:
        """Reviewed papers, written by people, never regenerated."""
        return self.folder / "human_extracted"

    @property
    def labels_dir(self) -> Path:
        return LABELS_ROOT / self.name

    @cached_property
    def catalog(self) -> Catalog:
        """The products and the definition, read once per object."""
        from panda_db.catalog import Catalog

        return Catalog.load(self.definition)


def check_layout(data: Path | None = None) -> None:
    """Stop when the data folder still has the layout from before product lines."""
    data = data or DATA
    if (data / "bead_db").is_dir() and not (data / "product_literature").exists():
        raise SystemExit(
            "found bead_db/, the layout from before product lines. Move it once "
            "(docs/extending.md, 'Moving from bead_db/'):\n"
            "  1. back up bead_db/\n"
            "  2. move bead_db/catalogue.yaml, the product CSV, build/ and human_extracted/ "
            "to product_literature/beads/\n"
            "  3. make update builds product_literature/product_literature.db\n"
            "  bead_db/ with the old panda.db is no longer read and can go once the new database is checked."
        )


# One object per line and data folder, so that a line's catalogue is read once per process.
_LINES: dict[tuple[Path, str], ProductLine] = {}


def _csv_in_place(definition: Path) -> bool:
    """False only when the definition names a CSV that is not there; a broken definition is reported where it loads."""
    from panda_db.catalog import csv_path
    try:
        csv = csv_path(definition)
    except ValueError:
        return True
    return csv is None or csv.is_file()


def left_out(data: Path | None = None) -> list[tuple[str, str]]:
    """(line, CSV file name) for every definition whose product CSV is missing: make check and make update name them."""
    from panda_db.catalog import csv_path
    root = (data or DATA) / "product_literature"
    return [(d.parent.name, csv_path(d).name) for d in sorted(root.glob("*/catalogue.yaml")) if not _csv_in_place(d)]


def product_lines(data: Path | None = None) -> list[ProductLine]:
    """Every product line: one per product_literature/<line>/catalogue.yaml whose product CSV is in place, sorted.

    A definition without its CSV is left out (make check names it), so a fresh installation without the
    slides or plates CSV still builds. The database is built from all lines; selected_lines() applies PRODUCT_LINE.
    """
    data = data or DATA
    check_layout(data)
    root = data / "product_literature"
    names = sorted(p.parent.name for p in root.glob("*/catalogue.yaml") if _csv_in_place(p)) if root.is_dir() else []
    if bad := [n for n in names if not _NAME.match(n)]:
        raise ValueError(f"product line folder name(s) {bad} must match {_NAME.pattern} (lower case, digits, _)")
    return [_LINES.setdefault((data, n), ProductLine(n, data)) for n in names]


def selected_lines(data: Path | None = None) -> list[ProductLine]:
    """The lines a per-line step works on: all of them, or the one named in PRODUCT_LINE."""
    lines = product_lines(data)
    wanted = os.environ.get("PRODUCT_LINE", "").strip()
    if not wanted:
        return lines
    if wanted not in [line.name for line in lines]:
        raise SystemExit(f"PRODUCT_LINE={wanted} is not a product line; there are: "
                         f"{', '.join(line.name for line in lines) or 'none'}")
    return [line for line in lines if line.name == wanted]
