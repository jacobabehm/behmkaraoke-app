"""Tests for the YouTube half of the Songs search and its duplicate checks."""

from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.duplicates import DuplicateFinder
from pikaraoke.lib.youtube_dl import SearchResult
from pikaraoke.routes import search as search_routes
from pikaraoke.routes.search import search_bp
from tests.conftest import make_route_app

HELD = SearchResult("Held Song", "https://youtu.be/aaaaaaaaaaa", "aaaaaaaaaaa", "Chan", "3:21")
NEW = SearchResult("Missing Tune", "https://youtu.be/zzzzzzzzzzz", "zzzzzzzzzzz", "Chan", "4:05")
AERIALS = "/songs/System Of A Down - Aerials (Karaoke Version).mp4"
LIKELY = SearchResult(
    "System of a Down - Aerials | Karaoke with Lyrics", "https://youtu.be/bbbbbbbbbbb",
    "bbbbbbbbbbb", "Other", "4:00",
)  # fmt: skip


def _name(path):
    return path.rsplit("/", 1)[1].rsplit(".", 1)[0]


@pytest.fixture
def k():
    k = MagicMock()
    k.song_manager.songs = [AERIALS]
    k.song_manager.display_name_from_path.side_effect = _name
    k.db.get_paths_by_youtube_ids.return_value = {}
    k.download_manager.get_downloads_status.return_value = {"active": None, "pending": []}
    k.queue_manager.enqueue.return_value = [True, "added"]
    search_routes._cached_search.cache_clear()
    with (
        patch("pikaraoke.routes.search.get_karaoke_instance", return_value=k),
        patch("pikaraoke.routes.search.without_lyrics", return_value=set()) as k.without_lyrics,
    ):
        yield k


@pytest.fixture
def app():
    app = make_route_app(search_bp, [])
    app.jinja_env.globals["filename_from_path"] = _name
    return app


def _results(client, found, q="whatever", **params):
    with patch("pikaraoke.routes.search.get_search_results", return_value=found) as search:
        response = client.get("/search/results", query_string={"q": q, **params})
    assert response.status_code == 200
    return response.data.decode(), search


@pytest.mark.parametrize(
    "title, expected",
    [
        ("System of a Down - Aerials | Karaoke with Lyrics", AERIALS),
        ("Aerials (In the Style of System of a Down) [Karaoke]", AERIALS),
        ("System of a Down - Toxicity (Karaoke)", None),
        ("Aerials karaoke", None),
        ("Karaoke Version", None),
    ],
)
def test_duplicate_finder(title, expected):
    assert DuplicateFinder([AERIALS], _name).find(title) == expected


class TestResults:
    def test_new_song_offers_queue_and_save(self, client, k):
        body, _ = _results(client, [NEW])
        assert 'data-ytTitle="Missing Tune"' in body
        assert 'value="https://youtu.be/zzzzzzzzzzz"' in body
        assert "Add to queue" in body and "Save for later" in body
        assert "We may already have this" not in body

    def test_held_video_queues_the_local_copy(self, client, k):
        k.db.get_paths_by_youtube_ids.return_value = {"aaaaaaaaaaa": "/songs/Held Song.mp4"}
        body, _ = _results(client, [HELD])
        assert "In library" in body and "add-song-link" in body
        assert "search_result_items_download" not in body

    def test_another_version_points_at_the_one_we_have(self, client, k):
        body, _ = _results(client, [LIKELY])
        assert "We may already have this" in body
        assert body.index("Queue the one we have") < body.index("Get this version too")

    def test_karaoke_is_added_unless_declined_or_a_link(self, client, k):
        assert _results(client, [], "abba")[1].call_args.args == ("abba karaoke",)
        assert _results(client, [], "abba", non_karaoke="true")[1].call_args.args == ("abba",)
        link = "https://youtu.be/zzzzzzzzzzz"
        assert _results(client, [], link)[1].call_args.args == (link,)

    def test_repeat_searches_are_cached(self, client, k):
        _results(client, [NEW], "same")
        assert not _results(client, [NEW], "same")[1].called


class TestDownload:
    def _post(self, client, queue=True):
        return client.post(
            "/download",
            json={
                "song_url": NEW.url, "song_added_by": "Sam", "song_title": "x", "queue": queue,
            },
        )  # fmt: skip

    def test_new_song_downloads(self, client, k):
        assert self._post(client).status_code == 200
        k.download_manager.queue_download.assert_called_once()

    def test_held_song_is_queued_not_downloaded(self, client, k):
        k.db.get_paths_by_youtube_ids.return_value = {NEW.video_id: AERIALS}
        assert self._post(client).status_code == 200
        k.queue_manager.enqueue.assert_called_once_with(AERIALS, "Sam")
        assert self._post(client, queue=False).status_code == 409
        k.download_manager.queue_download.assert_not_called()

    @pytest.mark.parametrize("where", ["active", "pending"])
    def test_song_already_on_its_way_is_refused(self, client, k, where):
        status = {"active": None, "pending": []}
        if where == "active":
            status["active"] = {"url": NEW.url}
        else:
            status["pending"] = [{"video_url": NEW.url}]
        k.download_manager.get_downloads_status.return_value = status
        assert self._post(client).status_code == 409
        k.download_manager.queue_download.assert_not_called()


@pytest.mark.parametrize("embeddable", [True, False])
def test_preview_falls_back_when_the_uploader_forbids_embedding(client, k, embeddable):
    with (
        patch("pikaraoke.routes.search.is_embeddable", return_value=embeddable),
        patch("pikaraoke.routes.search.get_stream_url", return_value="https://stream"),
    ):
        data = client.get("/preview", query_string={"url": NEW.url}).get_json()
    if embeddable:
        assert data["embed_url"].startswith("https://www.youtube-nocookie.com/embed/zzzzzzzzzzz")
    else:
        assert data == {"stream_url": "https://stream"}


class TestSetAside:
    FOUND = [
        SearchResult("Aerials (Karaoke)", "u", "aaaaaaaaaaa", "Sing King", "4:00", 240),
        SearchResult("Aerials backing track", "u", "bbbbbbbbbbb", "Guitars", "4:00", 240),
        SearchResult("Aerials MIDI karaoke", "u", "ccccccccccc", "Someone", "4:00", 240),
    ]

    def _hidden(self, client, **params):
        html, _ = _results(client, self.FOUND, **params)
        return {
            i
            for i in ("a", "b", "c")
            if f'data-ytID="{i * 11}"' in html
            and " hidden>" in html.split(f'data-ytID="{i * 11}"')[1].split("\n")[0]
        }

    def test_no_lyrics_and_midi_start_hidden(self, client, k):
        k.without_lyrics.return_value = {"b" * 11}
        assert self._hidden(client, q="aerials") == {"b", "c"}

    def test_what_was_asked_for_is_shown(self, client, k):
        assert self._hidden(client, q="aerials midi") == set()
        k.without_lyrics.return_value = {"a" * 11, "b" * 11}
        assert self._hidden(client, q="aerials", non_karaoke="true") == set()
        # hiding everything would leave an empty page
        with patch.object(self, "FOUND", self.FOUND[1:]):
            assert self._hidden(client, q="aerials") == set()

    def test_a_video_that_promises_lyrics_only_gets_a_warning(self, client, k):
        k.without_lyrics.return_value = {"a" * 11, "b" * 11}
        assert self._hidden(client, q="aerials") == {"b", "c"}
        assert _results(client, self.FOUND, q="aerials")[0].count("Could not spot any lyrics") == 1

    def test_an_album_cover_with_sound_is_hidden_whatever_its_title_says(self, client, k):
        cover = SearchResult(
            "Aerials (Karaoke Version)", "u", "b" * 11, "Ameritz Karaoke Band - Topic", "4:00", 240
        )
        with patch.object(self, "FOUND", [self.FOUND[0], cover]):
            assert self._hidden(client, q="aerials") == {"b"}

    def test_library_songs_are_never_hidden(self, client, k):
        k.db.get_paths_by_youtube_ids.return_value = {"c" * 11: AERIALS}
        k.without_lyrics.return_value = {"b" * 11}
        assert self._hidden(client, q="aerials") == {"b"}
