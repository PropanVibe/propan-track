"""Tests for metadata normalization and search query building."""

import unittest

from propan_track.core.models import TrackSnapshot
from propan_track.core.search import (
    build_search_query,
    build_search_url,
    copy_formats,
)


class TestModels(unittest.TestCase):
    def test_display_and_original_fields(self):
        title = "ЛЕТО,\tCafé —  Линия\nморя"
        artists = ("Лето", "Cafe\u0301", "лето", "CAFÉ")
        track = TrackSnapshot.from_raw(title=title, artists=artists, album="Линия  моря")
        self.assertEqual(track.combined_display, "Лето, Cafe\u0301 — Линия моря")
        self.assertEqual(build_search_query(track), "Лето, Cafe\u0301 Линия моря")
        self.assertIsNone(track.album_display)
        self.assertEqual((track.title, track.artists), (title, artists))
        self.assertEqual(copy_formats(track), {})
        self.assertEqual((track.original_artists, track.album), (", ".join(artists), "Линия  моря"))

    def test_complete_source_list_in_title(self):
        artists = ("Маяк", "МАЯК", "Straße")
        title = "МАЯК,  Маяк,\tSTRASSE – Ветер\u00a0 (Live)"
        track = TrackSnapshot.from_raw(artists=artists, title=title, album="ВЕТЕР (LIVE)")
        self.assertEqual(track.combined_display, "Маяк, Straße — Ветер (Live)")
        self.assertEqual(build_search_query(track), "Маяк, Straße Ветер (Live)")
        self.assertIsNone(track.album_display)
        copies = copy_formats(track)
        self.assertNotIn("Только альбом", copies)
        self.assertNotIn("Полные сведения", copies)
        self.assertEqual((track.original_artists, track.title, track.album),
                         ("Маяк, МАЯК, Straße", title, "ВЕТЕР (LIVE)"))
        for ambiguous in ("Маяк, Маяк — Ветер", "Straße, Маяк — Ветер", "Маяк, Маяк, Straße —"):
            self.assertEqual(TrackSnapshot(artists=artists, title=ambiguous).title_display, ambiguous)

    def test_explicit_prefix_only(self):
        for title in ("Лето", "Лето —", "Летотеатр — Сеанс", "Лето-театр",
                      "Лето и гости — Концерт", "Лето: Сеанс", "Лето & Гости - Сеанс"):
            self.assertEqual(TrackSnapshot.from_raw(artists="Лето", title=title).title_display, title)
        for dash in ("-", "–", "—"):
            song = "Ночь (Live) [Lyrics] (Official Video) (Remastered)"
            track = TrackSnapshot.from_raw(artists="А — Б", title=f"А — Б {dash} {song}")
            self.assertEqual(track.title_display, song)
        partial = TrackSnapshot(artists=("А", "Б"), title="А — Песня")
        self.assertEqual(partial.title_display, partial.title)

    def test_single_fields_and_unsplit_names(self):
        name = "Earth, Wind & Fire"
        solo = TrackSnapshot.from_raw(artists=f"{name}, {name}")
        self.assertEqual(solo.display_artists, (f"{name}, {name}",))
        self.assertEqual(solo.combined_display, solo.original_artists)
        track = TrackSnapshot.from_raw(title="Без\u00a0 \nимени", album="Диск\t 1")
        self.assertEqual(track.combined_display, "Без имени")
        self.assertEqual(track.album_display, "Диск 1")
        self.assertEqual(copy_formats(track), {})
        self.assertEqual(build_search_query(track), "Без имени")

    def test_album_display_preserves_metadata(self):
        album = "CAFE\u0301\u00a0  STRASSE"
        track = TrackSnapshot.from_raw(title="Café Straße", album=album, duration_us=205_000_000)
        self.assertIsNone(track.album_display)
        self.assertEqual(track.album, album)
        self.assertEqual(copy_formats(track), {})
        self.assertEqual(track.with_edits(title="Cafe Straße", album=album).album_display, "CAFE\u0301 STRASSE")
        self.assertEqual(TrackSnapshot(album=album).album_display, "CAFE\u0301 STRASSE")

    def test_extension_documents_are_not_music(self):
        for uri in ("chrome-extension://example/offscreen/offscreen.html",
                    "MOZ-extension://example/path?q=1#part"):
            snap = TrackSnapshot.from_raw(title=f"  {uri}\n", artists=[None, "", uri],
                                          album=uri, duration_us=9000000, source_uri=uri,
                                          artwork_uri="file:///cover.png")
            self.assertFalse(snap.has_usable_metadata)
            self.assertEqual((snap.combined_display, copy_formats(snap), build_search_query(snap)),
                             ("", {}, ""))
            self.assertIsNone(build_search_url(build_search_query(snap)))
            partial = TrackSnapshot.from_raw(title=uri, artists=["Ю", uri, "Élan"], album=uri)
            self.assertEqual(partial.artists, ("Ю", "Élan"))
            self.assertEqual(partial.combined_display, "Ю, Élan")
            self.assertEqual(build_search_query(partial), "Ю, Élan")
            self.assertEqual(copy_formats(partial), {})
            self.assertEqual(partial.with_edits(title=uri, artists=uri).title, uri)

    def test_url_like_music_titles_are_preserved(self):
        for title in ("https://example.org/listen", "file:///music/песня.mp3",
                      "FREE — chrome-extension://example/test (SOLD) Type Beat",
                      "moz-extension://example/song Live"):
            snap = TrackSnapshot.from_raw(title=title)
            self.assertEqual(snap.combined_display, title)
            self.assertEqual(build_search_query(snap), title)

    def test_missing_and_malformed_metadata(self) -> None:
        snap = TrackSnapshot.from_raw(
            title="   ",
            artists=12345,
            album=None,
            artwork_uri=99,
            source_uri="not a url",
            duration_us=-500,
        )
        self.assertIsNone(snap.title)
        self.assertEqual(snap.artists, ())
        self.assertIsNone(snap.album)
        self.assertIsNone(snap.artwork_uri)
        self.assertIsNone(snap.duration_us)
        self.assertIsNone(snap.http_source_uri)
        self.assertFalse(snap.has_usable_metadata)
        self.assertEqual(snap.combined_display, "")

    def test_preserves_original_title_without_splitting(self) -> None:
        snap = TrackSnapshot.from_raw(
            title="Artist - Track (Live) [Remaster]  ",
            artists=["  First Artist ", "", "Second Artist"],
        )
        self.assertEqual(snap.title, "Artist - Track (Live) [Remaster]")
        self.assertEqual(snap.artists, ("First Artist", "Second Artist"))
        self.assertEqual(snap.artists_display, "First Artist, Second Artist")
        self.assertEqual(
            snap.combined_display,
            "First Artist, Second Artist — Artist - Track (Live) [Remaster]",
        )

    def test_unicode_and_duration_formatting(self) -> None:
        snap = TrackSnapshot.from_raw(
            title="Высота над горизонтом",
            artists=["Лето"],
            duration_us=225_000_000,
            source_uri="https://music.example.com/track?id=1",
        )
        self.assertEqual(snap.duration_display, "3:45")
        self.assertEqual(snap.http_source_uri, "https://music.example.com/track?id=1")


class TestSearch(unittest.TestCase):
    def test_search_query_and_google_encoding(self) -> None:
        snap = TrackSnapshot.from_raw(
            title="Sample Mix (Remastered)",
            artists=["Test Ensemble"],
        )
        self.assertEqual(
            build_search_query(snap),
            "Test Ensemble Sample Mix (Remastered)",
        )

        url = build_search_url("Лето & Co")
        self.assertEqual(url, "https://www.google.com/search?q=%D0%9B%D0%B5%D1%82%D0%BE+%26+Co")

    def test_duplication_avoidance(self) -> None:
        # Reported example
        snap = TrackSnapshot.from_raw(
            title="Sublab & Azaleh - Cosmica",
            artists=["Sublab"],
        )
        self.assertEqual(build_search_query(snap), "Sublab & Azaleh - Cosmica")

        # Case differences
        snap_case = TrackSnapshot.from_raw(
            title="sublab - Cosmica",
            artists=["Sublab"],
        )
        self.assertEqual(build_search_query(snap_case), "Sublab Cosmica")

        # Similar but unrelated prefix must NOT be stripped
        snap_prefix = TrackSnapshot.from_raw(
            title="Sublime - Santeria",
            artists=["Sub"],
        )
        self.assertEqual(build_search_query(snap_prefix), "Sub Sublime - Santeria")

        # Multiple artists
        snap_multi = TrackSnapshot.from_raw(
            title="Artist A, Artist B - Track",
            artists=["Artist A", "Artist B"],
        )
        self.assertEqual(build_search_query(snap_multi), "Artist A, Artist B Track")

        # Multiple artists: only suppress when all known artists are in title
        snap_multi_partial = TrackSnapshot.from_raw(
            title="Sublab - Cosmica",
            artists=["Sublab", "Azaleh"],
        )
        self.assertEqual(build_search_query(snap_multi_partial), "Sublab, Azaleh Sublab - Cosmica")

        # Invalid durations
        for bad in (9223372036854775807, float("nan"), float("inf"), float("-inf"), True, False, 0, -5):
            self.assertIsNone(TrackSnapshot.from_raw(title="T", duration_us=bad).duration_display)

        # Unicode
        snap_uni = TrackSnapshot.from_raw(
            title="Лето — Линия моря",
            artists=["Лето"],
        )
        self.assertEqual(build_search_query(snap_uni), "Лето Линия моря")

    def test_search_matches_whole_unicode_names(self):
        title = "Cafe\u0301 & A+B — Live"
        track = TrackSnapshot(artists=("Café", "A+B"), title=title)
        self.assertEqual(track.title_display, title)
        self.assertEqual(build_search_query(track), title)
        partial = TrackSnapshot(artists=("Маяк", "Лето"), title="Маяк — Летотеатр")
        self.assertEqual(build_search_query(partial), "Маяк, Лето Маяк — Летотеатр")

    def test_empty_search_query(self) -> None:
        empty = TrackSnapshot()
        self.assertEqual(build_search_query(empty), "")
        self.assertIsNone(build_search_url("   "))




class TestOutputs(unittest.TestCase):
    def test_spotify_single_uses_one_projection_for_every_format(self):
        url = "https://example.org/track/1"
        title, artists = "МАЯК — Café\t  Straße", ("Маяк", "маяк", "МАЯК")
        for album in ("Café Straße", "CAFÉ STRASSE", "Cafe\u0301\u00a0 STRASSE",
                      "Café\n Straße", "маяк — Café Straße"):
            with self.subTest(album=album):
                track = TrackSnapshot.from_raw(source_id="spotify", title=title, artists=artists,
                                               album=album, source_uri=url, duration_us=205_000_000)
                text = "Маяк — Café Straße"
                self.assertEqual(track.combined_display, text)
                self.assertEqual(copy_formats(track), {
                    "text_with_link": f"{text}\n{url}", "copy_link": url,
                })
                self.assertEqual((track.title, track.artists, track.album), (title, artists, album))

    def test_distinct_album_preserved_but_excluded_from_copy(self):
        track = TrackSnapshot.from_raw(title="Ночь", artists=("Лето", "ЛЕТО"),
                                       album="Ночь\t (Live)", duration_us=61000000)
        self.assertEqual(track.album_display, "Ночь (Live)")
        self.assertEqual(copy_formats(track), {})
        edited = track.with_edits(title="Лето — Ночь (LIVE)", artists=track.artists, album=track.album)
        self.assertEqual(edited.combined_display, "Лето — Ночь (LIVE)")
        self.assertEqual(copy_formats(edited), {})
        self.assertEqual((track.title, track.artists, track.album), ("Ночь", ("Лето", "ЛЕТО"), "Ночь\t (Live)"))

    def test_link_actions_require_url(self):
        for link in (None, "https://example.org/song"):
            track = TrackSnapshot.from_raw(title="Ночь", album="ноЧЬ", source_uri=link)
            self.assertEqual(copy_formats(track), {"text_with_link": f"Ночь\n{link}", "copy_link": link} if link else {})

    def test_available_fields_and_links(self):
        for key in ("title", "artists"):
            track = TrackSnapshot.from_raw(**{key: "Ёж — Live (feat. Ë) 🎶"})
            self.assertEqual(track.combined_display, "Ёж — Live (feat. Ë) 🎶")
            self.assertNotIn("Только альбом", copy_formats(track))
        self.assertEqual(copy_formats(TrackSnapshot()), {})
        track = TrackSnapshot.from_raw(title="A&B", artists="C", album="Z", duration_us=9000000,
                                      source_uri="https://example.org/a?b=c")
        self.assertEqual(copy_formats(track)["copy_link"],
                         "https://example.org/a?b=c")
        self.assertEqual(copy_formats(track)["text_with_link"],
                         "C — A&B\nhttps://example.org/a?b=c")
        for link in ("file:///private", "https://host:bad", "https://x y", "http://:90",
                     "http://user:pass@host", "https://host/a\x7fb"):
            snap = TrackSnapshot(title="A", source_uri=link)
            self.assertEqual(copy_formats(snap), {})

    def test_links_independent_of_album_and_duration(self):
        url = "https://example.org/song"
        for artists in ((), ("Маяк", "МАЯК")):
            for album in (None, "НОЧЬ", "Ночь (Live)", "Маяк", url):
                for link in (None, url, "file:///music/song.flac", "https://host:bad"):
                    for duration in (None, 205000000):
                        with self.subTest(artists=artists, album=album, link=link, duration=duration):
                            track = TrackSnapshot(title="Ночь", artists=artists, album=album,
                                                  source_uri=link, duration_us=duration)
                            text = "Маяк — Ночь" if artists else "Ночь"
                            expected = {}
                            if link == url:
                                expected["text_with_link"] = text + "\n" + url
                                expected["copy_link"] = url
                            self.assertEqual(track.combined_display, text)
                            self.assertEqual(copy_formats(track), expected)
                            self.assertEqual(len({text, *expected.values()}), len(expected) + 1)
