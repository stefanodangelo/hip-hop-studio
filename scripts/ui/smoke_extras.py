"""Browser smoke for R6: chord lock, MiniMax draft as lanes, move backing to Vocalisms, beat switch."""

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8123"

with sync_playwright() as p:
    b = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.get_by_text("Make a beat from a brief").wait_for()
    pg.get_by_role("button", name="+ New beat").first.click()
    pg.get_by_role("dialog").get_by_role("button", name="Trap", exact=True).click()

    # Chord lock: darkest progression first, mode follows the mood
    pg.get_by_label("Lock the progression").check()
    chips = pg.locator("button[title*='Phrygian vamp']")
    assert chips.count() == 1, "the darkest progression is listed"
    chips.click()
    assert pg.get_by_text("Phrygian vamp").count() >= 1
    pg.get_by_role("radio", name="Soulful major").click()
    assert pg.get_by_label("Lock the progression").is_checked() is False, "a minor lock is dropped"
    pg.get_by_role("radio", name="Dark minor").click()
    pg.get_by_label("Lock the progression").check()
    pg.screenshot(path="/tmp/e1_harmony.png", full_page=True)

    # Engine: MiniMax, with a sung lead so the draft has vocals to split
    pg.get_by_role("radio", name="MiniMax Music 3").click()
    pg.get_by_role("button", name="Lead", exact=True).click()
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.select_option("select[aria-label='Start from a layout']", "short_32")
    pg.get_by_text("Make vocals").first.wait_for()
    if not pg.locator("details.vsec:nth-of-type(2)[open]").count():
        pg.locator("details.vsec:nth-of-type(2) summary").click()
    pg.locator("input[aria-label='Lead on, section 2']").check()
    pg.locator("textarea[aria-label='Lead lyrics, section 2']").fill("first line\nsecond line")
    pg.get_by_role("button", name="Make song", exact=False).click()
    pg.wait_for_function(
        "document.querySelectorAll('.take').length >= 1 && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=180000,
    )
    card = pg.locator(".take").first.inner_text()
    assert "MiniMax draft, split into lanes" in card and "vocal match" in card, card
    assert "probably wrong" not in card, card
    assert "Harmony" in card or "sits in" in card or "leans" in card or "about the same" in card, card
    pg.screenshot(path="/tmp/e2_draft.png", full_page=True)

    # Studio: move backing to Vocalisms in the verse, no AI
    pg.get_by_role("button", name="Edit", exact=True).click()
    pg.get_by_text("Version to edit").first.wait_for()
    pg.get_by_role("button", name="Select verse, bars 5 to 12").click()
    pg.select_option("select[aria-label='Move to lane']", "vocalisms")
    pg.get_by_role("button", name="Move bars 5–12").click()
    pg.get_by_text("as a new take").first.wait_for(timeout=60000)

    # Split vocals and mute: a new version whose mix and export are the instrumental
    pg.get_by_role("button", name="Split vocals and mute").click()
    pg.get_by_text("Making a version with the vocals muted").wait_for(timeout=30000)
    pg.wait_for_function(
        "[...document.querySelectorAll('.studio article.take')].some(a => a.innerText.includes('Vocals split and muted') && a.querySelector('.actions'))",
        timeout=180000,
    )
    pg.select_option("select[aria-label='Version to edit']", label=pg.locator("select[aria-label='Version to edit'] option", has_text="vocals muted").first.inner_text())
    pg.get_by_text("its mix, stems and exports are the instrumental").wait_for()
    assert pg.get_by_role("link", name="Export instrumental (WAV)").is_visible()
    href = pg.get_by_role("link", name="Export instrumental (WAV)").get_attribute("href")
    assert "instrumental" in pg.request.get(BASE + href).headers["content-disposition"]
    assert pg.get_by_text("Instrumental", exact=True).count() >= 1  # the badge on the song take
    pg.screenshot(path="/tmp/e2b_instrumental.png", full_page=True)
    pg.get_by_role("button", name="Unmute vocals").click()
    pg.get_by_text("Made a version with the vocals playing again").wait_for(timeout=30000)
    pg.select_option("select[aria-label='Version to edit']", index=0)

    # Beat switch at bar 21 to boom bap, a different tempo
    pg.fill("input[aria-label='Switch from bar']", "21")
    pg.select_option("select[aria-label='Switch subgenre']", "boom_bap")
    assert pg.input_value("input[aria-label='Switch BPM']") == "90"
    pg.get_by_role("button", name="Switch the beat at bar 21").click()
    pg.get_by_text("Making the new beat from bar 21").wait_for(timeout=30000)
    pg.wait_for_function(
        "[...document.querySelectorAll('.studio article.take')].some(a => a.innerText.includes('Beat switch') && a.querySelector('.actions'))",
        timeout=180000,
    )
    pg.screenshot(path="/tmp/e3_switch.png", full_page=True)

    # The switched version shows its tempo change and checks the new beat on its own
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.wait_for_function("document.body.innerText.includes('Tempo changes: bar 1: 140 BPM, bar 21: 90 BPM')", timeout=30000)
    assert "New beat:" in pg.locator("body").inner_text()
    pg.screenshot(path="/tmp/e4_after.png", full_page=True)

    pg.set_viewport_size({"width": 390, "height": 900})
    width = pg.evaluate("document.documentElement.scrollWidth")
    if width > 392:
        wide = pg.evaluate("""[...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect(); return r.right > 392 && r.width > 0 && !e.closest('.gridwrap, .stepper'); }).slice(0, 6).map(e => e.tagName + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right))""")
        assert width <= 392, (width, wide)
    assert not errors, errors
    print("EXTRAS OK")
    b.close()
