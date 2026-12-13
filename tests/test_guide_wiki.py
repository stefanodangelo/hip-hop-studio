"""The wiki index works on any folder of markdown. These tests use a made-up kiln wiki."""

from __future__ import annotations

import pytest

from hiphop_studio.config import REPO_ROOT
from hiphop_studio.guide.wiki import (
    MAX_CHUNK_CHARS,
    NAV_WEIGHT,
    WikiIndex,
    folder_signature,
    parse_page,
    slugify,
    tokens,
)

from .guide_fakes import write_wiki


@pytest.fixture
def folder(tmp_path):
    return write_wiki(tmp_path / "wiki")


@pytest.fixture
def index(folder):
    return WikiIndex.load(folder, "https://example.test/wiki")


def test_pages_starting_with_an_underscore_are_not_content(index):
    assert index.pages == ["Firing", "Glaze", "Home"]


def test_a_chunk_per_heading_with_its_trail(index):
    chunk = index.chunks["firing#slow-or-fast"]
    assert chunk.heading == "Slow or fast"
    assert chunk.trail == ("Firing", "Slow or fast")
    assert chunk.page_title == "Firing"
    assert "firing#peak-temperature" in index.chunks


def test_table_rows_read_as_header_value_pairs(index):
    text = index.chunks["firing#slow-or-fast"].text
    assert "Ramp: Slow; Degrees per hour: 50; Use for: Thick pieces, bisque" in text
    assert "---" not in text


def test_images_and_link_markup_are_removed(index):
    text = index.chunks["glaze#matte-or-glossy"].text
    assert "See Firing for the ramp" in text
    assert "](" not in text and "**" not in text
    assert "images/ramp.png" not in index.chunks["firing#slow-or-fast"].text


def test_urls_point_at_the_page_and_heading(index, folder):
    assert index.chunks["firing#peak-temperature"].url == (
        "https://example.test/wiki/Firing#peak-temperature"
    )
    bare = WikiIndex.load(folder)
    assert bare.chunks["firing#peak-temperature"].url is None


def test_search_finds_a_section_by_a_word_from_its_also_called_line(index):
    hits = index.search("is it safe to heat thick pots?")
    assert hits[0].chunk.id == "firing#slow-or-fast"


def test_search_stems_and_matches_word_beginnings(index):
    assert index.search("faster heating")[0].chunk.id == "firing#slow-or-fast"
    assert index.search("glossier")[0].chunk.id == "glaze#matte-or-glossy"


def test_a_question_about_something_else_finds_nothing(index):
    assert index.search("how do I cook pasta") == []
    assert index.search("") == []


def test_words_found_in_much_of_the_wiki_do_not_steer_the_search(tmp_path):
    pages = {
        f"P{i}.md": f"# Page {i}\n\n## Topic {i}\n\nThe kiln does thing{i}. " + "x " * 70
        for i in range(8)
    }
    pages["Cone.md"] = "# Cone\n\n## Cone\n\nThe kiln has a cone setting. " + "y " * 70
    ix = WikiIndex.load(write_wiki(tmp_path / "w", pages))
    assert ix.informative("kiln cone") == ["cone"]
    assert ix.informative("kiln") == ["kiln"]  # all common: keep them rather than search nothing
    assert ix.search("kiln cone")[0].chunk.page == "Cone"


def test_a_section_that_is_only_links_counts_for_less(index):
    (nav,) = [c for c in index.chunks.values() if c.page == "Home"]
    assert nav.weight == NAV_WEIGHT
    assert index.chunks["firing#slow-or-fast"].weight == 1.0


def test_a_long_section_is_cut_at_paragraph_breaks(tmp_path):
    paras = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(12))
    path = tmp_path / "Long.md"
    path.write_text(f"# Long\n\n## Big\n\n{paras}\n", encoding="utf-8")
    chunks = parse_page(path)
    assert len(chunks) > 2
    assert [c.id for c in chunks[:2]] == ["long#big", "long#big-2"]
    assert all(len(c.text) <= MAX_CHUNK_CHARS + 400 for c in chunks)


def test_a_tiny_section_is_merged_into_the_next(tmp_path):
    path = tmp_path / "Tiny.md"
    path.write_text(
        "# Tiny\n\n## Short\n\nOne line.\n\n## Real\n\n" + "A real section. " * 20, encoding="utf-8"
    )
    chunks = parse_page(path)
    assert [c.heading for c in chunks] == ["Real"]
    assert "Short: One line." in chunks[0].text


def test_front_matter_comments_and_code_fences_are_handled(tmp_path):
    path = tmp_path / "Odd.md"
    path.write_text(
        "---\ntitle: x\n---\n# Odd\n<!-- hidden -->\n## Real heading\n\n"
        + "text here " * 20
        + "\n```\n# not a heading\n```\n",
        encoding="utf-8",
    )
    chunks = parse_page(path)
    assert "hidden" not in " ".join(c.text for c in chunks)
    assert [c.heading for c in chunks] == ["Real heading"]
    assert "# not a heading" in chunks[0].text


def test_a_missing_folder_is_an_empty_wiki(tmp_path):
    ix = WikiIndex.load(tmp_path / "nope")
    assert ix.chunks == {} and ix.search("anything") == []
    assert folder_signature(tmp_path / "nope") == ()


def test_the_signature_notices_an_edited_page(folder):
    before = folder_signature(folder)
    (folder / "Glaze.md").write_text("# Glaze\n\n## New\n\n" + "text " * 40, encoding="utf-8")
    assert folder_signature(folder) != before


def test_words_and_slugs():
    assert tokens("How do I make it MOODY, please?") == ["moody"]
    assert slugify("1. Choose the file!") == "1-choose-the-file"


def test_on_the_real_wiki_most_headings_find_their_own_section():
    """A property that holds for any wiki: searching a section's heading finds that section."""
    folder = REPO_ROOT / "docs" / "wiki"
    if not folder.is_dir():
        pytest.skip("no wiki folder in this checkout")
    ix = WikiIndex.load(folder)
    probes = [c for c in ix.chunks.values() if c.heading and len(c.text) > 200]
    assert len(probes) > 10
    found = sum(any(h.chunk.id == c.id for h in ix.search(c.heading, limit=6)) for c in probes)
    assert found / len(probes) > 0.6
