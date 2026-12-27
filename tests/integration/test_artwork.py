"""Tests for artwork validation, size limits, schemes, and obsolete results."""

from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import mock_open, patch

import gi
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

from propan_track.services.artwork import (
    MAX_ARTWORK_BYTES,
    DECODE_EDGE,
    MAX_ARTWORK_DIMENSION,
    dominant_tone,
    ArtworkService,
    fetch_artwork_sync,
    validate_image_bytes,
)
from propan_track.core.cards import NEUTRAL
from propan_track.core.models import PlaybackState, TrackSnapshot
from tests.native import jpeg, native_controller, pixels, settle, until


class TestPalette(unittest.TestCase):
    @staticmethod
    def tone(background, accent=0, side=0):
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 40, 40)
        pixels.fill(background)
        if side:
            pixels.new_subpixbuf(0, 0, side, side).fill(accent)
        return dominant_tone(pixels)

    def test_coherent_dark_accents(self):
        for accent, expected in ((0x490405FF, 0), (0x050944FF, 2/3), (0x044404FF, 1/3)):
            hue, strength = self.tone(0x010101FF, accent, 9)
            self.assertAlmostEqual(hue, expected, delta=1/24)
            self.assertTrue(.25 <= strength < .45)

    def test_no_color_from_gray_desaturated_or_invisible_pixels(self):
        for background in (0xFFFFFFFF, 0x838383FF, 0x080001FF, 0x9A90A7FF, 0x00FF0000):
            self.assertEqual(self.tone(background, 0xFF0000FF, 3), NEUTRAL)

    def test_scattered_noise_and_multiple_hues(self):
        pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 40, 40)
        pixels.fill(0)
        for x in range(0, 40, 4):
            for y in range(0, 40, 4):
                pixels.new_subpixbuf(x, y, 1, 1).fill(0xFF0000FF)
        self.assertEqual(dominant_tone(pixels), NEUTRAL)
        pixels.new_subpixbuf(0, 0, 15, 40).fill(0xFF0000FF)
        pixels.new_subpixbuf(15, 0, 25, 40).fill(0x0000FFFF)
        self.assertEqual(dominant_tone(pixels)[0], 2/3)


class TestArtwork(unittest.TestCase):
    def test_unsupported_schemes_rejected(self) -> None:
        self.assertIsNone(fetch_artwork_sync("data:image/png;base64,AAAA"))
        self.assertIsNone(fetch_artwork_sync("ftp://example.com/cover.png"))
        self.assertIsNone(fetch_artwork_sync("file://remote-host/tmp/cover.png"))

    def test_size_limit_rejected(self) -> None:
        oversized = b"x" * (MAX_ARTWORK_BYTES + 1)
        self.assertIsNone(validate_image_bytes(oversized, "file:///tmp/big.png"))

    def test_valid_local_png_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "cover.png"
            pixels(1, 1).savev(str(img_path), "png", [], [])
            result = fetch_artwork_sync(img_path.as_uri())
            self.assertIsNotNone(result)
            self.assertEqual(result.uri, img_path.as_uri())
            self.assertEqual((result.pixbuf.get_width(), result.pixbuf.get_height()), (1, 1))

    def test_only_pinned_regular_file_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "обложка.png"
            pipe = Path(tmp) / "pipe"
            os.mkfifo(pipe)
            self.assertIsNone(fetch_artwork_sync(pipe.as_uri()))
            self.assertIsNone(fetch_artwork_sync(Path(tmp).as_uri()))
            pixels(5, 2).savev(str(path), "png", [], [])
            for extra in ("?query", "#frag", "%00", "%FF"):
                self.assertIsNone(fetch_artwork_sync(path.as_uri() + extra))
            original = os.fstat

            def swap(fd):
                info = original(fd)
                pipe.replace(path)
                return info

            with patch("propan_track.services.artwork.os.fstat", swap):
                result = fetch_artwork_sync(path.as_uri())
            self.assertEqual(result.pixbuf.get_width(), 5)
            self.assertTrue(path.is_fifo())

    def test_nested_video_mattes_and_square_album_art(self):
        # A 16:9 preview with a centered 4:3 frame and internal letterboxing.
        # Preserve the entire inner frame, even when the bars look technical.
        for edge in (480, 640):
            frame = pixels(edge, 360, 0x151515FF)
            frame.new_subpixbuf(0, 45, edge, 270).fill(0xF06030FF)
            image = pixels(640, 360, 0xFFFFFFFF)
            frame.copy_area(0, 0, edge, 360, image, (640-edge)//2, 0)
            data = image.save_to_bufferv("png", [], [])[1]
            result = validate_image_bytes(data, "file:///thumbnail")
            self.assertEqual(result.pixbuf.get_pixels(), image.get_pixels())
            self.assertEqual(result.preview.get_width(), edge)
            self.assertEqual(result.preview.get_height(), 360)
            actual = pixels(edge, 360)
            result.preview.copy_area(0, 0, edge, 360, actual, 0, 0)
            self.assertEqual(actual.get_pixels(), frame.get_pixels())
        square = pixels(600, 600, 0x050505FF)
        square.new_subpixbuf(80, 80, 440, 440).fill(0x209060FF)
        for fmt in ("png", "jpeg"):
            data = square.save_to_bufferv(fmt, [], [])[1]
            result = validate_image_bytes(data, "file:///album")
            self.assertIs(result.preview, result.pixbuf)
            self.assertEqual((result.preview.get_width(), result.preview.get_height()), (600, 600))
            self.assertIsNone(result.backdrop)

    def test_early_eof_and_malformed_data(self):
        for fmt in ("png", "jpeg"):
            data = pixels(200, 100).save_to_bufferv(fmt, [], [])[1]
            for cut in (2, 12, len(data)//3):
                self.assertIsNone(validate_image_bytes(data[:-cut], "file:///fixture"))
            self.assertIsNone(validate_image_bytes(data[:12] + data[-12:], "file:///fixture"))
        self.assertIsNone(validate_image_bytes(b"RIFF" + bytes(4) + b"WEBP", "file:///fixture"))

    def test_nested_borders_are_content(self):
        image = pixels(320, 180)
        image.new_subpixbuf(20, 20, 280, 140).fill(0x304050ff)
        image.new_subpixbuf(37, 40, 246, 100).fill(0xff4050ff)
        data = image.save_to_bufferv("png", [], [])[1]
        result = validate_image_bytes(data, "file:///fixture")
        self.assertIs(result.preview, result.pixbuf)
        self.assertEqual(result.preview.get_pixels(), image.get_pixels())

    def test_oriented_jpeg(self):
        for orientation, size in ((1, (80, 40)), (6, (40, 80)), (8, (40, 80))):
            result = validate_image_bytes(jpeg(orientation), "file:///test.jpg")
            self.assertEqual((result.pixbuf.get_width(), result.pixbuf.get_height()), size)

    def test_source_and_decode_limits(self):
        for width in (MAX_ARTWORK_DIMENSION, MAX_ARTWORK_DIMENSION+1):
            data = pixels(width, 32).save_to_bufferv("png", [], [])[1]
            result = validate_image_bytes(data, "file:///large.png")
            if width > MAX_ARTWORK_DIMENSION:
                self.assertIsNone(result)
            else:
                self.assertEqual(result.pixbuf.get_width(), DECODE_EDGE)
                self.assertGreater(result.pixbuf.get_height(), 0)

    def test_preview_resolution_and_aspect(self):
        for width, height, expected in (
                (1280, 720, (1280, 720)), (1920, 1080, (1280, 720)),
                (640, 360, (640, 360)), (640, 480, (640, 480)),
                (1600, 1200, (960, 720)), (1280, 1280, (960, 960))):
            with self.subTest(size=(width, height)):
                data = pixels(width, height).save_to_bufferv("png", [], [])[1]
                image = validate_image_bytes(data, "file:///preview").pixbuf
                self.assertEqual((image.get_width(), image.get_height()), expected)
                self.assertLessEqual(image.get_width()*image.get_height(), 960**2)

    def test_padded_preview_preserves_frame_and_samples_center(self):
        for width in (720, 960):
            preview = pixels(1280, 720, 0x284239FF)
            preview.new_subpixbuf((1280-width)//2, 0, width, 720).fill(0x888888FF)
            for fmt in ("png", "jpeg"):
                with self.subTest(width=width, fmt=fmt):
                    data = preview.save_to_bufferv(fmt, [], [])[1]
                    result = validate_image_bytes(data, "file:///preview")
                    self.assertEqual((result.pixbuf.get_width(), result.pixbuf.get_height()), (1280, 720))
                    self.assertEqual((result.preview.get_width(), result.preview.get_height()), (width, 720))
                    if width == 720:
                        self.assertIsNone(result.backdrop)
                    else:
                        self.assertEqual((result.backdrop.get_width(), result.backdrop.get_height()), (8, 8))
                        self.assertEqual(dominant_tone(result.backdrop), NEUTRAL)
                    self.assertEqual(result.tone, NEUTRAL)

    def test_keep_uncertain_or_illustrated_margins(self):
        for start, width, mark in ((70, 180, 9), (70, 180, 69), (40, 240, 311),
                                   (65, 180, None), (60, 200, None)):
            with self.subTest(start=start, width=width, mark=mark):
                preview = pixels(320, 180, 0x284239FF)
                preview.new_subpixbuf(start, 0, width, 180).fill(0x990000FF)
                if mark is not None:
                    preview.new_subpixbuf(mark, 115, 1, 1).fill(0xFFFFFFFF)
                data = preview.save_to_bufferv("png", [], [])[1]
                image = validate_image_bytes(data, "file:///preview").preview
                self.assertEqual((image.get_width(), image.get_height()), (320, 180))

    def test_app_icons_require_provenance_or_exact_bytes(self):
        data = pixels(128, 128).save_to_bufferv("png", [], [])[1]
        for path in ("/usr/share/icons/hicolor/128x128/apps/google-chrome.png",
                     "/usr/share/icons/hicolor/128x128/apps/firefox-esr.png",
                     "/opt/google/chrome/product_logo_128.png"):
            self.assertIsNone(validate_image_bytes(data, "file://" + path))
        for uri in ("file:///tmp/google-chrome.png", "https://example.org/chrome.png",
                    "file:///usr/share/icons/hicolor/128x128/apps/../album.png"):
            self.assertIsNotNone(validate_image_bytes(data, uri))

        with patch.object(Path, "open", mock_open(read_data=data)):
            self.assertIsNone(validate_image_bytes(data, "file:///tmp/anonymous"))
            other = pixels(128, 128, 0x025195FF).save_to_bufferv("png", [], [])[1]
            self.assertIsNotNone(validate_image_bytes(other, "file:///tmp/anonymous"))

    def test_delayed_file_retry_is_bounded_and_does_not_touch_a_hold(self):
        c = native_controller()
        self.addCleanup(c.shutdown)
        with tempfile.TemporaryDirectory() as tmp, patch(
                "propan_track.services.artwork.fetch_artwork_sync", wraps=fetch_artwork_sync) as read:
            path = Path(tmp) / "later.png"
            track = TrackSnapshot(title="A", artwork_uri=path.as_uri())
            c.update("a", "A", PlaybackState.PLAYING, track)
            until(lambda: c.art._timer)
            c.toggle_hold(c.card)
            held = c.card
            path.touch()
            until(lambda: read.call_count == 2 and c.art._timer)
            pixels(5, 6).savev(str(path), "png", [], [])
            for i in range(300):
                c.update("a", "A", PlaybackState.PAUSED if i % 2 else PlaybackState.PLAYING, track)
            until(lambda: c.live.artwork)
            self.assertEqual(read.call_count, 3)
            self.assertIs(c.card, held)
            self.assertFalse(held.can_export_artwork)
            c.toggle_hold(held)
            self.assertTrue(c.card.can_export_artwork)
            path.unlink()
            c.update("b", "B", PlaybackState.PLAYING, track)
            until(lambda: not c.live.artwork_pending)
            self.assertEqual(read.call_count, 6)
            self.assertFalse(c.live.can_export_artwork or c.art._timer or c.art._timeout)
            path.write_bytes(b"bad")
            c.update("c", "C", PlaybackState.PLAYING, track)
            until(lambda: not c.live.artwork_pending)
            self.assertEqual(read.call_count, 7)
            self.assertFalse(c.live.can_export_artwork)

    def test_same_chromium_session_old_file_then_new_bytes(self):
        c = native_controller()
        self.addCleanup(c.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reused"
            pixels(3, 4).savev(str(path), "png", [], [])

            def send(title):
                t = TrackSnapshot(title=title, track_id="/org/chromium/MediaPlayer2/TrackList/Track1",
                                  artwork_uri=path.as_uri())
                c.update("one", "Browser", PlaybackState.PLAYING, t)
                until(lambda: not c.live.artwork_pending)

            send("Alpha")
            self.assertTrue(c.live.can_export_artwork)
            send("Beta")
            self.assertFalse(c.live.can_export_artwork)
            c.update("two", "Browser", PlaybackState.PLAYING, TrackSnapshot(title="Other"))
            c.remove("two")
            until(lambda: not c.live.artwork_pending)
            self.assertFalse(c.live.can_export_artwork)
            pixels(7, 8).savev(str(path), "png", [], [])
            send("Gamma")
            self.assertEqual(c.live.artwork.pixbuf.get_width(), 7)
            # The browser can also publish a new title behind the active player.
            c.update("two", "Browser", PlaybackState.PLAYING, TrackSnapshot(title="Other"))
            send("Background")
            self.assertEqual(c.live.track.title, "Other")
            c.select("one")
            until(lambda: not c.live.artwork_pending)
            self.assertEqual(c.live.track.title, "Background")
            self.assertFalse(c.live.can_export_artwork)
            c.remove("two")
            c.remove("one")
            send("Delta")
            self.assertTrue(c.live.can_export_artwork)

    def test_stale_chromium_file_recovers_within_one_generation(self):
        c = native_controller()
        self.addCleanup(c.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cover"
            pixels(10, 10).savev(str(path), "png", [], [])
            a = TrackSnapshot(title="Alpha", artwork_uri=path.as_uri().replace("file:", "FILE:"))
            b = replace(a, title="Beta", track_id="/org/chromium/MediaPlayer2/2")

            def show(track):
                c.update("chromium.instance1", "Chrome", PlaybackState.PLAYING, track)

            show(a)
            until(lambda: c.card.can_export_artwork)
            show(replace(b, artwork_uri=None))
            with patch("propan_track.services.artwork.fetch_artwork_sync", wraps=fetch_artwork_sync) as read:
                show(b)
                deadline = c.art._deadline
                until(lambda: c.art._timer)
                self.assertFalse(c.card.can_export_artwork)
                c.toggle_hold(c.live)
                for _ in range(500):
                    show(b)
                self.assertEqual(c.art._deadline, deadline)
                until(lambda: c.art._timer and read.call_count == 2)
                self.assertFalse(c.live.can_export_artwork)
                pixels(20, 10).savev(str(path), "png", [], [])
                until(lambda: c.live.can_export_artwork)
                self.assertEqual(c.live.artwork.pixbuf.get_width(), 20)
                self.assertFalse(c.card.can_export_artwork)
                c.toggle_hold(c.card)
                self.assertEqual(read.call_count, 3)
                self.assertFalse(c.art._timeout or c.art._timer)
                show(replace(b, title="Gamma"))
                until(lambda: not c.live.artwork_pending)
                self.assertFalse(c.live.can_export_artwork)
                self.assertEqual(read.call_count, 6)
                show(replace(b, title="Delta"))
                until(lambda: c.art._timer)
                c.remove("chromium.instance1")
                settle(220)
                self.assertEqual(read.call_count, 7)
                self.assertFalse(c.art._timeout or c.art._timer)

    def test_shared_local_album_cover_is_accepted_after_reread(self):
        c = native_controller()
        self.addCleanup(c.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "album.png"
            pixels(11, 8).savev(str(path), "png", [], [])
            for title in ("First", "Second"):
                t = TrackSnapshot(title=title, track_id="/" + title, album="LP", artwork_uri=path.as_uri())
                c.update("local", "Player", PlaybackState.PLAYING, t)
                self.assertTrue(c.live.artwork_pending)
                until(lambda: c.card.can_export_artwork)
                self.assertEqual(c.live.artwork.pixbuf.get_width(), 11)

    def test_worker_submission_failure_releases_slots_and_settles(self):
        service = ArtworkService()
        self.addCleanup(service.shutdown)
        done = []
        with patch.object(service._pool, "submit", side_effect=RuntimeError("worker unavailable")):
            for i in range(3):
                service.request("file:///unread", lambda _, result: done.append(result))
                until(lambda: len(done) > i)
                self.assertFalse(service._active or service._timeout or service._waiting)
        self.assertEqual(done, [None] * 3)

    def test_retry_cancelled_on_supersession_and_close(self):
        service = ArtworkService()
        self.addCleanup(service.shutdown)
        delivered = []
        with tempfile.TemporaryDirectory() as tmp, patch(
                "propan_track.services.artwork.fetch_artwork_sync", wraps=fetch_artwork_sync) as read:
            for name in ("a", "b"):
                service.request((Path(tmp)/name).as_uri(), lambda *args: delivered.append(args))
                until(lambda: service._timer)
            service.shutdown()
            settle(220)
            self.assertEqual(read.call_count, 2)
            self.assertFalse(delivered or service._timer or service._timeout or service._waiting)

    def test_empty_requests_coalesce_before_dispatch(self):
        service = ArtworkService()
        self.addCleanup(service.shutdown)
        delivered = []
        with patch.object(service, "_deliver", wraps=service._deliver) as dispatch:
            for _ in range(1000):
                last = service.request(None, lambda generation, _: delivered.append(generation))
            until(lambda: delivered)
            self.assertEqual(delivered, [last])
            dispatch.assert_called_once()

    def test_obsolete_artwork_generation_ignored(self) -> None:
        service = ArtworkService()
        try:
            delivered: list[int] = []
            gen1 = service.request(None, lambda g, _r: delivered.append(g))
            gen2 = service.request(None, lambda g, _r: delivered.append(g))
            self.assertNotEqual(gen1, gen2)
            # Simulate late delivery for gen1 when current generation is gen2.
            service._deliver(gen1, None, lambda g, _r: delivered.append(g))
            self.assertNotIn(gen1, delivered)
        finally:
            service.shutdown()


if __name__ == "__main__":
    unittest.main()
