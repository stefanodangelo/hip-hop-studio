import io, numpy as np, soundfile as sf
from playwright.sync_api import sync_playwright

tag = io.BytesIO()
sf.write(tag, np.full((22050, 1), 0.4, dtype="float32"), 22050, format="WAV")
open("/tmp/mytag.wav", "wb").write(tag.getvalue())

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto("http://127.0.0.1:8123/")
    pg.get_by_text("Make a beat from a brief").wait_for()
    pg.get_by_role("button", name="+ New beat").first.click()
    pg.get_by_role("dialog").get_by_role("button", name="Trap", exact=True).click()
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()
    pg.get_by_role("button", name="Arrange", exact=True).click()
    # default 64 bar layout
    assert "64 bars" in pg.locator(".stage.arrange .toolbar").inner_text()
    pg.select_option("select[aria-label='Start from a layout']", "loop_16")
    pg.wait_for_timeout(300)
    assert "16 bars" in pg.locator(".stage.arrange .toolbar").inner_text()
    pg.screenshot(path="/tmp/a1_layout.png")

    # beat stop on bar 9
    pg.get_by_role("button", name="Drums + 808, bar 9", exact=True).click()
    pg.get_by_role("button", name="Beat stop", exact=True).click()
    assert pg.get_by_role("button", name="Beat stop · 1 bar at bar 9").count() == 2  # in both lanes
    pg.get_by_role("radio", name="2 bars").click()
    # hat roll is shown but not available
    pg.get_by_role("button", name="Music, bar 13", exact=True).click()
    assert pg.get_by_role("button", name="Hat roll (R3)").is_disabled()
    assert pg.get_by_role("button", name="Beat switch (R6)").is_disabled()
    pg.get_by_role("button", name="Riser", exact=True).click()
    # filter intro
    pg.get_by_role("button", name="Music, bar 1", exact=True).click()
    pg.get_by_role("button", name="Filter", exact=True).click()
    pg.get_by_label("Length in bars", exact=True).fill("2")
    # tag with upload
    pg.get_by_role("button", name="Music, bar 5", exact=True).click()
    pg.get_by_role("button", name="Producer tag", exact=True).click()
    pg.set_input_files("input[aria-label='Upload a tag']", "/tmp/mytag.wav")
    pg.wait_for_function(
        "document.querySelector(\"select[aria-label='Tag file']\").options.length > 1"
    )
    pg.select_option("select[aria-label='Tag file']", "mytag.wav")
    pg.wait_for_timeout(1000)
    assert pg.get_by_text("Saved").is_visible(), pg.locator(".save").inner_text()
    pg.screenshot(path="/tmp/a2_events.png")

    # reload keeps everything
    pg.reload()
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.get_by_role("button", name="Filter in · 2 bars at bar 1").first.wait_for()
    n = pg.locator(".ev-lane .ev").count()
    assert n == 5, n  # stop in two lanes, riser, filter, tag

    # make the song
    pg.get_by_role("button", name="Make song", exact=False).click()
    pg.get_by_text("Song take 1").wait_for()
    pg.wait_for_function(
        "document.querySelectorAll('.take').length >= 1 && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=90000,
    )
    txt = pg.locator(".take").first.inner_text()
    assert "16 bars, exactly" in txt and "drift" in txt, txt
    # downloads live on Export, not Arrange
    assert pg.get_by_role("link", name="Stems").count() == 0
    pg.get_by_role("button", name="Export", exact=True).click()
    assert pg.get_by_role("link", name="Stems").count() >= 1
    assert pg.get_by_role("button", name="Make song", exact=False).count() == 0  # nothing of Arrange here
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.screenshot(path="/tmp/a3_take.png", full_page=True)

    # the mix served for the player is exactly 16 bars with the stop silent
    src = pg.locator(".take audio").first.get_attribute("src")
    r = pg.request.get("http://127.0.0.1:8123" + src)
    data, sr = sf.read(io.BytesIO(r.body()), always_2d=True)
    assert len(data) == round(16 * 240 / 140 * sr), (len(data), sr)
    bar = 240 / 140 * sr
    stop = data[int(8 * bar) + 400 : int(10 * bar) - 400]
    assert np.abs(stop).max() < 1e-4, np.abs(stop).max()
    assert np.abs(data[int(10 * bar) + 4000 : int(11 * bar)]).max() > 0.01

    # editing events changes the audio url (cache bust) without new takes
    before = pg.locator(".take audio").first.get_attribute("src")
    pg.get_by_role("button", name="Beat stop · 2 bars at bar 9").first.click()
    pg.get_by_role("button", name="Delete event").click()
    pg.wait_for_timeout(1200)
    after = pg.locator(".take audio").first.get_attribute("src")
    assert before != after, (before, after)
    r = pg.request.get("http://127.0.0.1:8123" + after)
    data2, _ = sf.read(io.BytesIO(r.body()), always_2d=True)
    assert np.abs(data2[int(8 * bar) + 400 : int(10 * bar) - 400]).max() > 0.01

    # stale warning after changing sections
    pg.get_by_role("tab", name="Section").click()
    pg.select_option("select[aria-label='Section 1 type']", "intro")
    pg.wait_for_timeout(900)
    assert "sections changed" in pg.locator(".take").first.inner_text()

    # unsupported/invalid edits are surfaced, not lost
    pg.get_by_label("Section 1 bars").fill("1")
    pg.wait_for_timeout(900)
    pg.screenshot(path="/tmp/a4_invalid.png")

    # mobile
    pg.set_viewport_size({"width": 390, "height": 800})
    pg.wait_for_timeout(300)
    assert pg.evaluate("document.documentElement.scrollWidth") <= 392, pg.evaluate(
        "document.documentElement.scrollWidth"
    )
    pg.screenshot(path="/tmp/a5_mobile.png", full_page=True)
    print("console errors:", errors)
    b.close()
print("ARR OK")
