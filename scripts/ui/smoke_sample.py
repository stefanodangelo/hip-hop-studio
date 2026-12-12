"""Browser smoke for R5: make an AI sample, upload one, match it, build the song, add strings."""

import io
import sys
from pathlib import Path

import soundfile as sf
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.synthloop import soul_loop  # noqa: E402

BASE = "http://127.0.0.1:8123"


def wav_bytes(bpm=70):
    a, sr = soul_loop(bpm=bpm)
    buf = io.BytesIO()
    sf.write(buf, a, sr, format="WAV")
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
    pg.get_by_role("button", name="Boom bap", exact=True).click()

    pg.get_by_text("Build around a sample").click()
    pg.get_by_text("1 · Load a loop").wait_for()

    # an AI sample first
    pg.locator("textarea[aria-label='Describe the sample']").fill("1970s soul, warm strings, vinyl")
    pg.locator(".sample").get_by_role("radio", name="1", exact=True).click()
    pg.get_by_role("button", name="Make 1 sample").click()
    pg.wait_for_function(
        "document.querySelectorAll(\"select[aria-label='Sample file'] option\").length === 2", timeout=60000
    )
    pg.get_by_text("An AI-made loop is original").wait_for(timeout=30000)
    pg.screenshot(path="/tmp/r5_1_ai.png", full_page=True)

    # then an upload, which is practice only
    pg.set_input_files(
        "input[aria-label='Upload a sample']",
        files=[{"name": "soul.wav", "mimeType": "audio/wav", "buffer": wav_bytes()}],
    )
    pg.wait_for_function(
        "document.querySelectorAll(\"select[aria-label='Sample file'] option\").length === 3", timeout=30000
    )
    pg.select_option("select[aria-label='Sample file']", label=pg.locator("select[aria-label='Sample file'] option").nth(2).inner_text())
    pg.get_by_text("Practice only: an uploaded sample").wait_for(timeout=30000)
    assert "A minor" in pg.locator(".sample").inner_text()
    pg.get_by_role("radio", name="Double time").click()
    pg.get_by_text("140 BPM · A minor").wait_for(timeout=30000)
    assert "4 bars" in pg.locator("[aria-live=polite]").first.inner_text()
    pg.get_by_role("radio", name="Chop and re-sequence").click()
    pg.wait_for_timeout(500)
    pg.screenshot(path="/tmp/r5_2_matched.png", full_page=True)

    # the Brief follows the sample
    assert pg.get_by_role("dialog").locator("input[type=number]").first.is_disabled()
    assert "A sample sets the tempo and key" in pg.get_by_role("dialog").locator("[role=status]").first.inner_text()
    assert pg.get_by_role("button", name="Make 3 takes").count() == 0
    pg.get_by_role("button", name="Go to Arrange").click()

    # build
    pg.get_by_role("button", name="Arrange", exact=True).click()
    pg.select_option("select[aria-label='Start from a layout']", "short_32")
    pg.get_by_role("button", name="Make song", exact=False).click()
    pg.wait_for_function(
        "document.querySelectorAll('.take').length >= 1 && document.querySelectorAll('.take audio').length === document.querySelectorAll('.take').length",
        timeout=120000,
    )
    assert pg.get_by_text("Practice only").first.is_visible()
    pg.screenshot(path="/tmp/r5_3_built.png", full_page=True)

    # strings on the hook only
    pg.get_by_role("button", name="Edit", exact=True).click()
    pg.get_by_text("Version to edit").first.wait_for()
    pg.get_by_role("button", name="Select hook, bars 13 to 20").click()
    pg.get_by_role("button", name="Add an instrument here", exact=True).click()
    pg.select_option("select[aria-label='Instrument to add']", "strings_section")
    pg.locator(".studio").get_by_role("radio", name="1", exact=True).click()
    pg.get_by_role("button", name="Make 1 version").click()
    pg.wait_for_function(
        "document.querySelectorAll('.studio article.take .actions').length === 1", timeout=120000
    )
    txt = pg.locator(".studio article.take").first.inner_text()
    assert "Add Strings section" in txt and "bars 13–20" in txt, txt
    pg.get_by_role("button", name="Edit this one").click()
    assert pg.get_by_role("button", name="Studio Strings section, bar 13").count() == 1
    assert pg.get_by_role("button", name="Studio Sample, bar 13").count() == 1
    pg.screenshot(path="/tmp/r5_4_strings.png", full_page=True)

    pg.set_viewport_size({"width": 390, "height": 900})
    width = pg.evaluate("document.documentElement.scrollWidth")
    assert width <= 392, width
    assert not errors, errors
    print("SAMPLE OK")
    b.close()
