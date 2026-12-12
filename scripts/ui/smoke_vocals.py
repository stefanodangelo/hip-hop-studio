"""Browser smoke for R4: Brief vocals, per-section plan, make vocals, Studio redo, bring in vocals."""

import io
import re

import numpy as np
import soundfile as sf
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8123"


def wav_bytes(seconds=5.0, sr=44100):
    t = np.arange(int(seconds * sr)) / sr
    buf = io.BytesIO()
    sf.write(buf, (0.3 * np.sin(2 * np.pi * 220 * t)).astype("float32"), sr, format="WAV")
    return buf.getvalue()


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

    # Brief: layers and voice
    for name in ("Lead", "Ad-libs", "Vocalisms"):
        pg.get_by_role("button", name=name, exact=True).click()
    pg.get_by_role("button", name="Raspy male", exact=False).click()
    pg.screenshot(path="/tmp/v1_brief.png", full_page=True)

    # Arrangement: plan
    pg.get_by_role("dialog").get_by_role("button", name="Close").click()
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.select_option("select[aria-label='Start from a layout']", "short_32")
    pg.get_by_text("Make vocals").first.wait_for()
    # section 2 = verse, section 3 = hook (1-based in labels)
    for n in (2, 3):
        pg.locator(f"details.vsec:nth-of-type({n}) summary").click() if not pg.locator(
            f"details.vsec:nth-of-type({n})[open]"
        ).count() else None
        pg.locator(f"input[aria-label='Lead on, section {n}']").check()
        pg.locator(f"textarea[aria-label='Lead lyrics, section {n}']").fill(f"words for section {n}")
    pg.locator("input[aria-label='Ad-libs on, section 3']").check()
    pg.locator("input[aria-label='Ad-lib words, section 3']").fill("yeah, uh")
    pg.locator("input[aria-label='Vocalisms on, section 3']").check()
    pg.locator("input[aria-label='Lead level']").count()
    pg.screenshot(path="/tmp/v2_plan.png", full_page=True)

    pg.get_by_role("button", name="Make song", exact=False).click()
    pg.wait_for_function(
        "document.querySelectorAll('.take').length >= 1 && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=120000,
    )
    pg.get_by_role("button", name="Make vocals (1 version)").click()
    # the song with vocals takes the place of its beat-only take in the list
    pg.wait_for_function(
        "document.body.innerText.includes('Vocals from the plan') && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=120000,
    )
    pg.screenshot(path="/tmp/v3_made.png", full_page=True)

    # Studio: redo hook ad-libs on the vocal version
    pg.get_by_role("button", name="Edit", exact=True).click()
    pg.get_by_text("Select bars").first.wait_for()
    # the song take that got the planned vocals: its history starts with them
    history = lambda: pg.locator(".history").inner_text()
    sel = pg.locator("select[aria-label='Song take to edit']")
    if "Vocals from the plan" not in history():
        sel.select_option(label=sel.locator("option", has_text="Vocals from the plan").first.inner_text())
    assert "Vocals from the plan" in history(), history()
    pg.get_by_role("button", name="Select hook, bars 13 to 20").click()
    pg.get_by_role("button", name="More ad-libs", exact=True).click()
    assert pg.get_by_role("button", name="Studio Ad-libs, bar 13").count() == 1
    pg.get_by_role("button", name="Apply", exact=True).click()
    pg.wait_for_function("document.querySelector('.history').innerText.includes('More ad-libs 13–20')", timeout=120000)
    pg.screenshot(path="/tmp/v4_redo.png", full_page=True)

    # a recording of just the voice, on the lead lane
    vocals = pg.get_by_role("region", name="Bring in vocals")
    vocals.get_by_role("radio", name="Just vocals").click()
    vocals.get_by_label("Upload a file with vocals").set_input_files(
        files=[{"name": "my lead.wav", "mimeType": "audio/wav", "buffer": wav_bytes()}],
    )
    vocals.get_by_role("button", name="Place the vocals").click()
    pg.get_by_role("button", name=re.compile("^Undo Vocals from")).wait_for(timeout=60000)

    pg.set_viewport_size({"width": 390, "height": 900})
    width = pg.evaluate("document.documentElement.scrollWidth")
    assert width <= 392, width
    assert not errors, errors
    print("VOCALS OK")
    b.close()
