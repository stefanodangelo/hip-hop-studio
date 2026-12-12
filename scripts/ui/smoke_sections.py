"""Studio Sections panel: fix where sections start, rename one, then rearrange with smoothed joins."""

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8123"
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.get_by_text("Make a beat from a brief").wait_for()
    pg.get_by_role("button", name="+ New beat").first.click()
    pg.get_by_role("dialog").get_by_role("button", name="Trap", exact=True).click()
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.select_option("select[aria-label='Start from a layout']", "short_32")  # intro 4, verse 8, hook 8, verse 8, outro 4
    pg.get_by_role("button", name="Make song", exact=False).click()
    pg.wait_for_function(
        "document.querySelectorAll('.take audio').length >= 1 && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=120000,
    )
    pg.get_by_role("button", name="Edit", exact=True).click()
    panel = pg.get_by_role("region", name="Sections")
    panel.wait_for()

    # the intro really runs 8 bars: the verse after it gives up 4
    panel.get_by_label("Bars in section 1").fill("8")
    assert panel.get_by_label("Bars in section 2").input_value() == "4"
    assert panel.get_by_role("button", name="Move section 3 up").is_disabled()  # one kind of change at a time
    panel.get_by_label("Name of section 3").fill("Big hook")
    panel.get_by_role("button", name="Save sections").click()
    pg.get_by_role("button", name="Select verse, bars 9 to 12").wait_for()
    assert pg.get_by_role("button", name="Select hook, bars 13 to 20").inner_text().startswith("Big hook")
    assert pg.locator(".history > span").count() == 0  # no new version: only the map changed

    # hook before the verse, with the joins smoothed
    panel.get_by_role("button", name="Move section 3 up").click()
    assert panel.get_by_label("Bars in section 2").is_disabled()
    assert panel.get_by_text("Smooth the joins").is_visible()
    pg.screenshot(path="/tmp/sec1_order.png", full_page=True)
    panel.get_by_role("button", name="Rearrange the song").click()
    pg.wait_for_function(
        "document.querySelector('.history') && document.querySelector('.history').innerText.includes('Rearrange sections')",
        timeout=120000,
    )
    pg.get_by_role("button", name="Select hook, bars 9 to 16").wait_for()
    pg.get_by_role("button", name="Select verse, bars 17 to 20").wait_for()
    assert pg.locator(".pending").count() == 0
    pg.screenshot(path="/tmp/sec2_done.png", full_page=True)

    # + on the hook: a second, new hook after it makes the song 40 bars
    pg.get_by_role("button", name="Add a section after Big hook at bar 9").click()
    form = pg.get_by_role("group", name="Add a section")
    assert "32 → 40" in form.inner_text(), form.inner_text()
    form.get_by_role("button", name="Add the section").click()
    pg.wait_for_function(
        "document.querySelector('.history').innerText.includes('Add a section')", timeout=120000
    )
    pg.get_by_role("button", name="Select hook, bars 17 to 24").wait_for()
    pg.get_by_role("button", name="Select outro, bars 37 to 40").wait_for()
    pg.screenshot(path="/tmp/sec3_added.png", full_page=True)

    # − on the new hook takes it out again
    pg.once("dialog", lambda d: d.accept())
    pg.get_by_role("button", name="Remove Hook at bar 17").click()
    pg.wait_for_function(
        "document.querySelector('.history').innerText.includes('Remove a section')", timeout=120000
    )
    pg.get_by_role("button", name="Select outro, bars 29 to 32").wait_for()

    pg.set_viewport_size({"width": 390, "height": 900})
    width = pg.evaluate("document.documentElement.scrollWidth")
    assert width <= 392, width
    assert not errors, errors
    print("SECTIONS OK")
    b.close()
