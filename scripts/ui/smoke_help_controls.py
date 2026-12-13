"""Browser smoke for "Do it for me": every kind of control the guide can set (number, slider,
dropdown, checkbox, chips, one-of-few buttons, text) must really change the app's own state.

Needs scripts/ui/run_fake_app.py started with HHS_UI_HELP_REPLY=/tmp/help_reply.json."""

import json
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8123"
STEPS = [
    ("bpm", "set", "90", "BPM"),
    ("swing", "set", "40", "Swing"),
    ("key", "choose", "A", "Key"),
    ("chordLock", "choose", "on", "Chord lock"),
    ("hats", "choose", "8ths", "Hi-hats"),
    ("feel", "choose", "Double-time", "Feel"),
    ("notes", "set", "lots of reverb", "Extra notes"),
]
json.dump(
    {
        "plan": "",
        "answer": "Seven settings.",
        "tour": [
            {"target": t, "action": a, "value": v, "title": name, "body": f"Set {name}."}
            for t, a, v, name in STEPS
        ],
        "sources": [],
    },
    open("/tmp/help_reply.json", "w"),
)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.get_by_text("Make a beat from a brief").wait_for()
    pg.get_by_role("button", name="+ New beat").first.click()
    pg.get_by_role("dialog").get_by_role("button", name="Trap", exact=True).click()
    pg.get_by_text("Style", exact=True).first.wait_for()

    pg.keyboard.press("?")  # the shortcut opens the drawer
    box = pg.get_by_label("Your question")
    box.wait_for()
    box.fill("set everything")
    box.press("Enter")
    pop = pg.locator(".driver-popover.guide-popover")
    pop.wait_for(timeout=20000)
    pg.wait_for_timeout(600)
    pop.get_by_role("button", name="Show me").click()

    for i, (target, _action, _value, name) in enumerate(STEPS, start=2):
        pop.locator(".driver-popover-progress-text").filter(has_text=f"{i} of").wait_for()
        pg.wait_for_timeout(500)
        assert pop.locator(".driver-popover-title").inner_text() == name
        status = pop.locator(".guide-status").inner_text()
        print(f"{name}: {status}")
        pop.locator(".guide-do").click()
        pop.locator(".guide-status.ok").wait_for(timeout=3000)
        # the app itself must now show the value, not only the guide's reading of it
        if target == "bpm":
            assert pg.locator("input[type=number]").first.input_value() == "90"
        if target == "swing":
            assert pg.get_by_text("Swing 40%").count() == 1
        if target == "key":
            assert pg.locator("select").first.input_value() == "A"
        if target == "chordLock":
            assert pg.get_by_label("Lock the progression").is_checked()
        if target == "hats":
            assert pg.get_by_role("button", name="8ths", exact=True).get_attribute("aria-pressed") == "true"
        if target == "feel":
            assert pg.get_by_role("radio", name="Double-time").get_attribute("aria-checked") == "true"
        if target == "notes":
            assert pg.locator("textarea").first.input_value() == "lots of reverb"
        pg.screenshot(path=f"/tmp/helpc_{i}_{target}.png")
        pg.wait_for_timeout(900)  # it moves on by itself

    # the last step finishing ends the tour and brings the drawer back
    pg.get_by_role("dialog", name="Help").wait_for(timeout=5000)
    assert pg.locator(".driver-popover").count() == 0
    assert pg.locator(".guide-marks path[d]").count() == 0, "marks are cleared"

    # the settings were saved to the song, not only shown
    pg.wait_for_timeout(1500)
    pg.reload()
    pg.get_by_text("Trap beat").first.wait_for()
    pg.get_by_role("button", name="Edit brief").first.click()
    assert pg.locator("input[type=number]").first.input_value() == "90"
    print("saved with the song")

    errs = [e for e in errors if "favicon" not in e and "404" not in e]
    print("console errors:", errs)
    b.close()
    sys.exit(1 if errs else 0)
