"""Import a song, check the grid, land on Edit, rearrange, bring in vocals, add ad-libs.

    python scripts/ui/smoke_import.py <record.wav> [screenshot folder]

The record is a finished song with singing in it; make one with
`python scripts/ui/make_record.py record.wav`."""

import re
import sys

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8123"
RECORD = sys.argv[1]
SHOTS = sys.argv[2] if len(sys.argv) > 2 else "/tmp"


def settled(pg):
    """No edit is being made any more, and none failed."""
    pg.wait_for_function("document.querySelectorAll('.pending').length === 0", timeout=120000)


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.get_by_role("button", name="+ New beat").first.click()
    pane = pg.get_by_role("dialog")
    pane.get_by_role("button", name="Import a song").click()
    pane.get_by_label("Song file").set_input_files(RECORD)
    pane.get_by_role("button", name="Upload and check the grid").click()
    pane.get_by_text(re.compile(r"^About .* first bar at")).wait_for(timeout=60000)
    expect(pane.get_by_label("BPM", exact=True)).to_have_value(re.compile(r"^9[12]"))
    assert pg.request.get(BASE + pane.get_by_label("Grid preview").get_attribute("src")).ok
    pane.get_by_label("BPM", exact=True).fill("92")
    pane.get_by_label("First bar at").fill("0.4")
    pg.screenshot(path=f"{SHOTS}/import1_grid.png")
    pane.get_by_role("button", name="Import", exact=True).click()

    # it lands on Edit by itself once the import is done
    pg.get_by_role("tab", name="Vocals").wait_for(timeout=180000)
    pg.get_by_role("tab", name="Vocals").click()
    pg.get_by_role("region", name="Bring in vocals").wait_for()
    pg.get_by_role("button", name=re.compile(r"^Select \w+, bars 1 to")).wait_for()
    pg.screenshot(path=f"{SHOTS}/import2_edit.png", full_page=True)
    assert pg.get_by_text("Lead", exact=True).count() > 0

    # the same record as the rapper's song: it is on this beat, a bar further along
    vocals = pg.get_by_role("region", name="Bring in vocals")
    vocals.get_by_label("Upload a file with vocals").set_input_files(RECORD)
    vocals.get_by_text(re.compile("lines up at bar 2")).wait_for(timeout=60000)
    pg.screenshot(path=f"{SHOTS}/import3_vocals.png", full_page=True)
    vocals.get_by_role("button", name="Isolate and place").click()
    pg.get_by_role("button", name=re.compile("^Undo Vocals from")).wait_for(timeout=120000)
    settled(pg)
    expect(vocals.get_by_text("Isolating the vocals")).to_have_count(0)

    # ad-libs over the voice
    pg.get_by_role("button", name="History").click()
    pg.locator(".history").wait_for()
    pg.get_by_role("tab", name="Selection").click()
    pg.get_by_role("button", name=re.compile(r"^Select \w+, bars 1 to")).click()
    pg.get_by_label("To bar", exact=True).fill("12")
    pg.get_by_role("button", name="More ad-libs", exact=True).click()
    pg.get_by_role("button", name="Apply", exact=True).click()
    pg.get_by_role("button", name="Undo More ad-libs").wait_for(timeout=120000)

    # the last section goes first; an imported song is joined with a crossfade unless asked
    last = pg.locator(".s-body").last
    last.focus()
    pg.keyboard.press("Alt+ArrowLeft")
    order = pg.get_by_role("group", name="New order")
    order.wait_for()
    assert not order.get_by_role("checkbox").is_checked()
    order.get_by_role("button", name="Rearrange the song").click()
    pg.get_by_role("button", name="Undo Rearrange sections").wait_for(timeout=120000)
    settled(pg)
    pg.screenshot(path=f"{SHOTS}/import4_rearranged.png", full_page=True)

    pg.get_by_role("button", name="Takes", exact=True).click()
    pg.get_by_text("Imported from").wait_for()
    assert pg.get_by_role("button", name=re.compile("^Make ")).count() == 0
    pg.screenshot(path=f"{SHOTS}/import5_takes.png")
    assert not errors, errors
    print("import smoke passed")
    b.close()
