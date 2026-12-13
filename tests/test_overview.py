import io

import pytest

from hiphop_studio import overview

pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


def report(bars=16):
    flat = [-20.0] * bars
    return {
        "number": 1, "bars": bars, "bpm": 140, "key": "A minor",
        "levels": {
            "mix": {"label": "Mix", "bar_db": flat},
            "lane": {"drums": {"label": "Drums", "bar_db": [-18.0] * 8 + [-60.0] * (bars - 8)}},
        },
        "sections": [
            {"kind": "verse", "name": "Verse 1", "first_bar": 1, "last_bar": 8},
            {"kind": "hook", "name": "Hook", "first_bar": 9, "last_bar": bars},
        ],
        "events": [{"bar": 8, "beat": 1, "label": "Beat stop", "status": "ok"}],
    }  # fmt: skip


def test_it_draws_a_png_sized_by_bars_and_lanes():
    img = Image.open(io.BytesIO(overview.render(report())))
    assert img.format == "PNG" and img.width > 200 and img.height > 100
    wide = Image.open(io.BytesIO(overview.render(report(64))))
    assert wide.width > img.width and wide.width < 1400


def test_loud_and_quiet_bars_get_different_colours():
    assert overview.heat(-60) != overview.heat(-10) and overview.heat(0) == overview.heat(-6)
    assert sum(overview.heat(-60)) < sum(overview.heat(-10))


def test_it_refuses_a_report_without_per_bar_numbers():
    r = report()
    del r["levels"]["mix"]["bar_db"]
    with pytest.raises(ValueError, match="bar_db"):
        overview.render(r)
