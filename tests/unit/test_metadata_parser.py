"""Unit tests for metadata_parser module."""

import pytest

from pikaraoke.lib.metadata_parser import (
    is_discardable_qualifier,
    regex_tidy,
    sanitize_filename,
    youtube_id_suffix,
)


class TestSanitizeFilename:
    def test_path_separators_go_on_posix_too(self, monkeypatch):
        """A name of '../../x' on a Pi used to move the song out of the library."""
        monkeypatch.setattr("pikaraoke.lib.metadata_parser.is_windows", lambda: False)
        assert sanitize_filename("../../home/pi/x") == "..-..-home-pi-x"
        assert sanitize_filename("a\\b") == "a-b"

    def test_illegal_characters_get_the_stand_in_they_deserve(self, monkeypatch):
        """A dash for everything reads as corruption: Bobby -Boris- Pickett for a
        nickname, What Does the Fox Say- for a question."""
        monkeypatch.setattr("pikaraoke.lib.metadata_parser.is_windows", lambda: True)
        assert sanitize_filename('Bobby "Boris" Pickett') == "Bobby 'Boris' Pickett"
        assert sanitize_filename("Ylvis - What Does the Fox Say?") == (
            "Ylvis - What Does the Fox Say"
        )
        # A dash where it stands in for structure, not for punctuation
        assert sanitize_filename("AC/DC - T.N.T.") == "AC-DC - T.N.T."
        assert sanitize_filename("Cee Lo Green - F**k You") == "Cee Lo Green - F--k You"

    def test_a_dropped_character_leaves_no_dangling_separator(self, monkeypatch):
        """The substitution runs at the end as readily as the middle, and a name
        ending in a stray dash looks truncated rather than sanitized."""
        monkeypatch.setattr("pikaraoke.lib.metadata_parser.is_windows", lambda: True)
        assert sanitize_filename("Blondie - Rip Her to Shreds*") == "Blondie - Rip Her to Shreds"
        assert sanitize_filename("Prince - 1999?") == "Prince - 1999"

    def test_a_name_is_never_sanitized_away_to_nothing(self, monkeypatch):
        """The rename route checks for an empty name before sanitizing, so a name
        emptied here would build a path of bare extension -- a hidden file."""
        monkeypatch.setattr("pikaraoke.lib.metadata_parser.is_windows", lambda: True)
        assert sanitize_filename("---") == "---"
        assert sanitize_filename("?") == "-"
        assert sanitize_filename("") == ""

    def test_posix_legal_characters_survive(self, monkeypatch):
        """Colons and question marks are legal on POSIX and appear in real titles."""
        monkeypatch.setattr("pikaraoke.lib.metadata_parser.is_windows", lambda: False)
        assert sanitize_filename("Who's Next: Part 2?") == "Who's Next: Part 2?"


class TestIsDiscardableQualifier:
    """Which bracketed text a rename may drop, and which names another recording."""

    def test_production_noise_is_discardable(self):
        for text in (
            "Official Video",
            "Official Music Video",
            "Karaoke",
            "Karaoke Version",
            "HD",
            "Lyrics",
            "With Lyrics",
            "Original Key",
            "カラオケ",
            "2011",
        ):
            assert is_discardable_qualifier(text), text

    def test_recording_variants_are_not_discardable(self):
        """Dropping one of these renames a recording into a different one, which
        can collide with the studio cut already filed beside it."""
        for text in (
            "Live",
            "Acoustic",
            "Lower Key",
            "Higher Key",
            "Remastered 2010",
            "2011 Remaster",
            "Unplugged",
            "Single Edit",
            "Club Mix",
            "Mono Version",
            "BBC Session",
            "Alternate Take",
            "Taylor's Version",
        ):
            assert not is_discardable_qualifier(text), text

    def test_an_attribution_is_discardable(self):
        """regex_tidy moves the artist out to the other side of the separator,
        so the bracket it came from is spent, not lost."""
        for text in ("Made Famous by Julie London", "In the Style of ABBA", "by Adele"):
            assert is_discardable_qualifier(text), text

    def test_an_unknown_qualifier_fails_closed(self):
        """The point of the whitelist: a release form nobody listed is kept."""
        assert not is_discardable_qualifier("Rarities Box Set")


VALID_RESPONSE = {
    "results": {"trackmatches": {"track": [{"name": "Viva La Vida", "artist": "Coldplay"}]}}
}

RATE_LIMIT_RESPONSE = {"error": 29, "message": "Rate limit exceeded"}


class TestRegexTidy:
    """Tests for the regex_tidy function."""

    def test_strips_trailing_karaoke(self):
        assert regex_tidy("Artist - Song karaoke") == "Artist - Song"

    def test_strips_trailing_hd(self):
        assert regex_tidy("Artist - Song HD") == "Artist - Song"

    def test_strips_trailing_instrumental(self):
        assert regex_tidy("Artist - Song instrumental") == "Artist - Song"

    def test_strips_trailing_lyrics(self):
        assert regex_tidy("Artist - Song lyrics") == "Artist - Song"

    def test_strips_trailing_with_lyrics(self):
        assert regex_tidy("Artist - Song with lyrics") == "Artist - Song"

    def test_strips_trailing_parenthesised_content(self):
        assert regex_tidy("Artist - Song (Official Video)") == "Artist - Song"

    def test_strips_trailing_bracketed_content(self):
        assert regex_tidy("Artist - Song [HD]") == "Artist - Song"

    def test_replaces_underscores(self):
        result = regex_tidy("Artist_Name - Song_Title")
        assert "_" not in result
        assert "Artist Name - Song Title" == result

    def test_removes_emoji(self):
        result = regex_tidy("Artist - Song \U0001f3a4")
        assert "\U0001f3a4" not in result

    def test_emoji_removal_preserves_word_boundaries(self):
        result = regex_tidy("CAKE _ I Will Survive\U0001f3a4HQ Karaoke\U0001f3a4")
        assert result == "CAKE I Will Survive"

    def test_normalizes_em_dash(self):
        assert regex_tidy("Artist \u2014 Song") == "Artist - Song"

    def test_normalizes_en_dash(self):
        assert regex_tidy("Artist \u2013 Song") == "Artist - Song"

    def test_strips_trailing_dash(self):
        assert regex_tidy("Artist - Song -") == "Artist - Song"

    def test_collapses_whitespace(self):
        result = regex_tidy("Artist  -  Song   Title")
        assert "  " not in result

    def test_attribution_made_famous_by(self):
        result = regex_tidy("My Heart Will Go On (Made Famous by Celine Dion)")
        assert result == "My Heart Will Go On - Celine Dion"

    def test_attribution_in_the_style_of(self):
        result = regex_tidy("Bohemian Rhapsody (In the Style of Queen)")
        assert result == "Bohemian Rhapsody - Queen"

    def test_attribution_originally_performed_by(self):
        result = regex_tidy("Yesterday (Originally Performed by The Beatles)")
        assert result == "Yesterday - The Beatles"

    def test_attribution_inline_trailing(self):
        result = regex_tidy("Sweet Caroline made famous by Neil Diamond")
        assert result == "Sweet Caroline - Neil Diamond"

    def test_strips_karaoke_version_from_source(self):
        assert (
            regex_tidy("ABBA - Fernando - Karaoke Version from Zoom Karaoke") == "ABBA - Fernando"
        )

    def test_strips_karaoke_from_source(self):
        assert regex_tidy("Artist - Song Karaoke from KaraFun") == "Artist - Song"

    def test_strips_karaoke_dash_source(self):
        assert regex_tidy("Artist - Song - Karaoke - Sing King") == "Artist - Song"

    def test_strips_karaoke_by_source(self):
        assert regex_tidy("Artist - Song - Karaoke by Stingray") == "Artist - Song"

    def test_a_closed_karaoke_bracket_makes_by_an_attribution(self):
        """The bracket is the whole difference: "Karaoke by Stingray" names the
        vendor who cut the track, "[Karaoke] by Stingray" names the artist."""
        assert regex_tidy("Song [Karaoke Version] by Julie London") == "Song - Julie London"
        assert regex_tidy("Song (Karaoke) by Julie London") == "Song - Julie London"
        assert regex_tidy("Song [Karaoke by Stingray]") == "Song"

    def test_no_dangling_separator_after_noise_and_attribution_removal(self):
        result = regex_tidy("Fernando - KARAOKE VERSION - as popularized by ABBA")
        assert result == "Fernando - ABBA"

    def test_preserves_cjk_title(self):
        result = regex_tidy(
            "\u5bb9\u6613\u53d7\u50b7\u7684\u5973\u4eba-\u738b\u9756\u96ef-\u4f34\u594f KARAOKE"
        )
        assert "\u5bb9\u6613\u53d7\u50b7\u7684\u5973\u4eba" in result
        assert "\u738b\u9756\u96ef" in result

    def test_no_dangling_open_paren_after_noise_removal(self):
        result = regex_tidy(
            "Paul Kelly - Firewood and Candles (Karaoke Version) with Lyrics HD Vocal-Star Karaoke"
        )
        assert result == "Paul Kelly - Firewood and Candles"

    def test_preserves_feat_parenthetical(self):
        assert regex_tidy("Artist - Song (feat. Other)") == "Artist - Song (feat. Other)"

    def test_preserves_ft_parenthetical(self):
        assert regex_tidy("Artist - Song (ft. Other Artist)") == "Artist - Song (ft. Other Artist)"

    def test_strips_feat_bracketed(self):
        assert regex_tidy("Artist - Song [feat. Other]") == "Artist - Song"

    def test_strips_leading_karaoke_label(self):
        result = regex_tidy("KARAOKE - Cry Me a River by Julie London")
        assert result == "Cry Me a River by Julie London"

    def test_strips_leading_instrumental_label(self):
        assert regex_tidy("Instrumental - Artist - Song") == "Artist - Song"

    def test_strips_leading_official_video_with_pipe(self):
        assert regex_tidy("Official Video | Artist - Song") == "Artist - Song"

    def test_strips_leading_official_music_video(self):
        assert regex_tidy("Official Music Video - Artist - Song") == "Artist - Song"

    def test_no_change_when_clean(self):
        assert regex_tidy("Artist - Song Title") == "Artist - Song Title"

    # -- CJK dash normalization (Kana / Hangul) --------------------------------

    def test_cjk_dash_normalizes_katakana(self):
        assert regex_tidy("アーティスト-曲名") == "アーティスト - 曲名"

    def test_cjk_dash_normalizes_hangul(self):
        assert regex_tidy("가수-노래제목") == "가수 - 노래제목"

    def test_cjk_dash_normalizes_hiragana(self):
        assert regex_tidy("あいみょん-マリーゴールド") == "あいみょん - マリーゴールド"

    # -- Japanese corner brackets ----------------------------------------------

    def test_strips_corner_bracket_label(self):
        assert regex_tidy("Song Title「カラオケ」") == "Song Title"

    def test_strips_corner_bracket_with_content(self):
        assert regex_tidy("曲名「歌ってみた」- Artist") == "曲名 - Artist"

    def test_unwraps_white_corner_bracket_title(self):
        assert regex_tidy("Singer -『Song Title』") == "Singer - Song Title"

    def test_strips_white_corner_bracket_noise(self):
        assert regex_tidy("Song Title『カラオケ』") == "Song Title"

    def test_strips_white_corner_bracket_ktv(self):
        assert regex_tidy("Song Title『KTV』") == "Song Title"

    # -- Japanese trailing noise -----------------------------------------------

    def test_strips_trailing_uttemita(self):
        assert regex_tidy("Artist - Song 歌ってみた") == "Artist - Song"

    def test_strips_trailing_off_vocal_ja(self):
        assert regex_tidy("Artist - Song オフボーカル") == "Artist - Song"

    def test_strips_trailing_vocaloid(self):
        assert regex_tidy("Artist - Song ボカロ") == "Artist - Song"

    def test_strips_trailing_cover_ja(self):
        assert regex_tidy("Artist - Song カバー") == "Artist - Song"

    # -- Korean trailing noise -------------------------------------------------

    def test_strips_trailing_noraebang(self):
        assert regex_tidy("Artist - Song 노래방") == "Artist - Song"

    def test_strips_trailing_keumyoung(self):
        assert regex_tidy("Artist - Song 금영") == "Artist - Song"

    def test_strips_trailing_taejin(self):
        assert regex_tidy("Artist - Song 태진") == "Artist - Song"

    def test_strips_trailing_tj(self):
        assert regex_tidy("Artist - Song TJ") == "Artist - Song"

    def test_strips_trailing_mr(self):
        assert regex_tidy("Artist - Song MR") == "Artist - Song"

    # -- Korean leading noise --------------------------------------------------

    def test_strips_leading_noraebang(self):
        assert regex_tidy("노래방 - Song Title") == "Song Title"

    def test_strips_leading_bracket_tj_noraebang(self):
        assert regex_tidy("[TJ노래방] APT. - Artist") == "APT. - Artist"

    def test_strips_leading_bracket_karaoke(self):
        assert regex_tidy("[Karaoke] Artist - Song") == "Artist - Song"

    # -- Bracket noise detection with Korean -----------------------------------

    def test_strips_angle_bracket_noraebang(self):
        assert regex_tidy("Song Title《노래방》") == "Song Title"

    def test_strips_white_corner_bracket_noraebang(self):
        assert regex_tidy("Song Title『노래방』") == "Song Title"

    # -- Realistic CJK integration tests ---------------------------------------

    def test_japanese_karaoke_filename(self):
        assert regex_tidy("YOASOBI-夜に駆ける「カラオケ」歌ってみた") == "YOASOBI - 夜に駆ける"

    def test_korean_karaoke_filename(self):
        assert regex_tidy("BTS - Dynamite 노래방 MR") == "BTS - Dynamite"

    def test_korean_tj_noraebang_full(self):
        result = regex_tidy("[TJ노래방] APT. - 로제(ROSE),Bruno Mars _ TJ Karaoke")
        assert result == "APT. - 로제(ROSE),Bruno Mars"

    def test_chinese_title_in_white_corner_brackets(self):
        assert regex_tidy("周杰倫 -『稻香』") == "周杰倫 - 稻香"


class TestYoutubeIdSuffix:
    """Tests for the youtube_id_suffix function."""

    def test_pikaraoke_format(self):
        assert youtube_id_suffix("/songs/Artist - Song---dQw4w9WgXcQ.mp4") == "---dQw4w9WgXcQ"

    def test_ytdlp_bracket_format(self):
        assert youtube_id_suffix("/songs/Artist - Song [dQw4w9WgXcQ].mp4") == " [dQw4w9WgXcQ]"

    def test_no_youtube_id(self):
        assert youtube_id_suffix("/songs/My Song.mp4") == ""

    def test_short_bracket_not_matched(self):
        assert youtube_id_suffix("/songs/Song [short].mp4") == ""
