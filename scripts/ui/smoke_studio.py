import io, numpy as np, soundfile as sf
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
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()
    # Studio needs a finished song take
    assert pg.get_by_role("button", name="Edit", exact=True).is_disabled()
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.select_option("select[aria-label='Start from a layout']", "short_32")
    pg.get_by_role("button", name="Make song", exact=False).click()
    pg.wait_for_function(
        "document.querySelectorAll('.take').length >= 1 && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=120000,
    )

    pg.get_by_role("button", name="Edit", exact=True).click()
    pg.get_by_text("Version to edit").first.wait_for()
    # Edit is its own screen: Arrange is not on it
    assert pg.locator("#step-arrange").count() == 0
    pg.screenshot(path="/tmp/s1_studio.png", full_page=True)

    # the pinned song player: jump around by bar and section, play, pause
    player = pg.get_by_role("group", name="Song player")
    assert player.is_visible()
    pg.wait_for_function("document.querySelector('.transport audio').duration > 0")
    where = player.locator(".t-where strong")
    player.get_by_role("button", name="Forward one bar").click()
    assert where.inner_text() == "Bar 2", where.inner_text()
    player.get_by_role("button", name="Next section").click()
    assert where.inner_text() == "Bar 5", where.inner_text()  # intro is 4 bars
    player.get_by_role("button", name="Back one bar").click()
    assert where.inner_text() == "Bar 4", where.inner_text()
    player.get_by_role("button", name="Previous section").click()
    assert where.inner_text() == "Bar 1", where.inner_text()
    pg.get_by_role("button", name="Play from bar 13").click()
    player.get_by_role("button", name="Pause song").wait_for()
    pg.wait_for_timeout(1000)
    assert pg.locator(".g-lane .playhead").count() >= 1
    player.get_by_role("button", name="Pause song").click()
    player.get_by_role("button", name="Play song").wait_for()
    assert where.inner_text() in ("Bar 13", "Bar 14"), where.inner_text()
    pg.locator("body").click(position={"x": 5, "y": 5})  # keys go to the page, not a button
    pg.keyboard.press("Shift+ArrowLeft")  # back to the start of the hook...
    pg.keyboard.press("Shift+ArrowLeft")  # ...then the verse before it
    assert where.inner_text() == "Bar 5", where.inner_text()
    pg.keyboard.press("Space")
    player.get_by_role("button", name="Pause song").wait_for()
    pg.keyboard.press("Space")
    player.get_by_role("button", name="Play song").wait_for()
    pg.screenshot(path="/tmp/s1b_player.png")

    # select the first hook (bars 13-20 in short_32: intro4 verse8 hook8)... pick by section label
    pg.get_by_role("button", name="Select hook, bars 13 to 20").click()
    assert (
        pg.input_value("input[aria-label='From bar']") == "13"
        and pg.input_value("input[aria-label='To bar']") == "20"
    )
    pg.get_by_role("button", name="Harder drums", exact=True).click()
    assert "Will change bars 13–20" in pg.locator("[aria-live=polite]").inner_text()
    pg.get_by_role("radio", name="2", exact=True).click()
    pg.get_by_role("button", name="Make 2 versions").click()
    pg.get_by_text("Repainting…").first.wait_for(timeout=20000) if pg.get_by_text(
        "Repainting…"
    ).count() else None
    pg.wait_for_function(
        "document.querySelectorAll('.studio article.take .actions').length === 2", timeout=120000
    )
    txt = pg.locator(".studio article.take").first.inner_text()
    assert "Harder drums" in txt and "bars 13–20" in txt, txt
    assert pg.locator(".ab audio").count() == 2
    pg.screenshot(path="/tmp/s2_candidates.png", full_page=True)

    # A/B: play, switch, positions stay together, loop stays inside the selection
    pg.get_by_role("button", name="Play selection").click()
    pg.wait_for_timeout(1500)
    pg.get_by_role(
        "radio", name=lambda n: n.startswith("A ·") if callable(n) else False
    ) if False else None
    pg.locator(".ab .seg button").first.click()
    t_a = pg.evaluate("document.querySelectorAll('.ab audio')[0].currentTime")
    t_b = pg.evaluate("document.querySelectorAll('.ab audio')[1].currentTime")
    assert abs(t_a - t_b) < 0.3 and t_a > 0, (t_a, t_b)
    pg.wait_for_timeout(300)
    barS = 240 / 140
    assert (
        pg.evaluate("document.querySelectorAll('.ab audio')[0].currentTime") >= 11 * barS - 0.2
    )  # starts one bar before bar 13
    pg.get_by_role("button", name="Pause").click()

    # keep one, discard the other
    pg.get_by_role("button", name="Keep", exact=True).first.click()
    pg.get_by_role("button", name="Discard", exact=True).first.click()
    pg.wait_for_timeout(500)
    assert pg.locator(".studio article.take").count() == 1  # the discarded one is hidden

    # both audio files are real and differ from the parent only in the selection
    ids = pg.evaluate("[...document.querySelectorAll('.ab audio')].map(a => a.src)")
    A, sr = sf.read(io.BytesIO(pg.request.get(ids[0]).body()), always_2d=True)
    B, _ = sf.read(io.BytesIO(pg.request.get(ids[1]).body()), always_2d=True)
    s, e = int(12 * barS * sr), int(20 * barS * sr)

    # loudness normalisation moves everything a little, so compare shape: correlation outside vs inside
    def corr(x, y):
        return float(np.corrcoef(x[:, 0], y[:, 0])[0, 1])

    outside = corr(A[: s - 4800], B[: s - 4800])
    inside = corr(A[s + 4800 : e - 4800], B[s + 4800 : e - 4800])
    assert outside > 0.98 and inside < 0.9, (outside, inside)

    # edit this one: history grows, undo goes back
    pg.get_by_role("button", name="Edit this one").click()
    assert "Harder drums" in pg.locator(".history").inner_text()
    pg.get_by_role("button", name="Add hi-hat rolls").click()
    assert "Will change bar 20" in pg.locator("[aria-live=polite]").inner_text()
    pg.get_by_role("radio", name="1", exact=True).click()
    pg.get_by_role("button", name="Make 1 version").click()
    pg.wait_for_function(
        "document.querySelectorAll('.studio article.take .actions').length === 1", timeout=120000
    )
    assert "hi-hat rolls" in pg.locator(".studio article.take").first.inner_text()
    pg.get_by_role("button", name="Undo").click()
    assert pg.locator("select[aria-label='Version to edit']").input_value() != ""

    # fill into the next section: bar before the selected one
    pg.get_by_role("button", name="Select hook, bars 13 to 20").click()
    pg.get_by_role("button", name="Fill into the next section").click()
    assert "Will change bar 12" in pg.locator("[aria-live=polite]").inner_text()

    # bars mode: two taps
    pg.get_by_role("radio", name="Bars").click()
    pg.get_by_role("button", name="Studio Music, bar 5", exact=True).click()
    pg.get_by_role("button", name="Studio Music, bar 8", exact=True).click()
    assert (
        pg.input_value("input[aria-label='From bar']") == "5"
        and pg.input_value("input[aria-label='To bar']") == "8"
    )

    # copy from another section (no AI)
    pg.get_by_role("button", name="Copy from another section").click()
    pg.get_by_label("Copy from bar", exact=True).fill("13")
    n_before = pg.locator("select[aria-label='Version to edit'] option").count()
    pg.get_by_role("button", name="Copy now").click()
    pg.get_by_text("Copied bars 13–16 to bars 5–8").wait_for()
    pg.wait_for_function(
        f"document.querySelectorAll(\"select[aria-label='Version to edit'] option\").length === {n_before + 1}"
    )

    # strip to 808: adds an arrangement event
    pg.get_by_role("button", name="Strip to 808").click()
    pg.get_by_role("button", name="Add 808-only event").click()
    pg.wait_for_timeout(1000)
    pg.get_by_role("button", name="Arrange", exact=True).click()
    assert pg.get_by_role("button", name="808 only · 4 bars at bar 5").count() >= 1

    # unavailable preset is disabled with a reason
    pg.get_by_role("button", name="Edit", exact=True).click()
    nm = pg.get_by_role("button", name="New melody, same chords")
    assert nm.is_disabled() and "base model" in nm.get_attribute("title")

    # free text needs words, and banned words are removed
    pg.get_by_role("button", name="Describe it").click()
    pg.get_by_role("button", name="Select hook, bars 13 to 20").click() if False else None
    pg.get_by_label("Describe the change", exact=True).fill("playful darker 808, more space")
    pg.get_by_role("radio", name="Whole sections").click()
    pg.get_by_role("button", name="Select verse, bars 5 to 12").click()
    pg.get_by_role("radio", name="1", exact=True).click()
    pg.get_by_role("button", name="Make 1 version").click()
    pg.get_by_text("Removed from your description: playful").wait_for(timeout=120000)

    pg.set_viewport_size({"width": 390, "height": 800})
    pg.wait_for_timeout(300)
    assert pg.evaluate("document.documentElement.scrollWidth") <= 392, pg.evaluate(
        "document.documentElement.scrollWidth"
    )
    pg.screenshot(path="/tmp/s3_mobile.png", full_page=True)
    print("console errors:", errors)
    b.close()
print("STUDIO OK")
