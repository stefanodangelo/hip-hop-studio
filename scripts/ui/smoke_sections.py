"""Studio section strip: drag a line to fix the map, drag a section to rearrange, + and − on hover."""

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8123"
BAR_W = 30


def drag(pg, loc, dx):
    box = loc.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    pg.mouse.move(x, y)
    pg.mouse.down()
    pg.mouse.move(x + dx, y, steps=12)
    pg.mouse.up()


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: errors.append(f"native dialog: {d.message}"))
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
    pg.get_by_role("button", name="Select intro, bars 1 to 4").wait_for()
    pg.get_by_role("button", name="History").click()
    # the timeline fits the bars to the window: read the bar width it chose
    BAR_W = float(pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.tl')).getPropertyValue('--bw'))"))
    assert pg.get_by_role("region", name="Sections").count() == 0  # no separate panel any more

    # the intro really runs 8 bars: drag the line after it 4 bars right, from the + in its middle
    drag(pg, pg.get_by_role("separator", name="Line between Intro and Verse, bar 5"), 4 * BAR_W)
    pg.get_by_role("button", name="Select verse, bars 9 to 12").wait_for()
    assert pg.get_by_role("group", name="Add a section").count() == 0  # a drag is not a tap on +
    assert pg.locator(".history > span").count() == 1  # still just the take: only the map changed

    # the arrow keys move a focused line a bar at a time
    pg.get_by_role("separator", name="Line between Verse and Hook, bar 13").focus()
    pg.keyboard.press("ArrowLeft")
    pg.get_by_role("button", name="Select hook, bars 12 to 20").wait_for()
    pg.keyboard.press("ArrowRight")
    pg.get_by_role("button", name="Select hook, bars 13 to 20").wait_for()
    pg.screenshot(path="/tmp/sec1_map.png", full_page=True)

    # drag the hook before the verse, then rebuild with the joins smoothed
    drag(pg, pg.get_by_role("button", name="Select hook, bars 13 to 20"), -6 * BAR_W)
    order = pg.get_by_role("group", name="New order")
    order.wait_for()
    assert "Intro → Hook → Verse → Verse → Outro" in order.inner_text(), order.inner_text()
    assert pg.get_by_role("button", name="Add a section at the start").is_disabled()  # one kind of change at a time
    pg.screenshot(path="/tmp/sec2_order.png", full_page=True)
    order.get_by_role("button", name="Rearrange the song").click()
    pg.wait_for_function(
        "document.querySelector('.history') && document.querySelector('.history').innerText.includes('Rearrange sections')",
        timeout=120000,
    )
    pg.get_by_role("button", name="Select hook, bars 9 to 16").wait_for()
    pg.get_by_role("button", name="Select verse, bars 17 to 20").wait_for()
    assert pg.locator(".pending").count() == 0

    # + shows on the line after the hook when hovered: a second, new hook makes the song 40 bars
    line = pg.get_by_role("separator", name="Line between Hook and Verse, bar 17")
    add = pg.get_by_role("button", name="Add a section after Hook at bar 9")
    opacity = "e => getComputedStyle(e).opacity"
    pg.mouse.move(5, 5)
    pg.wait_for_timeout(250)
    assert add.evaluate(opacity) == "0"
    line.hover()
    pg.wait_for_timeout(250)
    assert add.evaluate(opacity) == "1"
    grid = pg.locator(".tl-scroll").bounding_box()
    pg.screenshot(path="/tmp/sec2b_plus.png", clip={"x": grid["x"], "y": grid["y"] - 10, "width": grid["width"], "height": 130})
    add.click()
    form = pg.get_by_role("group", name="Add a section")
    assert "32 → 40" in form.inner_text(), form.inner_text()
    form.get_by_role("button", name="Add the section").click()
    pg.wait_for_function("document.querySelector('.history').innerText.includes('Add a section')", timeout=120000)
    pg.get_by_role("button", name="Select hook, bars 17 to 24").wait_for()
    pg.get_by_role("button", name="Select outro, bars 37 to 40").wait_for()
    pg.screenshot(path="/tmp/sec3_added.png", full_page=True)

    # − on the new hook asks first; Cancel keeps it, Remove takes it out
    pg.get_by_role("button", name="Select hook, bars 17 to 24").hover()
    grid = pg.locator(".tl-scroll").bounding_box()
    pg.screenshot(path="/tmp/sec3b_minus.png", clip={"x": grid["x"], "y": grid["y"] - 10, "width": grid["width"], "height": 130})
    pg.get_by_role("button", name="Remove Hook at bar 17").click()
    ask = pg.get_by_role("alertdialog", name="Remove this section?")
    assert "40 → 32" in ask.inner_text(), ask.inner_text()
    pg.screenshot(path="/tmp/sec4_confirm.png", full_page=True)
    ask.get_by_role("button", name="Cancel").click()
    assert ask.count() == 0
    assert pg.locator(".history").inner_text().count("Remove a section") == 0
    pg.get_by_role("button", name="Select hook, bars 17 to 24").hover()
    pg.get_by_role("button", name="Remove Hook at bar 17").click()
    ask.get_by_role("button", name="Remove").click()
    pg.wait_for_function("document.querySelector('.history').innerText.includes('Remove a section')", timeout=120000)
    pg.get_by_role("button", name="Select outro, bars 29 to 32").wait_for()

    pg.set_viewport_size({"width": 390, "height": 900})
    width = pg.evaluate("document.documentElement.scrollWidth")
    assert width <= 392, width
    assert not errors, errors
    print("SECTIONS OK")
    b.close()
