import pytest

from hiphop_studio.lyrics_check import (
    check_section,
    check_song,
    line_syllables,
    lines_of,
    syllables,
)


@pytest.mark.parametrize(
    ("word", "want"),
    [("night", 1), ("shadow", 2), ("running", 2), ("beautiful", 3), ("fire", 2), ("jumped", 1),
     ("wanted", 2), ("table", 2), ("the", 1), ("it's", 1), ("rhythm", 1), ("every", 2)],
)  # fmt: skip
def test_syllable_estimates(word, want):
    assert syllables(word) == want


def test_a_line_counts_words_and_ignores_punctuation():
    assert line_syllables("We run the night, we own the street") == 8
    assert lines_of("[Verse 1]\nline one\n\n  line two  \n") == ["line one", "line two"]


def test_a_fitting_verse_is_fine():
    text = "\n".join(["We run the night and we never look back"] * 8)
    r = check_section("verse1", text, bars=8, bpm=140)
    assert r["findings"] == [] and r["ok"] and r["lines"] == 8 and 8 <= r["per_bar"] <= 11


def test_too_many_words_for_the_bars_is_flagged():
    line = "I was walking down the street thinking about everything I ever wanted"
    r = check_section("verse1", "\n".join([line] * 4), bars=4, bpm=150)
    assert not r["ok"] and "too dense" in r["findings"][0]


def test_sparse_and_unevenly_divided_lyrics_are_flagged():
    assert "sparse" in check_section("hook", "yeah", 8, 90)["findings"][0]
    uneven = check_section("verse1", "\n".join(["we run the night right now"] * 3), 8, 120)
    assert any("divide evenly" in f for f in uneven["findings"])
    assert check_section("verse1", "", 8, 120)["findings"] == ["no lyrics"]


def test_a_song_checks_only_sections_with_lyrics_and_names_unknown_ones():
    sections = [{"label": "intro", "bars": 4}, {"label": "verse1", "bars": 8}]
    out = check_song(sections, {"verse1": "\n".join(["we run the night"] * 8), "bridge": "x"}, 140)
    assert [r["section"] for r in out["sections"]] == ["verse1"]
    assert out["unknown_sections"] == ["bridge"] and out["needs_work"] == []
