"""Every tour step is checked against the screen before anyone sees it."""

from __future__ import annotations

import pytest

from hiphop_studio.guide.models import Anchor, Option
from hiphop_studio.guide.tour import check_tour, clip_words, match_option

from .guide_fakes import choice, kiln_ui


def run(steps, **kw):
    return check_tour(steps, kiln_ui(**kw).anchors, 7)


def step(target, action="look", value=None, **kw):
    return {"target": target, "action": action, "value": value, "title": "T", "body": "B", **kw}


@pytest.mark.parametrize(
    "said, meant",
    [
        ("slow", "Slow"),
        ("SLOW ", "Slow"),
        ("cone-6", "Cone 6"),
        ("cone6", "Cone 6"),
        ("Cone 6 (mid range)", "Cone 6"),
        ("Cone 66", "Cone 6"),  # one slip of a key still names one option
        ("fastest possible", "Fast"),
    ],
)
def test_a_value_spelled_differently_is_matched_to_the_option(said, meant):
    assert match_option(said, ["Cone 04", "Cone 6", "Cone 10", "Slow", "Fast"]) == meant


@pytest.mark.parametrize("said", ["", "glacial", "cone"])
def test_a_value_that_is_no_option_matches_nothing(said):
    # "cone" alone is a prefix of three options, so it names none of them
    assert match_option(said, ["Cone 04", "Cone 6", "Cone 10", "Slow", "Fast"]) is None


def test_a_good_tour_passes_with_values_in_the_apps_own_words():
    result = run(
        [step("ramp", "choose", "slow"), step("cone", "choose", "cone 04"), step("start", "click")]
    )
    assert [(s.target, s.action, s.value) for s in result.steps] == [
        ("ramp", "choose", "Slow"),
        ("cone", "choose", "Cone 04"),
        ("start", "click", None),
    ]
    assert result.issues == []


def test_a_control_that_is_not_on_the_screen_is_dropped_and_reported():
    result = run([step("ghost", "look"), step("ramp", "look")])
    assert [s.target for s in result.steps] == ["ramp"]
    assert result.issues[0].code == "unknown_target" and result.issues[0].retryable


def test_a_value_that_is_no_option_drops_the_step_and_says_what_is_allowed():
    result = run([step("ramp", "choose", "Glacial")])
    assert result.steps == []
    assert "Slow, Normal, Fast" in result.issues[0].message and result.issues[0].retryable


def test_the_action_is_fixed_to_what_the_control_allows():
    result = run(
        [
            step("ramp", "click", "Fast"),  # an option group is chosen from, not clicked
            step("hold", "choose", "30"),  # a slider is set
            step("start", "choose", "x"),  # a button is clicked
            step("ramp", "click"),  # nothing to choose: only explain
            step("hold", "set"),  # no value: only explain
        ]
    )
    assert [(s.action, s.value) for s in result.steps] == [
        ("choose", "Fast"),
        ("set", "30"),
        ("click", None),
        ("look", None),
        ("look", None),
    ]


def test_numbers_are_read_from_text_and_kept_inside_the_range():
    result = run(
        [step("hold", "set", "about 45 min"), step("hold", "set", "500"), step("hold", "set", "-4")]
    )
    assert [s.value for s in result.steps] == ["45", "120", "0"]
    assert run([step("hold", "set", "lots")]).issues[0].code == "bad_value"


def test_a_control_that_already_has_the_value_is_marked():
    result = run([step("ramp", "choose", "Normal"), step("hold", "set", "10")])
    assert [s.already for s in result.steps] == [True, True]


def test_a_locked_control_is_explained_not_changed():
    anchors = kiln_ui().anchors
    anchors[2] = anchors[2].model_copy(
        update={"enabled": False, "disabled_reason": "Set by the preset."}
    )
    result = check_tour([step("hold", "set", "30", body="Minutes at peak.")], anchors, 7)
    (s,) = result.steps
    assert (s.action, s.value, s.locked) == ("look", None, True)
    assert s.body.startswith("Locked right now: Set by the preset.")


def test_a_disabled_option_cannot_be_chosen():
    anchor = Anchor(
        id="mode",
        label="Mode",
        kind="choice",
        options=[Option(label="A", selected=True), Option(label="B", disabled=True)],
    )
    (s,) = check_tour([step("mode", "choose", "B")], [anchor], 7).steps
    assert s.locked and s.action == "look"


def test_the_same_step_twice_is_shown_once():
    result = run([step("ramp", "choose", "Fast"), step("ramp", "choose", "fast")])
    assert len(result.steps) == 1 and result.issues[0].code == "duplicate"
    assert not result.issues[0].retryable


def test_several_options_of_one_group_are_separate_steps():
    anchor = choice("hats", "Hi-hats", "8ths", "16ths", "Rolls", kind="multi", selected="8ths")
    result = check_tour(
        [step("hats", "choose", "16ths"), step("hats", "choose", "Rolls")], [anchor], 7
    )
    assert [s.value for s in result.steps] == ["16ths", "Rolls"]


def test_a_tour_ends_at_a_step_that_leaves_the_screen():
    result = run([step("ramp", "look"), step("step.glaze", "click"), step("hold", "look")])
    assert [s.target for s in result.steps] == ["ramp", "step.glaze"]
    assert result.continues_on == "Glaze"


def test_pointing_at_the_current_screens_own_tab_does_not_end_the_tour():
    result = run([step("step.firing", "click"), step("ramp", "look")])
    assert [s.target for s in result.steps] == ["step.firing", "ramp"]
    assert result.continues_on is None


def test_text_is_cut_to_card_size_and_shapes_default_by_control():
    long_body = " ".join(["word"] * 80)
    (s,) = run(
        [step("ramp", "look", title="one two three four five six seven eight", body=long_body)]
    ).steps
    assert len(s.title.split()) == 6 and len(s.body.split()) <= 41
    assert s.shape == "circle"
    (s,) = run([step("start", "click", shape="box")]).steps
    assert s.shape == "box"
    (s,) = run([step("start", "click")]).steps
    assert s.shape == "arrow"


def test_at_most_the_maximum_number_of_steps_is_kept():
    many = [step("ramp", "choose", v) for v in ("Slow", "Normal", "Fast")] * 1
    many += [step("cone", "choose", v) for v in ("Cone 04", "Cone 6", "Cone 10")]
    assert len(check_tour(many, kiln_ui().anchors, 4).steps) == 4


@pytest.mark.parametrize("junk", [None, "text", {"a": 1}, [None, 3, "x"], []])
def test_anything_that_is_not_a_list_of_steps_gives_no_tour(junk):
    assert run(junk).steps == []


def test_clip_words_prefers_the_end_of_a_sentence():
    text = "First sentence is here. " + "more " * 30
    assert clip_words(text, 8) == "First sentence is here."
