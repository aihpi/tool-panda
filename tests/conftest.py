import pytest

from panda_db import config

# The converted papers are not in the repository (see README). Tests that read
# them are skipped, not failed, when the data folder has no converted papers.
needs_docling = pytest.mark.skipif(
    not any(config.DOCLING_DIR.glob("*.json")),
    reason="needs converted papers in docling/beads_literature/",
)
