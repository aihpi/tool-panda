"""Page attribution and the text-length check. Real conversions need PDFs and are not tested here."""

import json

from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem
from docling_core.types.doc.labels import DocItemLabel

from panda_db.docling_io import pages, text_length


def test_a_paragraph_over_a_page_break_lands_on_both_pages():
    doc = DoclingDocument(name="t")
    box = BoundingBox(l=0, t=0, r=1, b=1)
    text = "Printed on page one. Continued on page two."
    item = doc.add_text(label=DocItemLabel.PARAGRAPH, text=text,
                        prov=ProvenanceItem(page_no=1, bbox=box, charspan=(0, 20)))
    item.prov.append(ProvenanceItem(page_no=2, bbox=box, charspan=(21, len(text))))
    doc.add_text(label=DocItemLabel.PARAGRAPH, text="Only on page two.",
                 prov=ProvenanceItem(page_no=2, bbox=box, charspan=(0, 17)))

    by_page = pages(doc)
    assert by_page[1] == "Printed on page one."
    assert by_page[2] == "Continued on page two.\nOnly on page two."


def test_text_length_counts_the_body_text(tmp_path):
    doc = DoclingDocument(name="t")
    doc.add_text(label=DocItemLabel.PARAGRAPH, text="twelve chars")
    doc.add_text(label=DocItemLabel.PARAGRAPH, text="and eight")
    doc.save_as_json(tmp_path / "t.json")
    assert text_length(tmp_path / "t.json") == len("twelve chars") + len("and eight")
    (tmp_path / "empty.json").write_text(json.dumps({"texts": []}))
    assert text_length(tmp_path / "empty.json") == 0
