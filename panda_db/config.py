"""Where everything lives.

One environment variable, PANDA_DATA, points at the data folder. Every path
below is derived from it, so the code never needs to know where the data is.
Set it in .env (read by the Makefile) or export it before `uv run`.
"""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

_data = os.environ.get("PANDA_DATA")
if not _data:
    raise SystemExit("PANDA_DATA is not set. Point it at the data folder, see README.")
DATA = Path(_data).expanduser().resolve()

# documents/ is what the chat indexes; bead_db/ is what this tool owns.
DOCUMENTS = DATA / "documents"
BEAD_DB   = DATA / "bead_db"

# Inputs. These two are all the pipeline needs. The definition names the
# catalogue CSV next to it and declares the attributes to extract. Its
# reference copy is versioned in the repository; make check places it.
PDF_DIR            = DOCUMENTS / "beads_literature"
CATALOGUE_YAML     = BEAD_DB / "catalogue.yaml"
CATALOGUE_TEMPLATE = REPO_ROOT / "catalogues" / "beads.yaml"

# Output. The chat reads this file through a read-only mount.
DB_PATH = BEAD_DB / "panda.db"

# Reviewed papers, one JSON per paper, written and edited by people. Never
# regenerated; a finished file replaces the machine readings of that paper.
HUMAN_EXTRACTED_DIR = BEAD_DB / "human_extracted"

# The converted papers, one Docling JSON per PDF with the same stem, written by
# the chat on first sight (the template's docling_json_dir); this tool only reads.
# Delete a file to reconvert that paper, the whole folder to reconvert all.
DOCLING_DIR = DATA / "docling" / "beads_literature"

# Generated from the inputs. Safe to delete, the pipeline rebuilds it.
BUILD_DIR         = BEAD_DB / "build"
METADATA_DIR      = BUILD_DIR / "metadata"
EXTRACTED_DIR     = BUILD_DIR / "extracted"
LLM_EXTRACTED_DIR = BUILD_DIR / "llm_extracted"

# Ground-truth labels are hand-authored test fixtures, so they live in the repo.
LABELS_DIR = REPO_ROOT / "tests" / "labels"
