"""Questions and errors come from the app, never from the browser's own popups."""

import re
from pathlib import Path

PIKARAOKE = Path(__file__).resolve().parents[2] / "pikaraoke"
POPUP = re.compile(r"(?<![\w.$-])(?:window\.)?(?:prompt|confirm|alert)\s*\(")


def test_no_page_opens_a_browser_popup():
    pages = [*PIKARAOKE.glob("templates/**/*.html"), *PIKARAOKE.glob("static/js/*.js")]
    pages.append(PIKARAOKE / "static" / "spa-navigation.js")
    pages = [page for page in pages if "octopus" not in page.name]
    offenders = [page.name for page in pages if POPUP.search(page.read_text(encoding="utf-8"))]
    assert offenders == []
