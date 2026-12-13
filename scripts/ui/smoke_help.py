"""Browser smoke for the Help button: ask, get a guided tour, follow it by hand and with
"Do it for me", cross to another screen, and come back to the answer.

Runs against scripts/ui/run_fake_app.py (port 8123), whose help model is a stand-in that points at
controls sharing a word with the question. It checks the plumbing and the look, not a real model."""

import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8123"
OUT = "/tmp/help_"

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

    # the anchors the page offers, straight from the DOM
    anchors = pg.evaluate(
        """() => [...document.querySelectorAll('[data-guide-label]')].map(e => e.dataset.guideId)"""
    )
    print("anchors with ids:", len(anchors), anchors[:8])
    assert "bpm" in anchors and "keyColour" in anchors and "step.takes" in anchors, anchors

    pg.get_by_role("button", name="Help").click()
    box = pg.get_by_label("Your question")
    box.fill("help me make the song more moody")
    pg.screenshot(path=OUT + "1_drawer.png")
    box.press("Enter")

    pop = pg.locator(".driver-popover.guide-popover")
    pop.wait_for(timeout=20000)
    assert pg.locator(".help-drawer").count() == 0, "the drawer steps aside for the tour"
    assert "Here is the plan" in pop.inner_text()
    pg.screenshot(path=OUT + "2_plan.png")
    pg.wait_for_timeout(700)
    pg.screenshot(path=OUT + "2_plan.png")
    pop.get_by_role("button", name="Show me").click()

    def title():
        return pop.locator(".driver-popover-title").inner_text()

    def step(n):
        pop.locator(".driver-popover-progress-text").filter(has_text=f"{n} of").wait_for()
        pg.wait_for_timeout(900)  # the loop draws itself
        pg.screenshot(path=OUT + f"3_step{n}.png")
        return title()

    t1 = step(2)  # the plan card is 1
    print("step 1:", t1, "|", pop.locator(".guide-status").inner_text())
    assert pg.locator(".guide-marks path[d]").count() >= 1, "a mark is drawn"
    assert pg.evaluate("document.querySelector('.guide-marks path').getAttribute('d').length") > 100

    # by hand: click the option the card asks for
    status = pop.locator(".guide-status").inner_text()
    wanted = status.split("Choose ")[1].split(",")[0].strip()
    pg.get_by_role("radio", name=wanted, exact=True).click()
    pop.locator(".guide-status.ok").wait_for(timeout=3000)
    print("chose by hand:", wanted)
    pg.screenshot(path=OUT + "4_done.png")

    # next card: let it do the work
    nxt = pop.locator(".driver-popover-next-btn")
    pg.wait_for_timeout(1200)
    assert "Phrygian" not in title(), "moved on after the value was set"
    print("step 3:", title(), "|", pop.locator(".guide-status").inner_text())
    pg.screenshot(path=OUT + "5_next.png")
    if pop.locator(".guide-do").count():
        pop.locator(".guide-do").click()
        pop.locator(".guide-status.ok").wait_for(timeout=3000)
        print("did it for me:", pop.locator(".guide-status").inner_text())
        pg.wait_for_timeout(1200)

    # walk on until the card that goes to another screen
    for _ in range(8):
        if "Take me there" in pop.inner_text():
            break
        nxt.click()
        pg.wait_for_timeout(700)
    print("last card:", title(), "|", pop.locator(".guide-status").inner_text())
    pg.screenshot(path=OUT + "6_nav.png")
    pop.get_by_role("button", name="Take me there").click()

    # on the new screen the rest of the tour is asked for, and starts by itself
    pg.locator(".driver-popover-title").filter(has_text="Next steps").or_(
        pg.locator(".driver-popover")
    ).first.wait_for(timeout=20000)
    pg.wait_for_timeout(1000)
    title2 = pg.locator(".driver-popover-title").first.inner_text()
    print("after the hop:", title2)
    assert "plan" not in title2.lower(), "no second plan card after a hop"
    pg.screenshot(path=OUT + "7_hop.png")
    pg.keyboard.press("Escape")

    # the drawer comes back with the answer and where it came from
    pg.get_by_role("dialog", name="Help").wait_for(timeout=5000)
    text = pg.get_by_role("dialog", name="Help").inner_text()
    print(text[:500])
    assert "from the wiki" in text.lower() and "short tour" in text
    pg.screenshot(path=OUT + "8_answer.png")

    # an off-topic question is turned away without a tour
    box = pg.get_by_label("Your question")
    box.fill("how do I cook pasta")
    box.press("Enter")
    pg.get_by_text("The wiki doesn't cover this.").wait_for(timeout=10000)
    pg.screenshot(path=OUT + "9_not_covered.png")

    errs = [e for e in errors if "favicon" not in e]
    print("console errors:", errs)
    b.close()
    sys.exit(1 if errs else 0)
