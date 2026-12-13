"""The help service end to end, with a scripted model and a wiki about kilns.

The app in these tests has nothing to do with music on purpose: the assistant must work for any
wiki and any set of controls."""

from __future__ import annotations

import dataclasses

import pytest

from hiphop_studio.config import Settings
from hiphop_studio.guide import Busy, HelpService, LlmError
from hiphop_studio.guide.models import Anchor, AskRequest, Continuation
from hiphop_studio.guide.prompt import MAX_EXCERPTS_TOTAL

from .guide_fakes import ScriptedLlm, kiln_ui, write_wiki


@pytest.fixture
def wiki(tmp_path):
    return write_wiki(tmp_path / "wiki")


def make(wiki, llm, **kw) -> HelpService:
    settings = dataclasses.replace(
        Settings(), help_wiki_dir=wiki, help_wiki_url="https://example.test/wiki", **kw
    )
    return HelpService(settings, llm)


def ask(service, question, ui=None, **kw):
    return service.ask(AskRequest(question=question, ui=ui or kiln_ui(), **kw))


GOOD = {
    "plan": "slow ramp, then start",
    "answer": "A slow ramp heats thick pieces gently, which prevents cracks.",
    "tour": [
        {
            "target": "ramp",
            "action": "choose",
            "value": "slow",
            "title": "Slow the ramp",
            "body": "A slow ramp is gentler on thick pieces.",
        },
        {"target": "start", "action": "click", "title": "Start", "body": "Begin the firing."},
    ],
    "sources": ["firing#slow-or-fast"],
}


def test_a_question_the_wiki_cannot_answer_never_reaches_the_model(wiki):
    llm = ScriptedLlm()
    res = ask(make(wiki, llm), "how do I cook pasta")
    assert res.mode == "not_covered" and "doesn't cover" in res.answer
    assert llm.calls == [] and res.tour == [] and res.sources == []


def test_a_good_answer_becomes_a_tour_with_values_in_the_apps_words(wiki):
    llm = ScriptedLlm(GOOD)
    res = ask(make(wiki, llm), "how do I stop thick pots from cracking?")
    assert res.mode == "tour" and res.model == "scripted-1b"
    assert [(s.target, s.action, s.value) for s in res.tour] == [
        ("ramp", "choose", "Slow"),
        ("start", "click", None),
    ]
    assert res.answer.startswith("A slow ramp") and res.notes == []
    assert [s.url for s in res.sources] == ["https://example.test/wiki/Firing#slow-or-fast"]
    assert res.ms >= 0


def test_the_model_is_told_what_is_on_screen_and_what_the_wiki_says(wiki):
    llm = ScriptedLlm(GOOD)
    ui = kiln_ui(facts=["The kiln is empty."])
    ask(make(wiki, llm), "how do I stop thick pots from cracking?", ui)
    (call,) = llm.calls
    user = call["user"]
    assert "QUESTION\nhow do I stop thick pots from cracking?" in user
    assert "SCREEN: Firing" in user and "- The kiln is empty." in user
    assert "[firing#slow-or-fast] Firing > Slow or fast" in user
    assert "Ramp: Slow; Degrees per hour: 50" in user
    assert "ramp | choice | Ramp speed | options (* = on now): Slow / Normal* / Fast" in user
    assert "hold | slider | Hold time | now: 10 (0 to 120)" in user
    assert "[Schedule]" in user
    assert "step.firing | nav | Firing | YOU ARE HERE" in user  # the open screen is marked
    assert len(user) < MAX_EXCERPTS_TOTAL + 4000


def test_the_schema_only_allows_controls_and_excerpts_that_are_in_the_prompt(wiki):
    llm = ScriptedLlm(GOOD)
    ask(make(wiki, llm), "how do I stop thick pots from cracking?")
    schema = llm.calls[0]["schema"]
    steps = schema["properties"]["tour"]["items"]["properties"]
    assert steps["target"]["enum"] == ["ramp", "cone", "hold", "start", "step.glaze", "step.firing"]
    assert set(schema["properties"]["sources"]["items"]["enum"]) >= {"firing#slow-or-fast"}
    assert schema["properties"]["tour"]["maxItems"] == 7
    assert schema["required"][:2] == ["plan", "answer"]


def test_a_wrong_value_is_asked_again_with_the_problem_spelled_out(wiki):
    bad = {**GOOD, "tour": [{**GOOD["tour"][0], "value": "Glacial"}, GOOD["tour"][1]]}
    llm = ScriptedLlm(bad, GOOD)
    res = ask(make(wiki, llm), "how do I stop thick pots from cracking?")
    assert len(llm.calls) == 2
    assert "previous answer had problems" in llm.calls[1]["user"]
    assert "step 1 (ramp)" in llm.calls[1]["user"] and "Slow, Normal, Fast" in llm.calls[1]["user"]
    assert res.mode == "tour" and [s.value for s in res.tour] == ["Slow", None]
    assert res.notes == []


def test_a_step_that_stays_wrong_after_the_retry_is_left_out_and_the_person_is_told(wiki):
    bad = {**GOOD, "tour": [{**GOOD["tour"][0], "value": "Glacial"}, GOOD["tour"][1]]}
    llm = ScriptedLlm(bad, bad)
    res = ask(make(wiki, llm), "how do I stop thick pots from cracking?")
    assert len(llm.calls) == 2  # one retry, never a loop
    assert [s.target for s in res.tour] == ["start"]
    assert res.notes == ["Left out 1 step that did not fit."]


def test_the_retry_is_not_taken_if_it_is_worse(wiki):
    llm = ScriptedLlm(
        {**GOOD, "tour": [{**GOOD["tour"][0], "value": "Glacial"}, GOOD["tour"][1]]},
        {**GOOD, "tour": []},
    )
    res = ask(make(wiki, llm), "how do I stop thick pots from cracking?")
    assert [s.target for s in res.tour] == ["start"]


def test_when_no_step_survives_the_answer_stands_alone(wiki):
    junk = {**GOOD, "tour": [{"target": "ghost", "action": "look", "title": "x", "body": "y"}]}
    res = ask(make(wiki, ScriptedLlm(junk, junk)), "how do I stop thick pots from cracking?")
    assert res.mode == "answer" and res.tour == [] and res.answer.startswith("A slow ramp")


def test_a_screen_with_nothing_to_point_at_gets_no_tour_and_no_retry(wiki):
    llm = ScriptedLlm(GOOD)
    res = ask(make(wiki, llm), "how do I stop thick pots from cracking?", kiln_ui(anchors=[]))
    assert res.mode == "answer" and len(llm.calls) == 1
    assert "tour" not in llm.calls[0]["schema"]["properties"]


def test_when_the_model_is_down_the_wiki_answers_in_its_own_words(wiki):
    llm = ScriptedLlm(LlmError("The help model is not running at http://x."))
    res = ask(make(wiki, llm), "how do I stop thick pots from cracking?")
    assert res.mode == "search" and res.tour == []
    assert res.answer.startswith("The help model is not running at http://x. Here is what")
    assert "slow ramp is gentler" in res.answer.lower()
    assert res.sources and res.sources[0].url


def test_a_tour_that_leaves_the_screen_says_where_it_goes(wiki):
    reply = {
        **GOOD,
        "tour": [
            GOOD["tour"][0],
            {
                "target": "step.glaze",
                "action": "click",
                "title": "Glaze next",
                "body": "Plan the glaze.",
            },
        ],
    }
    res = ask(make(wiki, ScriptedLlm(reply)), "how do I stop thick pots from cracking?")
    assert res.continues_on == "Glaze" and res.tour[-1].target == "step.glaze"


def test_the_rest_of_a_tour_is_asked_for_on_the_new_screen(wiki):
    llm = ScriptedLlm(GOOD)
    ui = kiln_ui(screen="glaze", screen_label="Glaze")
    ask(
        make(wiki, llm),
        "ignored when continuing",
        ui,
        continuation=Continuation(goal="how do I get a glossy glaze", done=["Slow the ramp"]),
    )
    user = llm.calls[0]["user"]
    assert "QUESTION\nhow do I get a glossy glaze" in user
    assert "Steps already shown: Slow the ramp" in user
    assert "[glaze#matte-or-glossy]" in user  # the goal, not the placeholder, drove the search


def test_too_many_controls_keeps_the_relevant_ones_and_the_navigation(wiki):
    many = [Anchor(id=f"c{i}", label=f"Control number {i}", kind="button") for i in range(150)]
    many += [
        Anchor(id="ramp", label="Ramp speed", kind="button", purpose="How fast it heats."),
        Anchor(id="step.glaze", label="Glaze", kind="nav"),
    ]
    llm = ScriptedLlm({"plan": "", "answer": "ok", "tour": [], "sources": []})
    ask(make(wiki, llm), "what ramp speed prevents cracks", kiln_ui(anchors=many))
    listed = llm.calls[0]["schema"]["properties"]["tour"]["items"]["properties"]["target"]["enum"]
    assert len(listed) == 70 and "ramp" in listed and "step.glaze" in listed


def test_a_page_added_while_the_app_runs_is_found_without_a_restart(wiki):
    service = make(
        wiki, ScriptedLlm({"plan": "", "answer": "Polish it.", "tour": [], "sources": []})
    )
    assert ask(service, "how do I polish a plate").mode == "not_covered"
    (wiki / "Polish.md").write_text(
        "# Polishing\n\n## Plates\n\nTo polish a plate, burnish the leather-hard clay. " * 3,
        encoding="utf-8",
    )
    assert ask(service, "how do I polish a plate").mode == "answer"


def test_the_assistant_works_on_a_wiki_about_anything(tmp_path):
    other = write_wiki(
        tmp_path / "bikes",
        {
            "Gears.md": "# Gears\n\n## Shifting\n\nShift to an easier gear before a hill. "
            "Use the left lever for the front gears and the right for the rear. " * 2
        },
    )
    llm = ScriptedLlm({"plan": "", "answer": "Shift early.", "tour": [], "sources": []})
    res = ask(make(other, llm), "which lever shifts gears before a hill?")
    assert res.mode == "answer" and "gear" in llm.calls[0]["user"].lower()


def test_only_one_question_is_answered_at_a_time(wiki):
    service = make(wiki, ScriptedLlm(GOOD))
    assert service._busy.acquire(blocking=False)
    with pytest.raises(Busy):
        ask(service, "how do I stop thick pots from cracking?")
    service._busy.release()
    assert ask(service, "how do I stop thick pots from cracking?").mode == "tour"


def test_status_reports_wiki_and_model(wiki):
    status = make(wiki, ScriptedLlm()).status()
    assert status["enabled"] and status["wiki"]["pages"] == 3 and status["wiki"]["chunks"] >= 4
    assert status["llm"] == {
        "provider": "scripted",
        "model": "scripted-1b",
        "device": "cpu",
        "reachable": True,
        "model_present": True,
        "detail": "",
    }
    off = make(wiki, ScriptedLlm(), help_enabled=False).status()
    assert off["enabled"] is False and off["llm"] is None
