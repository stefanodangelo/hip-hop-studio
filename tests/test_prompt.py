import pytest
from pydantic import ValidationError

from hiphop_studio.banned import GLOBAL_BANNED, banned_for, filter_text, find_banned
from hiphop_studio.brief import Brief
from hiphop_studio.features import unsupported
from hiphop_studio.phrases import (
    BACKBEAT_PHRASE,
    BASS_PHRASE,
    DRUM_TEXTURE,
    GENRE_PHRASE,
    HATS_PHRASE,
    INSTRUMENTS,
    KEY_COLOUR_PHRASE,
    PRESETS,
    PRODUCTION_PHRASE,
    SOUL_KEY_COLOUR_PHRASE,
    feel_phrase,
    groove_phrase,
)
from hiphop_studio.prompt import SKETCH_BARS, build_prompt, key_for, preset_brief

SUBGENRES = list(PRESETS)


def all_phrases(subgenre: str) -> list[str]:
    out = [GENRE_PHRASE[subgenre], PRODUCTION_PHRASE[subgenre], DRUM_TEXTURE.get(subgenre, "")]
    out += [*BACKBEAT_PHRASE.values(), *HATS_PHRASE.values(), *BASS_PHRASE.values()]
    out += [*KEY_COLOUR_PHRASE.values(), *SOUL_KEY_COLOUR_PHRASE.values()]
    out += [groove_phrase(s) for s in (0, 20, 60)]
    out += [
        feel_phrase(140, f, b)
        for f in ("normal", "half_time", "double_time")
        for b in ("clap", "snare")
    ]
    out += [d.for_subgenre(subgenre) for d in INSTRUMENTS.values()]
    return out


@pytest.mark.parametrize("subgenre", SUBGENRES)
def test_every_phrase_passes_the_filter(subgenre):
    for phrase in all_phrases(subgenre):
        assert find_banned(phrase, subgenre) == [], (subgenre, phrase)


@pytest.mark.parametrize("subgenre", SUBGENRES)
def test_every_preset_builds_a_clean_caption(subgenre):
    brief = preset_brief(subgenre)
    p = build_prompt(brief)
    assert find_banned(p.caption, subgenre) == []
    assert f"{brief.bpm} BPM" in p.caption and p.caption.endswith("instrumental, no vocals")
    assert p.lyrics == "[Instrumental]" and p.key.endswith(("minor", "major"))
    assert 10 <= p.duration_s <= 60


def test_every_instrument_builds_in_every_subgenre():
    for sub in SUBGENRES:
        for inst in INSTRUMENTS:
            b = preset_brief(sub).model_copy(update={"instruments": [inst], "lead": inst})
            assert find_banned(build_prompt(b).caption, sub) == [], (sub, inst)


def test_presets_match_the_plan_table():
    t = PRESETS["trap"]
    assert (t.bpm, t.feel, t.key_colour) == (140, "half_time", "dark_minor")
    assert t.hats == ("sixteenths", "triplet_rolls") and t.bass808 == ("long", "sliding")
    assert PRESETS["drill_uk"].bpm == 142 and PRESETS["drill_uk"].bass808 == ("sliding",)
    assert PRESETS["boom_bap"].swing == 58 and PRESETS["boom_bap"].bass808 == ("none",)
    assert PRESETS["lofi"].bpm == 82 and PRESETS["melodic_trap"].bpm == 150
    assert preset_brief("trap").instruments == ["bells", "piano", "pad"]
    assert preset_brief("drill_uk").instruments == ["pizzicato", "piano", "choir"]
    assert preset_brief("boom_bap").instruments == ["piano", "horn_section", "strings_section"]
    assert preset_brief("lofi").instruments == ["rhodes", "guitar_nylon", "flute"]
    assert preset_brief("west_coast").instruments == ["synth_lead", "rhodes"]


def test_plan_examples_for_instruments():
    drill = preset_brief("drill_uk").model_copy(
        update={"instruments": ["strings_section"], "lead": "strings_section"}
    )
    assert "staccato orchestral strings, dark" in build_prompt(drill).caption
    bb = preset_brief("boom_bap").model_copy(
        update={"instruments": ["strings_section"], "lead": "strings_section"}
    )
    assert "warm sampled string section" in build_prompt(bb).caption


def test_tempo_phrase_from_plan():
    assert "140 BPM, half-time feel, clap on beat 3" in build_prompt(preset_brief("trap")).caption


def test_lead_is_described_as_lead_and_others_as_backing():
    c = build_prompt(preset_brief("trap")).caption
    assert "lead: sparse dark bell melody" in c
    assert c.count("backing:") == 2


def test_caption_is_deterministic():
    b = preset_brief("trap")
    assert build_prompt(b).caption == build_prompt(b.model_copy(update={"seed": 99})).caption


def test_swing_never_appears_as_a_word():
    for swing in (0, 30, 58, 65):
        c = build_prompt(preset_brief("boom_bap").model_copy(update={"swing": swing})).caption
        assert "swing" not in c.lower() and "swung" not in c.lower()


def test_free_text_is_filtered_and_reported():
    b = preset_brief("trap").model_copy(
        update={"notes": "playful music box melody, lots of reverb, super cheerful"}
    )
    p = build_prompt(b)
    assert p.removed == ["playful", "music box", "cheerful"]
    assert "playful" not in p.caption and "lots of reverb" in p.caption


def test_filter_text_edge_cases():
    assert filter_text("", "trap") == ("", [])
    assert filter_text("dark and gritty", "trap") == ("dark and gritty", [])
    assert filter_text("happy, magical", "trap") == ("", ["happy", "magical"])
    # word boundaries: "kidnapped" and "toyota" are not banned
    assert find_banned("kidnapped toyota", "trap") == []
    # dark families also drop swing words; soul families keep them
    assert find_banned("jazzy swing", "trap") == ["jazzy", "swing"]
    assert find_banned("jazzy swing", "boom_bap") == []


def test_banned_lists_cover_the_known_failures():
    for w in ("mario", "music box", "eerie", "chiptune", "glockenspiel", "video game"):
        assert w in GLOBAL_BANNED
    assert "swing" in banned_for("trap") and "swing" not in banned_for("boom_bap")


def test_key_for_follows_colour_and_root():
    assert key_for(preset_brief("trap")) == "F minor"
    assert key_for(preset_brief("lofi")) == "F major"
    b = preset_brief("trap").model_copy(update={"key_root": "G#"})
    assert key_for(b) == "G# minor"
    assert key_for(Brief(subgenre="west_coast", key_colour="dark_minor")) == "G minor"


def test_sketch_length_is_sixteen_bars():
    p = build_prompt(preset_brief("trap"))
    assert SKETCH_BARS == 16 and p.duration_s == pytest.approx(16 * 4 * 60 / 140, abs=0.01)


@pytest.mark.parametrize(
    "update,msg",
    [
        ({"instruments": ["piano", "pad", "bells", "organ"]}, "at most 3"),
        ({"instruments": ["piano", "piano"]}, "once"),
        ({"instruments": ["kazoo"]}, "unknown"),
        ({"instruments": ["piano"], "lead": "pad"}, "lead"),
        ({"hats": []}, "one or two"),
        ({"hats": ["eighths", "eighths"]}, "one or two"),
        ({"bass808": ["none", "long"]}, "cannot be combined"),
        ({"bass808": []}, "at least one"),
        ({"bpm": 20}, "greater than or equal"),
        ({"takes": 9}, "less than or equal"),
        ({"swing": 90}, "less than or equal"),
    ],
)
def test_brief_validation(update, msg):
    with pytest.raises(ValidationError, match=msg):
        Brief(**update)


def test_lead_defaults_to_first_instrument():
    assert Brief(instruments=["pad", "piano"]).lead == "pad"
    assert Brief(instruments=[]).lead is None


def test_later_release_inputs_are_stored_but_refused():
    b = Brief(
        vocals={"layers": ["lead"], "voice": "raspy"}, sample={"mode": "generate"}, engine="minimax"
    )
    assert len(unsupported(b)) == 2
    assert unsupported(Brief()) == []
