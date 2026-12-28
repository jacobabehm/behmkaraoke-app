"""Tests for the browse route's filtering, sorting, and fragment rendering."""

import os
import re
from unittest.mock import MagicMock, patch

import pytest
import werkzeug

if not hasattr(werkzeug, "__version__"):
    werkzeug.__version__ = "3.0.0"

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.song_names import SongNames
from pikaraoke.routes.files import files_bp
from tests.conftest import make_route_app


@pytest.fixture
def app():
    app = make_route_app(
        files_bp,
        [
            ("/", "home.home"),
            ("/queue", "queue.queue"),
            ("/search", "search.search"),
            ("/info", "info.info"),
        ],
    )
    # The rename route flashes, and flashing writes to the session.
    app.secret_key = "test"
    return app


def _sort_links(body):
    """Map each sort button's data-sort value ("" for alphabetical) to its href."""
    return dict(re.findall(r'data-sort="([^"]*)"\s*href="([^"]+)"', body))


def _alpha_bar(body):
    """(linked, greyed) keys from the A-Z strip, or None when it is not rendered.

    Read from the strip's own markup rather than the whole page: sort and pager
    links carry `letter` too, so a page-wide search reports links that are not there.
    """
    match = re.search(r'<div id="alpha-bar".*?</div>', body, re.S)
    if not match:
        return None
    bar = match.group(0)
    linked = set(re.findall(r'letter=([a-z]+)[&"]', bar))
    greyed = {t.lower() for t in re.findall(r'<span class="alpha-empty">([^<]+)</span>', bar)}
    return linked, greyed


def _karaoke(app, songs, per_page, folders=True):
    """A karaoke stand-in whose song_manager is the real thing."""
    db = KaraokeDatabase(":memory:")
    db.insert_songs([{"file_path": song, "youtube_id": None, "format": "mp4"} for song in songs])
    sm = SongManager("/songs", db=db, events=EventSystem())
    sm.songs.update(songs)
    app.jinja_env.globals.update(filename_from_path=sm.display_name_from_path)
    k = MagicMock()
    k.preferences.get_or_default.return_value = 0  # no limit on the space songs take
    k.favorites.keys_for.return_value = {}
    k.song_names = SongNames(
        db, sm, lookup=lambda query: None, spell=str, on_change=lambda path: None
    )
    sm.get_name = lambda path: str(k.song_names.of(path))
    k.song_manager = sm
    k.browse_results_per_page = per_page
    # Set explicitly: a bare MagicMock attribute is truthy, so leaving it out would
    # silently enable folder browsing in every test and never exercise the gate.
    k.enable_folder_browsing = folders
    return k


def _browse(
    client, app, songs=(), query="", per_page=100, admin=True, cookie=None, k=None, folders=True
):
    """GET /browse. `per_page` is the server-wide default, `cookie` one device's choice."""
    k = k if k is not None else _karaoke(app, songs, per_page, folders)
    if cookie is not None:
        client.set_cookie("browse_per_page", cookie)
    with (
        patch("pikaraoke.routes.files.get_karaoke_instance", return_value=k),
        patch("pikaraoke.routes.files.get_site_name", return_value="BehmKaraoke"),
        patch("pikaraoke.routes.files.is_admin", return_value=admin),
    ):
        return client.get("/browse" + query)


def test_only_the_host_gets_the_song_tabs_and_the_space_warning(client, app):
    over_limit = app.jinja_env.globals["over_limit"] = MagicMock()
    for over, admin in ((True, True), (False, True), (True, False)):
        over_limit.return_value = over
        body = _browse(client, app, ["/songs/Abba - Waterloo.mp4"], admin=admin).data.decode()
        assert ("Make a version" in body) is admin
        assert ("over the space limit" in body) is (over and admin)


class TestFilter:
    def test_q_narrows_the_list(self, client, app):
        songs = ["/songs/Abba - Waterloo.mp4", "/songs/Queen - Bohemian Rhapsody.mp4"]
        response = _browse(client, app, songs, "?q=waterloo")
        body = response.data.decode()
        assert "Abba - Waterloo" in body
        assert "Bohemian" not in body

    def test_q_searches_the_whole_library_not_just_the_current_page(self, client, app):
        """A client-side filter over the rendered rows would miss this one entirely."""
        songs = [f"/songs/Filler {i:03d}.mp4" for i in range(150)]
        songs.append("/songs/Zzz Needle In Haystack.mp4")
        response = _browse(client, app, songs, "?q=needle", per_page=100)
        body = response.data.decode()
        assert "Needle In Haystack" in body
        assert "Filler" not in body

    def test_q_overrides_letter(self, client, app):
        songs = ["/songs/Abba - Waterloo.mp4", "/songs/Queen - Bohemian Rhapsody.mp4"]
        response = _browse(client, app, songs, "?q=bohemian&letter=a")
        body = response.data.decode()
        assert "Bohemian" in body
        assert "Waterloo" not in body

    def test_filtered_count_and_page_links_are_rendered(self, client, app):
        """The pager counts the filtered set, not the library behind it."""
        songs = [f"/songs/Abba - Song {i}.mp4" for i in range(10)]
        body = _browse(client, app, songs, "?q=abba", per_page=2).data.decode()
        assert "1-2 of 10" in body
        assert "page=2" in body

    def test_blank_q_returns_everything(self, client, app):
        songs = ["/songs/Abba - Waterloo.mp4", "/songs/Queen - Bohemian Rhapsody.mp4"]
        body = _browse(client, app, songs, "?q=%20%20").data.decode()
        assert "Waterloo" in body
        assert "Bohemian" in body

    def test_letter_still_filters_without_q(self, client, app):
        songs = ["/songs/Abba - Waterloo.mp4", "/songs/Queen - Bohemian Rhapsody.mp4"]
        body = _browse(client, app, songs, "?letter=b").data.decode()
        assert "Bohemian" in body
        assert "Waterloo" not in body


class TestPaginationLinksEscapeTheQuery:
    """Only the page number is un-escaped in the pagination href; the query is not."""

    @staticmethod
    def _page_links(body):
        return re.findall(r'href="([^"]*page=\d+[^"]*)"', body)

    def test_ampersand_in_q_does_not_split_the_link(self, client, app):
        songs = [f"/songs/Simon & Garfunkel - Song {i}.mp4" for i in range(10)]
        body = _browse(client, app, songs, "?q=Simon+%26+Garfunkel", per_page=2).data.decode()
        links = self._page_links(body)
        assert links, "expected pagination links to assert against"
        # Unescaped, "&" would end the q parameter and page 2 would search "Simon "
        assert all("q=Simon+%26+Garfunkel" in href for href in links)

    def test_hash_in_q_does_not_become_a_fragment(self, client, app):
        songs = [f"/songs/Rock #1 Hits {i}.mp4" for i in range(10)]
        body = _browse(client, app, songs, "?q=rock+%231", per_page=2).data.decode()
        links = self._page_links(body)
        assert links, "expected pagination links to assert against"
        # A bare "#" would make everything after it a fragment, so `page` would
        # never reach the server and every link would render page 1.
        assert all("#" not in href for href in links)


class TestPagerBounds:
    """The pager links to the page either side of this one, so `page` has to be real."""

    SONGS = [f"/songs/Song {i:02d}.mp4" for i in range(10)]

    def test_a_page_past_the_end_lands_on_the_last_one(self, client, app):
        """Deleting the last row, or filtering to a shorter list, strands the pager."""
        body = _browse(client, app, self.SONGS, "?page=99", per_page=4).data.decode()
        assert "9-10 of 10" in body
        assert "Song 08" in body

    def test_page_zero_does_not_index_from_the_wrong_end(self, client, app):
        body = _browse(client, app, self.SONGS, "?page=0", per_page=4).data.decode()
        assert "1-4 of 10" in body

    def test_a_junk_page_is_a_request_for_the_first_one(self, client, app):
        """A bookmark carrying junk should not be a 500."""
        response = _browse(client, app, self.SONGS, "?page=abc", per_page=4)
        assert response.status_code == 200
        assert "1-4 of 10" in response.data.decode()

    def test_an_empty_result_reports_no_rows(self, client, app):
        body = _browse(client, app, self.SONGS, "?q=zzz").data.decode()
        assert "have that one yet" in body

    def test_a_single_page_carries_one_pager_not_two(self, client, app):
        """Two stacked pagers around a short table are one control drawn twice."""
        body = _browse(client, app, self.SONGS, per_page=100).data.decode()
        assert body.count("pager-controls") == 1

    def test_a_paged_list_keeps_the_pager_at_both_ends(self, client, app):
        body = _browse(client, app, self.SONGS, per_page=4).data.decode()
        assert body.count("pager-controls") == 2


class TestPerPageControl:
    """The size belongs to the device, so everyone is offered the dropdown."""

    SONGS = [f"/songs/Song {i:02d}.mp4" for i in range(30)]

    def test_the_dropdown_is_offered_to_a_guest(self, client, app):
        """It was admin-only while the size was a server-wide preference."""
        body = _browse(client, app, self.SONGS, per_page=25, admin=False).data.decode()
        assert 'id="pager-per-page"' in body

    def test_the_size_in_force_is_always_selectable(self, client, app):
        """A value Settings allows but the list does not would otherwise be unshowable."""
        body = _browse(client, app, self.SONGS, per_page=70).data.decode()
        assert '<option value="70" selected>70</option>' in body

    def test_only_the_bottom_pager_carries_it(self, client, app):
        """The line above the list is for the count and the order."""
        body = _browse(client, app, self.SONGS, per_page=25).data.decode()
        assert body.count('id="pager-per-page"') == 1
        assert body.index('id="pager-per-page"') > body.index('class="songs"')

    def test_a_list_shorter_than_every_size_does_without(self, client, app):
        body = _browse(client, app, self.SONGS[:5], per_page=100).data.decode()
        assert 'id="pager-per-page"' not in body


class TestPerPageCookie:
    """The chosen size is this device's own and must never move the shared default."""

    SONGS = [f"/songs/Song {i:02d}.mp4" for i in range(30)]

    def test_the_cookie_sizes_the_page(self, client, app):
        body = _browse(client, app, self.SONGS, per_page=100, cookie="20").data.decode()
        assert "1-20 of 30" in body

    def test_the_server_default_applies_without_a_cookie(self, client, app):
        body = _browse(client, app, self.SONGS, per_page=100).data.decode()
        assert "1-30 of 30" in body

    def test_browsing_never_writes_the_server_default(self, client, app):
        """The reported bug: picking a size here moved the default shown in Settings."""
        k = _karaoke(app, self.SONGS, per_page=100)
        _browse(client, app, cookie="20", k=k)
        k.preferences.set.assert_not_called()

    def test_the_size_outlives_admin(self, client, app):
        """Logging out is not a reason to lose a display choice."""
        body = _browse(
            client, app, self.SONGS, per_page=100, cookie="20", admin=False
        ).data.decode()
        assert "1-20 of 30" in body

    def test_junk_falls_back_to_the_default(self, client, app):
        response = _browse(client, app, self.SONGS, per_page=100, cookie="abc")
        assert response.status_code == 200
        assert "1-30 of 30" in response.data.decode()

    def test_a_size_off_the_menu_is_ignored(self, client, app):
        """A hand-edited cookie must not make the Pi render the whole library."""
        body = _browse(client, app, self.SONGS, per_page=100, cookie="50000").data.decode()
        assert "1-30 of 30" in body


class TestSortLinksPreserveTheFilter:
    """Sorting is orthogonal to filtering; only the alpha bar clears the query."""

    SONGS = ["/songs/Abba - Waterloo.mp4", "/songs/Queen - Bohemian Rhapsody.mp4"]

    def test_sort_by_date_link_carries_q(self, client, app):
        body = _browse(client, app, self.SONGS, "?q=abba").data.decode()
        link = _sort_links(body)["date"]
        assert "q=abba" in link
        assert "sort=date" in link

    def test_sort_by_name_link_carries_q(self, tmp_path, client, app):
        """sort=date stats the files, so this one needs real paths."""
        song = tmp_path / "Abba - Waterloo.mp4"
        song.write_text("fake")
        body = _browse(client, app, [str(song)], "?q=abba&sort=date").data.decode()
        link = _sort_links(body)[""]
        assert "q=abba" in link
        assert "sort=" not in link

    def test_sort_links_carry_letter_when_no_query(self, client, app):
        body = _browse(client, app, self.SONGS, "?letter=a").data.decode()
        links = _sort_links(body)
        assert "letter=a" in links[""] and "letter=a" in links["date"]
        # An artist's letter is not the title's.
        assert "letter=" not in links["artist"]

    def test_alpha_bar_links_stay_bare(self, client, app):
        """The A-Z bar is the one control that resets the filter."""
        body = _browse(client, app, self.SONGS, "?q=abba").data.decode()
        alpha = re.findall(r'href="([^"]*letter=[^"]*)"', body)
        assert alpha, "expected alpha-bar links"
        assert all("q=" not in href for href in alpha)


class TestFilterWithDateSort:
    def test_filter_applies_before_the_sort(self, tmp_path, client, app):
        """Ordering is what is load-bearing: the filtered set, newest first."""
        names = ["Abba - Waterloo.mp4", "Abba - Dancing Queen.mp4", "Queen - Bohemian.mp4"]
        paths = []
        for i, name in enumerate(names):
            p = tmp_path / name
            p.write_text("fake")
            os.utime(p, (1_600_000_000 + i * 100, 1_600_000_000 + i * 100))
            paths.append(str(p))

        body = _browse(client, app, paths, "?q=abba&sort=date").data.decode()
        assert "Bohemian" not in body
        # Dancing Queen is newer than Waterloo, so it must come first
        assert body.index("Dancing Queen") < body.index("Waterloo")


class TestPartialFragment:
    SONGS = ["/songs/Abba - Waterloo.mp4", "/songs/Queen - Bohemian Rhapsody.mp4"]

    def test_partial_returns_only_the_results(self, client, app):
        body = _browse(client, app, self.SONGS, "?q=abba&partial=1").data.decode()
        assert "Waterloo" in body
        assert "<html" not in body
        assert "<nav" not in body
        assert "song-filter" not in body

    def test_full_page_is_unchanged_by_the_partial_flag(self, client, app):
        body = _browse(client, app, self.SONGS, "?q=abba").data.decode()
        assert "<html" in body
        assert "song-filter" in body

    def test_partial_never_leaks_into_generated_urls(self, client, app):
        """Invisible until a user clicks page 2 of a filtered set and gets a bare table."""
        songs = [f"/songs/Abba - Song {i}.mp4" for i in range(10)]
        body = _browse(client, app, songs, "?q=abba&partial=1", per_page=2).data.decode()
        assert "page=" in body, "expected pagination links to assert against"
        assert "partial" not in body

    def test_partial_absent_from_the_edit_referrer(self, client, app):
        """current_url becomes the edit button's referrer; a fragment URL would break saving."""
        body = _browse(client, app, self.SONGS, "?q=abba&partial=1").data.decode()
        assert "referrer=" in body
        assert "partial" not in body


def _patched(k, admin=True):
    return (
        patch("pikaraoke.routes.files.get_karaoke_instance", return_value=k),
        patch("pikaraoke.routes.files.get_site_name", return_value="BehmKaraoke"),
        patch("pikaraoke.routes.files.is_admin", return_value=admin),
    )


# Nested library shared by the folder tests below. "Loose" sits at the top level,
# so it separates "every song" from "every song not in a subfolder".
NESTED = [
    "/songs/Loose Track.mp4",
    "/songs/Rock/Bon Jovi - Livin.mp4",
    "/songs/Rock/Metal/Heavy Song.mp4",
    "/songs/Pop/Abba - Waterloo.mp4",
]

# "Genres" holds a subfolder and no songs of its own.
SUBFOLDERS_ONLY = ["/songs/Genres/Rock/Heavy Song.mp4"]


class TestFolderView:
    def test_flat_view_lists_every_song_wherever_it_sits(self, client, app):
        """The default view is what most libraries use; folders must not disturb it."""
        body = _browse(client, app, NESTED).data.decode()
        assert "Loose Track" in body
        assert "Bon Jovi" in body
        assert "Heavy Song" in body

    def test_folder_root_lists_subfolders_and_only_loose_songs(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders").data.decode()
        assert "Rock" in body
        assert "Pop" in body
        assert "Loose Track" in body
        assert "Bon Jovi" not in body

    def test_entering_a_folder_lists_its_direct_songs_only(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock").data.decode()
        assert "Bon Jovi" in body
        assert "Loose Track" not in body
        # One level deeper: offered as a subfolder, not listed as a song.
        assert "Heavy Song" not in body
        assert "Metal" in body

    def test_nested_folder_is_reached_by_its_full_key(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock/Metal").data.decode()
        assert "Heavy Song" in body
        assert "Bon Jovi" not in body

    def test_breadcrumbs_appear_inside_a_folder(self, client, app):
        """The attribute, not the bare word: a .breadcrumb CSS rule ships on every page."""
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock/Metal").data.decode()
        assert 'class="breadcrumb' in body
        assert ">Rock<" in body and ">Metal<" in body

    def test_view_toggle_is_absent_for_a_flat_library(self, client, app):
        body = _browse(client, app, ["/songs/A.mp4", "/songs/B.mp4"]).data.decode()
        assert "view=folders" not in body

    def test_alpha_bar_stays_inside_a_folder(self, client, app):
        """It narrows the folder being browsed, so it belongs on the folder page."""
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock").data.decode()
        assert _alpha_bar(body) is not None

    def test_alpha_bar_is_dropped_for_a_folder_holding_only_subfolders(self, client, app):
        """No songs on the page to narrow, so all 27 keys would be dead."""
        body = _browse(client, app, SUBFOLDERS_ONLY, "?view=folders&folder=Genres").data.decode()
        assert _alpha_bar(body) is None


class TestAlphaBarFollowsTheScope:
    """A key that would return nothing is greyed rather than dropped, so the strip
    keeps the same shape in every folder."""

    def test_only_letters_held_directly_by_the_folder_are_linked(self, client, app):
        linked, greyed = _alpha_bar(
            _browse(client, app, NESTED, "?view=folders&folder=Rock").data.decode()
        )
        assert linked == {"l"}, "Livin' is the only song sitting directly in Rock"
        assert "h" in greyed, "Heavy Song is in Rock/Metal, which Rock does not list"
        assert "w" in greyed, "Waterloo is in Pop"

    def test_the_flat_view_offers_every_letter_in_the_library(self, client, app):
        linked, greyed = _alpha_bar(_browse(client, app, NESTED).data.decode())
        assert linked == {"h", "l", "w"}
        assert "z" in greyed

    def test_the_strip_always_carries_all_27_keys(self, client, app):
        """Dropping the dead ones would resize the strip on every folder change."""
        linked, greyed = _alpha_bar(
            _browse(client, app, NESTED, "?view=folders&folder=Rock").data.decode()
        )
        assert len(linked | greyed) == 27

    def test_a_digit_lights_the_hash(self, client, app):
        linked, _ = _alpha_bar(_browse(client, app, ["/songs/99 Luftballons.mp4"]).data.decode())
        assert "numeric" in linked

    def test_a_dead_letter_is_not_a_link(self, client, app):
        """Greying it in CSS alone would still leave 25 tab stops before the list."""
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock").data.decode()
        bar = re.search(r'<div id="alpha-bar".*?</div>', body, re.S).group(0)
        assert "letter=z" not in bar

    def test_an_active_letter_matching_nothing_keeps_the_strip(self, client, app):
        """Otherwise the control that got you here vanishes and there is no way back."""
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock&letter=z").data.decode()
        assert _alpha_bar(body) is not None


class TestFolderBrowsingIsOptIn:
    """Off by default: the Songs page must look exactly as it did without the feature."""

    def test_no_toggle_when_disabled(self, client, app):
        body = _browse(client, app, NESTED, folders=False).data.decode()
        assert "view=folders" not in body

    def test_every_song_still_listed_when_disabled(self, client, app):
        body = _browse(client, app, NESTED, folders=False).data.decode()
        assert "Loose Track" in body
        assert "Bon Jovi" in body
        assert "Heavy Song" in body

    def test_bookmarked_folder_url_falls_back_to_the_flat_list(self, client, app):
        """The preference can be turned off while a phone is sitting on a folder page."""
        body = _browse(
            client, app, NESTED, "?view=folders&folder=Rock", folders=False
        ).data.decode()
        assert "Heavy Song" in body
        assert 'class="breadcrumb' not in body

    def test_alpha_bar_returns_when_disabled(self, client, app):
        """The folder view's empty-scope rule must not leak into the flat page."""
        body = _browse(client, app, NESTED, "?view=folders", folders=False).data.decode()
        assert 'id="alpha-bar"' in body


class TestTraversalGuard:
    """Folder keys come from real song paths, so anything else clamps to the root."""

    def test_dot_dot_traversal_clamps_to_the_root(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=../../etc").data.decode()
        assert "Loose Track" in body
        assert 'class="breadcrumb' not in body

    def test_unknown_folder_clamps_to_the_root(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Nope").data.decode()
        assert "Loose Track" in body
        assert 'class="breadcrumb' not in body

    def test_clamped_folder_is_dropped_from_generated_urls(self, client, app):
        """current_url becomes the edit referrer; it must describe what was rendered."""
        body = _browse(client, app, NESTED, "?view=folders&folder=Nope").data.decode()
        assert "Nope" not in body


class TestFolderScopeSurvivesTheControls:
    """Every URL the page generates has to keep the folder, or a click silently leaves it."""

    def test_sort_links_carry_the_folder(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock").data.decode()
        links = _sort_links(body)
        assert links, "expected sort links to assert against"
        assert all("view=folders" in href and "folder=Rock" in href for href in links.values())

    def test_alpha_bar_links_carry_the_folder(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Rock&letter=b").data.decode()
        alpha = re.findall(r'href="([^"]*letter=[^"]*)"', body)
        assert alpha, "expected alpha-bar links"
        assert all("view=folders" in href and "folder=Rock" in href for href in alpha)

    def test_pagination_links_carry_the_folder(self, client, app):
        songs = [f"/songs/Rock/Song {i:03d}.mp4" for i in range(10)]
        body = _browse(client, app, songs, "?view=folders&folder=Rock", per_page=2).data.decode()
        links = re.findall(r'href="([^"]*page=\d+[^"]*)"', body)
        assert links, "expected pagination links"
        assert all("view=folders" in href and "folder=Rock" in href for href in links)

    def test_filtering_stays_inside_the_folder(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Pop&q=a").data.decode()
        assert "Abba - Waterloo" in body
        assert "Bon Jovi" not in body

    def test_partial_fragment_stays_inside_the_folder(self, client, app):
        body = _browse(client, app, NESTED, "?view=folders&folder=Pop&partial=1").data.decode()
        assert "Abba - Waterloo" in body
        assert "Bon Jovi" not in body


class TestFolderLanding:
    """A folder holding only subfolders is navigation, not a result set."""

    ONLY_FOLDERS = ["/songs/Rock/a.mp4", "/songs/Pop/b.mp4"]

    def test_controls_and_table_are_hidden(self, client, app):
        """Attributes, not bare ids: the script block names all three regardless."""
        body = _browse(client, app, self.ONLY_FOLDERS, "?view=folders").data.decode()
        assert "Rock" in body
        assert 'id="song-filter"' not in body
        assert 'id="browse-results"' not in body
        assert 'class="button sort-link' not in body

    def test_an_active_query_keeps_the_controls(self, client, app):
        """A query matching nothing still has to be clearable."""
        body = _browse(client, app, self.ONLY_FOLDERS, "?view=folders&q=zzz").data.decode()
        assert 'id="song-filter"' in body
        assert 'id="browse-results"' in body


class TestEditingAName:
    SONG = "/songs/Adele - Hello.mp4"

    def _post(self, client, k, admin=True, **form):
        with (
            patch("pikaraoke.routes.files.get_karaoke_instance", return_value=k),
            patch("pikaraoke.routes.files.is_admin", return_value=admin),
        ):
            return client.post(
                "/files/edit", data={"song": self.SONG, "referrer": "/browse?page=2", **form}
            )

    def test_the_host_corrects_a_song(self, client, app):
        k = _karaoke(app, [self.SONG], 10)
        response = self._post(client, k, title="Hi", artist="Me")
        assert response.location == "/browse?page=2"
        assert k.song_names.of(self.SONG) == ("Hi", "Me")

    def test_a_guest_or_an_empty_title_changes_nothing(self, client, app):
        k = _karaoke(app, [self.SONG], 10)
        self._post(client, k, admin=False, title="Hi")
        assert self._post(client, k, title="  ").status_code == 422
        assert k.song_names.of(self.SONG) == ("Hello", "Adele")

    def test_a_song_that_is_gone_is_reported(self, client, app):
        k = _karaoke(app, [], 10)
        assert self._post(client, k, title="Hi").status_code == 302


def test_the_list_can_go_by_artist(client, app):
    songs = ["/songs/Zed - Apple.mp4", "/songs/The Abc - Zoo.mp4"]
    body = _browse(client, app, songs, "?sort=artist").data.decode()
    assert body.index("Zoo") < body.index("Apple")
    assert _alpha_bar(body)[0] == {"a", "z"}
    assert "sort=artist" in _sort_links(body)["artist"]


def test_a_homemade_version_can_be_told_from_a_downloaded_one(client, app):
    songs = ["/songs/Weezer - Hash Pipe.mp4", "/songs/Weezer - Hash Pipe (BehmKaraoke Version).mp4"]
    body = _browse(client, app, songs, "?partial=1").data.decode()
    assert body.count("homemade-mark") == 1
