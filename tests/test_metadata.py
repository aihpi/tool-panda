"""DOI discovery and Crossref parsing, offline. Cases are taken from real pages."""


def first(text):
    return (dois_in_text(text) or [None])[0]

from panda_db.metadata import dois_in_text, record, title_similarity, work_from_datacite


def test_footer_doi_with_resolver_prefix():
    text = "Scientific Reports | (2020) 10:19477 | https://doi.org/10.1038/s41598-020-76150-x\nwww.nature.com"
    assert first(text) == "10.1038/s41598-020-76150-x"


def test_wrap_joins_only_around_the_dot():
    # a wrap right after the dot, and one right before it
    assert first("https://doi.org/10.1128/AEM .01660-17.\nEditor") == "10.1128/aem.01660-17"
    assert first("doi:10.1073/pnas. 2403079122/-/DCSupplemental") == "10.1073/pnas.2403079122/-/dcsupplemental"
    # a page number on the next line is not part of the DOI
    assert first("doi:10.1128/AEM.01384-13\n5814\naem.asm.org") == "10.1128/aem.01384-13"
    assert first("http://dx.doi.org/10.1097/MD.0000000000005225\n1. Introduction") == "10.1097/md.0000000000005225"


def test_cued_doi_beats_an_earlier_reference_doi():
    text = "see 10.1000/other-paper for details\n... https://doi.org/10.1038/s41598-022-06817-0"
    assert dois_in_text(text) == ["10.1038/s41598-022-06817-0", "10.1000/other-paper"]


def test_non_ascii_after_the_doi_is_not_part_of_it():
    assert first("DOI: 10.1002/admi.202100785.© 2021 The Authors") == "10.1002/admi.202100785"


def test_no_doi():
    assert first("Multiplex-PCR Mikropartikel-Assay zum Nachweis bakterieller Gene") is None


def test_record_from_a_crossref_work():
    work = {
        "DOI": "10.1038/S41598-020-76150-X",
        "title": ["Lifetime encoding in flow cytometry"],
        "container-title": ["Scientific Reports"],
        "issued": {"date-parts": [[2020, 11, 10]]},
        "author": [{"family": "Kage", "given": "Daniel"}, {"family": "Hoffmann"}],
    }
    r = record("Kage_2020", "10.1038/s41598-020-76150-x", work, "pdf", "")
    assert r["doi"] == "10.1038/s41598-020-76150-x" and r["verified"] is True
    assert (r["title"], r["journal"], r["year"], r["first_author"]) == (
        "Lifetime encoding in flow cytometry", "Scientific Reports", 2020, "Kage")


def test_record_without_crossref_keeps_what_we_have():
    r = record("Frömmel_2011", None, None, "none", "Multiplex-PCR Mikropartikel-Assay")
    assert r["doi"] is None and r["verified"] is False and r["title"] == "Multiplex-PCR Mikropartikel-Assay"
    assert r["year"] is None and r["first_author"] is None and r["journal"] is None


def test_preprint_takes_its_server_as_journal():
    work = {"DOI": "10.1101/2023.06.02.543377", "title": ["FLT beads"], "publisher": "Cold Spring Harbor Laboratory",
            "issued": {"date-parts": [[2023]]}, "author": [{"family": "Nutt"}]}
    assert record("Nutt_2023", None, work, "text", "")["journal"] == "Cold Spring Harbor Laboratory"


def test_title_similarity_tolerates_whitespace_and_case():
    assert title_similarity("Adhesion  of\nEscherichia coli", "adhesion of escherichia coli") == 1.0
    assert title_similarity("Adhesion of Escherichia coli", "FRET flow cytometry screening") < 0.85


def test_datacite_record_reshaped_for_the_loader():
    attributes = {
        "doi": "10.17179/excli2018-1948",
        "titles": [{"title": "Association of biofilm formation and cytotoxic potential"}],
        "publisher": "IfADo - Leibniz Research Centre",
        "publicationYear": 2019,
        "creators": [{"name": "Awan, Ali Bin", "familyName": "Awan"}],
        "types": {"resourceTypeGeneral": "Text"},
    }
    r = record("Awan_2019", None, work_from_datacite(attributes), "text", "")
    assert r["verified"] is True and r["doi"] == "10.17179/excli2018-1948"
    assert (r["title"], r["journal"], r["year"], r["first_author"]) == (
        "Association of biofilm formation and cytotoxic potential", "IfADo - Leibniz Research Centre", 2019, "Awan")
