import numpy as np
import pytest
from pydantic import ValidationError

from hiphop_studio.brief import Brief
from hiphop_studio.harmony import BY_ID, PROGRESSIONS, chord_names, options, prompt_phrase, ranked
from hiphop_studio.keycheck import harmony_check, relative_minor
from hiphop_studio.prompt import build_prompt

from .test_projects_keycheck_export import A_MINOR, C_MAJOR, SR, _progression


def test_progressions_are_ranked_for_darkness_not_smoothness():
    minor = ranked("minor")
    assert [p.dark for p in minor] == sorted((p.dark for p in minor), reverse=True)
    assert minor[0].id == "phrygian_vamp" and minor[-1].id == "pop_minor"
    assert {p.mode for p in PROGRESSIONS} == {"minor", "major"}
    assert (
        set(options()) == {"minor", "major"}
        and options()["minor"][0]["roman"] == "i - bII - i - bII"
    )


def test_chord_names_follow_the_key():
    assert chord_names("F minor", "phrygian_vamp") == ["Fm", "Gb", "Fm", "Gb"]
    assert chord_names("A minor", "harmonic_turn") == ["Am", "Dm", "F", "E"]
    assert chord_names("C major", "soul_loop") == ["C", "Am", "Dm", "G"]
    assert prompt_phrase("A minor", "phrygian_vamp") == (
        "chord progression Am - Bb - Am - Bb, one chord per bar"
    )


def test_the_lock_is_optional_and_validated():
    assert Brief().harmony.lock is False
    with pytest.raises(ValidationError, match="pick a chord progression"):
        Brief(harmony={"lock": True})
    with pytest.raises(ValidationError, match="pick a minor one"):
        Brief(harmony={"lock": True, "progression": "soul_loop"})
    with pytest.raises(ValidationError, match="unknown progression"):
        Brief(harmony={"progression": "nope"})
    ok = Brief(key_colour="soulful_major", harmony={"lock": True, "progression": "soul_loop"})
    assert ok.harmony.progression == "soul_loop"
    # an unlocked choice is only remembered, so changing the colour never fails
    Brief(key_colour="soulful_major", harmony={"lock": False, "progression": "phrygian_vamp"})


def test_the_lock_changes_the_caption_only_when_on():
    base = build_prompt(Brief(key_root="A")).caption
    assert "chord progression" not in base
    locked = build_prompt(Brief(key_root="A", harmony={"lock": True, "progression": "andalusian"}))
    assert "chord progression Am - G - F - E, one chord per bar" in locked.caption
    assert (
        build_prompt(
            Brief(key_root="A", harmony={"lock": False, "progression": "andalusian"})
        ).caption
        == base
    )


def test_every_progression_has_chords_in_every_key():
    for p in PROGRESSIONS:
        for root in ("C", "F#", "A#"):
            names = chord_names(f"{root} {p.mode}", p.id)
            assert len(names) == len(p.numerals) and all(names)
    assert BY_ID["pop_minor"].dark < BY_ID["phrygian_fall"].dark


def test_harmony_check_scores_minor_against_its_relative_major():
    minor = harmony_check(_progression(A_MINOR), SR, "A minor", "music")
    assert minor["verdict"] == "ok" and minor["lane"] == "music"
    assert minor["asked_score"] > minor["relative_score"] and "C major" in minor["message"]
    major = harmony_check(_progression(C_MAJOR), SR, "A minor", "music")
    assert major["verdict"] == "drift" and "C major" in major["message"]
    assert major["relative"] == "C major" and major["key"].endswith("major")
    asked_major = harmony_check(_progression(C_MAJOR), SR, "C major")
    assert asked_major["verdict"] == "ok" and asked_major["relative"] == "A minor"
    assert relative_minor("C") == "A"


def test_harmony_check_is_unsure_on_silence_and_says_so():
    r = harmony_check(np.zeros(SR * 2), SR, "F minor", "music")
    assert r["verdict"] == "unsure" and "No pitched sound" in r["message"]
