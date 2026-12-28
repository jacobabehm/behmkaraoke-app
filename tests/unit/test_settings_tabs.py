"""Every setting the page offers has one place, and links to it land there."""

import re

from pikaraoke.routes.info import OLD_TABS, TABS
from tests.conftest import PIKARAOKE_PACKAGE

PAGE = (PIKARAOKE_PACKAGE / "templates" / "info.html").read_text()


def test_every_tab_has_a_page_and_every_page_a_tab():
    assert re.findall(r"elif tab == '(\w+)'", PAGE) == list(TABS)
    assert set(OLD_TABS.values()) <= set(TABS)


def test_no_setting_is_there_twice():
    names = re.findall(r"{{ (?:toggle|number|choice)\('(\w+)'", PAGE)
    names += re.findall(r'data-pref="(\w+)"', PAGE)
    assert names and len(names) == len(set(names))


def test_links_go_to_tabs_that_exist():
    linked = {
        tab
        for path in PIKARAOKE_PACKAGE.rglob("*")
        if path.suffix in (".py", ".html")
        for tab in re.findall(r"info\.info['\"], tab=['\"](\w+)", path.read_text())
    }
    assert linked and linked <= set(TABS)
