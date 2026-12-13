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
    pg.locator("button[aria-label^='Section 2:']").click()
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
    pg.get_by_role("tab", name="Selection").wait_for()
    pg.get_by_role("button", name="History").click()
    pg.get_by_role("button", name="Select verse, bars 5 to 12").click()
    pg.get_by_role("tab", name="Song").click()
    pg.select_option("select[aria-label='Move to lane']", "vocalisms")
    pg.get_by_role("button", name="Move bars 5–12").click()
    pg.get_by_text("in bars 5–12.").first.wait_for(timeout=60000)

    # Vocals switch, in place: off, the song's mix and export are the instrumental; no new version
    pg.get_by_role("tab", name="Vocals").click()
    vox = pg.get_by_role("region", name="Vocals")
    switch = pg.get_by_role("switch", name="Vocals on")  # on the Vocals track of the timeline
    assert switch.is_checked()
    edits = pg.locator(".history > span").count()
    pg.locator(".tl-group label.switch").click()
    vox.get_by_text("The vocals are off").wait_for(timeout=30000)
    assert not switch.is_checked()
    assert pg.locator(".history > span").count() == edits, "a switch, not an edit"
    assert "-novox" in pg.locator(".transport audio").get_attribute("src")
    href = vox.get_by_role("link", name="Export instrumental (WAV)").get_attribute("href")
    assert "instrumental" in pg.request.get(BASE + href).headers["content-disposition"]
    pg.screenshot(path="/tmp/e2b_instrumental.png", full_page=True)
    # the song card in Arrange is the muted song now, with its badge
    pg.get_by_role("button", name="Arrange", exact=True).click()
    assert pg.get_by_text("Instrumental", exact=True).count() >= 1
    pg.get_by_role("button", name="Edit", exact=True).click()
    pg.get_by_role("tab", name="Vocals").click()
    pg.locator(".tl-group label.switch").click()
    vox.get_by_text("every export include them").wait_for(timeout=30000)

    # Generate vocals from lyrics: one box per section, the verse prefilled from the plan
    verse = vox.get_by_label("Lyrics, Verse bars 5 to 12")
    assert verse.input_value() == "first line\nsecond line", verse.input_value()
    assert vox.get_by_label("Lyrics, Intro bars 1 to 4").input_value() == ""
    vox.get_by_label("Lyrics, Hook bars 13 to 20").fill("hook line one\nhook line two")
    vox.get_by_role("button", name="Same words as Verse, bars 5").click()  # the second verse
    assert vox.get_by_label("Lyrics, Verse bars 21 to 28").input_value() == "first line\nsecond line"
    pg.screenshot(path="/tmp/e2c_lyrics.png", full_page=True)
    vox.get_by_role("button", name="Generate vocals again").click()
    vox.get_by_text("Singing 3 sections").wait_for(timeout=30000)
    pg.wait_for_function(
        "document.querySelector('.history').innerText.includes('Vocals from your lyrics') && !document.querySelector('.pending')",
        timeout=180000,
    )
    assert vox.get_by_label("Lyrics, Hook bars 13 to 20").input_value() == "hook line one\nhook line two"
    assert pg.get_by_role("switch", name="Vocals on").is_checked()

    # Beat switch at bar 21 to boom bap, a different tempo
    pg.get_by_role("tab", name="Song").click()
    pg.fill("input[aria-label='Switch from bar']", "21")
    pg.select_option("select[aria-label='Switch subgenre']", "boom_bap")
    assert pg.input_value("input[aria-label='Switch BPM']") == "90"
    pg.get_by_role("button", name="Switch the beat at bar 21").click()
    pg.get_by_text("Making the new beat from bar 21").wait_for(timeout=30000)
    pg.wait_for_function("document.querySelector('.history').innerText.includes('Beat switch')", timeout=180000)
    pg.screenshot(path="/tmp/e3_switch.png", full_page=True)

    # The switched version shows its tempo change and checks the new beat on its own
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.wait_for_function("document.body.innerText.includes('Tempo changes: bar 1: 140 BPM, bar 21: 90 BPM')", timeout=30000)
    assert "New beat:" in pg.locator("body").inner_text()
    pg.screenshot(path="/tmp/e4_after.png", full_page=True)

    pg.set_viewport_size({"width": 390, "height": 900})
    width = pg.evaluate("document.documentElement.scrollWidth")
    if width > 392:
        wide = pg.evaluate("""[...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect(); return r.right > 392 && r.width > 0 && !e.closest('.tl-scroll, .stepper'); }).slice(0, 6).map(e => e.tagName + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right))""")
        assert width <= 392, (width, wide)
    assert not errors, errors
    print("EXTRAS OK")
    b.close()
