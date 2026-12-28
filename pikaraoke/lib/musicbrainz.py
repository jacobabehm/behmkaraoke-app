"""Looks up how an artist is spelled in MusicBrainz, which also lists misspellings."""

import logging
import time

from pikaraoke.lib.song_display import same_key

_ADDRESS = "https://musicbrainz.org/ws/2/artist"
_CLIENT = "KaraokeSongNames/1.0"
# It allows one question a second, and turns some away at busy times.
_WAITS = (1.5, 4.0, 8.0)
_REAL_NAMES = ("Artist name", "Legal name")
_HYPHENS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2019": "'", "\u2018": "'"})


def _search(name: str) -> list[dict] | None:
    # Imported late: loading it before gevent patches ssl breaks every HTTPS call.
    import requests

    quoted = name.replace("\\", " ").replace('"', " ").strip()
    query = {"query": f'artist:"{quoted}" OR alias:"{quoted}"', "limit": 5, "fmt": "json"}
    for wait in _WAITS:
        time.sleep(wait)
        try:
            answer = requests.get(
                _ADDRESS, params=query, headers={"User-Agent": _CLIENT}, timeout=15
            )
            if answer.status_code == 200:
                return answer.json()["artists"]
        except (requests.RequestException, ValueError, KeyError) as e:
            logging.warning(f"MusicBrainz did not answer about {name}: {e}")
    return None


def pick_artist(name: str, artists: list[dict]) -> str:
    """The right spelling of `name` among what a search for it found, best match first."""
    key = same_key(name)
    best = artists[0]["score"] if artists else 0
    known = [(a["name"].translate(_HYPHENS), a) for a in artists]
    # Two acts can differ only in capitals, such as Hardy and HARDY.
    if any(found == name and a["score"] >= best - 5 for found, a in known):
        return name
    for found, artist in known:
        if key and same_key(found) == key:
            return found
        # Marked as a name of their own, it is no mistake: The Jackson 5 became The Jacksons.
        wrong = [a["name"] for a in artist.get("aliases", []) if a.get("type") not in _REAL_NAMES]
        if key and key in map(same_key, wrong):
            # "Wings" is what it calls "Paul McCartney & Wings". Keep the name people know.
            return name if same_key(found) in key else found
    return name


def spell_artist(name: str) -> str | None:
    """An artist's name spelled right, or as it was when unknown. None without an answer."""
    artists = _search(name)
    return None if artists is None else pick_artist(name, artists)
