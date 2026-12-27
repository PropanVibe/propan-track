"""Two real MPRIS endpoints on the test bus. Only the first file read is delayed."""

from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from gi.repository import Gio, GLib

from propan_track.core.models import PlaybackState
from propan_track.core.search import build_search_query, copy_formats
from propan_track.services import artwork, mpris
from tests.native import native_controller, pixels, settle, until


def serve(name):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    path = "/org/mpris/MediaPlayer2"
    root = "org.mpris.MediaPlayer2"
    player = root + ".Player"
    info = Gio.DBusNodeInfo.new_for_xml(f"""
        <node><interface name="{root}">
          <property name="Identity" type="s" access="read"/>
        </interface><interface name="{player}">
          <property name="Metadata" type="a{{sv}}" access="read"/>
          <property name="PlaybackStatus" type="s" access="read"/>
        </interface></node>""")
    variant = GLib.Variant
    props = {"Identity": variant("s", "Плеер"), "PlaybackStatus": variant("s", "Playing"),
             "Metadata": variant("a{sv}", {})}
    for interface in info.interfaces:
        bus.register_object(path, interface, None, lambda *args: props[args[-1]], None)
    Gio.bus_own_name_on_connection(bus, root + "." + name, 0, None, None)
    loop = GLib.MainLoop()

    def update(stream, _):
        line = stream.readline()
        if not line:
            loop.quit()
            return False
        title, _, uri = line.strip().partition(" ")
        if title in ("Paused", "Playing", "Stopped"):
            changes = {"PlaybackStatus": variant("s", title)}
        else:
            title, _, artist = title.partition("|")
            meta = {"xesam:title": variant("s", title), "mpris:trackid": variant("o", "/same")}
            if artist:
                meta["xesam:artist"] = variant("as", [artist])
            if uri:
                meta["mpris:artUrl"] = variant("s", uri)
            changes = {"Metadata": variant("a{sv}", meta)}
        props.update(changes)
        bus.emit_signal(None, path, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                        variant("(sa{sv}as)", (player, changes, [])))
        return True

    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, update)
    loop.run()


@contextmanager
def player(name):
    command = [sys.executable, "-EB", "-m", "tests.integration.test_mpris", name]
    with subprocess.Popen(command, stdin=subprocess.PIPE, text=True) as process:
        try:
            yield lambda message: print(message, file=process.stdin, flush=True)
        finally:
            process.stdin.close()
            try:
                if process.wait(3):
                    raise AssertionError("MPRIS fixture failed")
            except subprocess.TimeoutExpired:
                process.kill()
                raise


class Endpoint:
    """A distinct bus owner. Keep replies pending across changes and replacement."""

    def __init__(self, test, sid):
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION),
            flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        test.addCleanup(self.bus.close_sync, None)
        self.name = mpris.ROOT + "." + sid
        self.calls = {"Get": [], "GetAll": []}

    def acquire(self, replace=False):
        reply = self.bus.call_sync(mpris.DBUS, "/org/freedesktop/DBus", mpris.DBUS, "RequestName",
                                   GLib.Variant("(su)", (self.name, 7 if replace else 5)),
                                   None, 0, 1000, None)
        assert reply.unpack() == (1,)

    def register(self):
        spec = Gio.DBusNodeInfo.new_for_xml(f"""
            <node><interface name="{mpris.PROPERTIES}">
              <method name="Get"><arg type="s"/><arg type="s"/><arg direction="out" type="v"/></method>
              <method name="GetAll"><arg type="s"/><arg direction="out" type="a{{sv}}"/></method>
            </interface></node>""")

        def called(bus, sender, path, interface, method, args, invocation):
            self.calls[method].append(invocation)

        self.bus.register_object(mpris.PATH, spec.interfaces[0], called, None, None)

    @staticmethod
    def props(title, status="Playing"):
        return {"Metadata": GLib.Variant("a{sv}", {"xesam:title": GLib.Variant("s", title)}),
                "PlaybackStatus": GLib.Variant("s", status)}

    def reply(self, title, status="Playing"):
        until(lambda: self.calls["GetAll"])
        self.calls["GetAll"].pop(0).return_value(GLib.Variant("(a{sv})", (self.props(title, status),)))

    def identity(self, name):
        until(lambda: self.calls["Get"])
        self.calls["Get"].pop(0).return_value(GLib.Variant("(v)", (GLib.Variant("s", name),)))

    def signal(self, props, invalid=(), interface=mpris.PLAYER):
        self.bus.emit_signal(None, mpris.PATH, mpris.PROPERTIES, "PropertiesChanged",
                             GLib.Variant("(sa{sv}as)", (interface, props, invalid)))


class TestLifecycle(unittest.TestCase):
    def setUp(self):
        self.c = native_controller()
        self.addCleanup(self.c.shutdown)

    def test_existing_slow_owner_signals_before_reply_and_retry_start(self):
        first = Endpoint(self, "slow")
        first.register()
        first.acquire()
        c = self.c
        with patch.object(mpris.Playerctl, "PlayerManager", side_effect=RuntimeError), self.assertLogs(
                mpris.logger, "WARNING"):
            c.start()
        self.assertIsNone(c.mpris._manager)
        c.start()
        c.start()
        until(lambda: first.calls["GetAll"])
        with player("fast") as send:
            send("Fast")
            until(lambda: c.card.track.title == "Fast")
            self.assertEqual(len(first.calls["GetAll"]), 1)
            first.signal(first.props("Fresh"))
            until(lambda: c.card.track.title == "Fresh")
            first.reply("Obsolete", "Paused")
            first.identity("Player")
            until(lambda: c.card.track.source_name == "Player")
            self.assertEqual((c.card.track.title, c.card.status), ("Fresh", PlaybackState.PLAYING))
            first.signal({}, ["Metadata", "PlaybackStatus"])
            first.reply("Updated", "Paused")
            until(lambda: any(p.snapshot.title == "Updated" for p in c.state.sources))
            until(lambda: c.card.track.title == "Fast")
            c.select("slow")
            self.assertEqual((c.card.track.title, c.card.status), ("Updated", PlaybackState.PAUSED))

    def test_invalidation_during_read_and_retry_is_independent(self):
        source = Endpoint(self, "invalid")
        source.register()
        source.acquire()
        c = self.c
        c.start()
        source.reply("Original")
        until(lambda: c.live.track.title == "Original")
        oversized = {str(i): GLib.Variant("s", "v") for i in range(257)}
        source.signal(oversized, ["Metadata"])
        until(lambda: source.calls["GetAll"])
        self.assertFalse(c.live.usable)
        source.signal({}, ["PlaybackStatus"])
        source.reply("Stale", "Paused")
        until(lambda: source.calls["GetAll"])
        self.assertFalse(c.live.usable)
        self.assertEqual(c.live.status, PlaybackState.PLAYING)

        def fail():
            source.calls["GetAll"].pop(0).return_dbus_error("org.freedesktop.DBus.Error.Failed", "missing")

        fail()
        until(lambda: c.mpris._players["invalid"].retry)
        source.signal({}, ["Metadata"])
        until(lambda: source.calls["GetAll"])
        fail()
        source.reply("Recovered", "Paused")
        until(lambda: c.live.track.title == "Recovered")
        self.assertEqual(c.live.status, PlaybackState.PAUSED)
        settle(220)
        self.assertFalse(source.calls["GetAll"])

    def test_identity_signal_supersedes_get_and_invalidation_recovers(self):
        source = Endpoint(self, "chromium.instance1")
        source.register()
        source.acquire()
        c = self.c
        c.start()
        source.reply("Track")
        until(lambda: c.live.track.source_name == "Chromium")
        source.signal({"Identity": GLib.Variant("s", "Chrome")}, interface=mpris.ROOT)
        until(lambda: c.live.track.source_name == "Chrome")
        source.identity("Stale")
        settle(60)
        self.assertEqual(c.live.track.source_name, "Chrome")
        source.signal({}, ["Identity"], mpris.ROOT)
        source.identity("я" * 512)
        source.identity("Recovered")
        until(lambda: c.live.track.source_name == "Recovered")
        self.assertEqual(c.live.track.title, "Track")
        source.signal({}, ["Identity"], mpris.ROOT)
        source.identity("")
        source.identity("")
        settle(260)
        self.assertFalse(source.calls["Get"])
        self.assertEqual(c.live.track.source_name, "Recovered")

    def test_transfer_pending_reads_and_late_old_owner(self):
        c = self.c
        c.start()
        old, new = (Endpoint(self, "reused") for _ in range(2))
        old.register()
        new.register()
        old.acquire()
        until(lambda: old.calls["Get"] and old.calls["GetAll"])
        old.signal(old.props("Old"))
        until(lambda: c.live.track.title == "Old")
        c.select("reused")
        token = c.state.selected.incarnation
        new.acquire(replace=True)
        new.reply("New")
        new.identity("New owner")
        until(lambda: c.live.track.source_name == "New owner")
        self.assertIsNone(c.state.manual_source_id)
        self.assertNotEqual(token, c.state.selected.incarnation)
        old.identity("Old owner")
        old.reply("Stale")
        old.signal(old.props("Late"))
        settle(70)
        self.assertEqual((c.live.track.title, c.live.track.source_name), ("New", "New owner"))
        self.assertEqual(len(c.state.sources), 1)
        new.signal({}, ["Metadata"])
        until(lambda: new.calls["GetAll"])
        c.shutdown()
        frozen = c.live
        new.reply("After shutdown")
        new.signal(new.props("Late"))
        settle(60)
        self.assertIs(c.live, frozen)
        self.assertFalse(c.mpris._players or c.mpris._pending or c.mpris._owners)

    def test_registration_lags_name_and_disappearance_during_attach(self):
        c = self.c
        c.start()
        late = Endpoint(self, "register")
        late.acquire()
        until(lambda: any(p.retry for p in c.mpris._players.values()))
        late.register()
        late.reply("Registered")
        late.identity("Late player")
        until(lambda: c.live.track.source_name == "Late player")
        until(lambda: c.live.track.title == "Registered")
        with player("brief"):
            until(lambda: len(c.state.sources) == 2)
        until(lambda: len(c.state.sources) == 1)
        other = Endpoint(self, "brief")
        other.register()
        other.acquire()
        until(lambda: other.calls["GetAll"])
        other.bus.call_sync(mpris.DBUS, "/org/freedesktop/DBus", mpris.DBUS, "ReleaseName",
                            GLib.Variant("(s)", (other.name,)), None, 0, 1000, None)
        until(lambda: "brief" not in c.mpris._players)
        other.reply("Gone")
        settle(50)
        self.assertEqual(c.live.track.title, "Registered")


class TestMpris(unittest.TestCase):
    def test_untrusted_fields_are_individually_bounded(self):
        v = GLib.Variant
        title = "Е́ж 🪕 風 مرحبا"
        fields = {"xesam:title": v("s", title), "xesam:artist": v("as", ["A"] * 50000),
                  "xesam:album": v("s", "я" * 1000000), "mpris:length": v("x", 64000000),
                  "mpris:artUrl": v("s", "https://example.org/" + "x" * 8192),
                  "mpris:trackid": v("o", "/song"), "xesam:url": v("ay", b"wrong")}

        def read():
            return mpris._snapshot(v("a{sv}", fields), "id", "Плеер")

        track = read()
        self.assertEqual((track.combined_display, track.duration_display, track.track_id),
                         (title, "1:04", "/song"))
        self.assertEqual((track.artists, track.album, track.source_uri, track.artwork_uri),
                         ((), None, None, None))
        fields["xesam:artist"] = v("as", ["a" * 2048, "b" * 2048])
        self.assertFalse(read().artists)
        fields["xesam:artist"] = v("s", "Иван")
        fields["xesam:title"] = v("s", "ю" * 4096)
        self.assertEqual(read().combined_display, "Иван — " + "ю" * 4096)

    def test_sources_status_and_superseded_art(self):
        c = native_controller()
        self.addCleanup(c.shutdown)
        c.start()
        with player("trackone") as first:
            until(lambda: c.card.track.source_name == "Плеер")
            self.assertFalse(c.card.usable)
            first("Один")
            until(lambda: c.card.track.title == "Один")
            with player("tracktwo") as second:
                until(lambda: len(c.state.sources) == 2)
                self.assertEqual(c.card.track.title, "Один")
                second("Два")
                until(lambda: c.card.track.title == "Два")
                second("Paused")
                until(lambda: c.card.track.title == "Один")
                c.select("tracktwo")
                self.assertEqual(c.card.status, PlaybackState.PAUSED)
            until(lambda: c.card.track.title == "Один")
            self.assertIsNone(c.state.manual_source_id)
            self.check_art(c, first)
        until(lambda: c.card.status == PlaybackState.DISCONNECTED)
        self.assertEqual(c.card.track.title, "B")
        with player("trackone"):
            until(lambda: c.card.status == PlaybackState.PLAYING)
            self.assertFalse(c.card.usable)

    def test_internal_document_music_and_return(self):
        c = native_controller()
        self.addCleanup(c.shutdown)
        c.start()
        uri = "chrome-extension://example/offscreen/offscreen.html"
        with player("chrometest") as send, patch.object(c.art, "_start") as start:
            until(lambda: c.card.track.source_name == "Плеер")
            send(uri + " file:///unused.png")
            until(lambda: c.card.track.artwork_uri == "file:///unused.png")
            self.assertFalse(c.card.usable or c.card.artwork_pending)
            start.assert_not_called()
            send(uri + "|Élan")
            until(lambda: c.card.usable)
            self.assertEqual(c.card.track.combined_display, "Élan")
            self.assertEqual(build_search_query(c.card.track), "Élan")
            self.assertEqual(copy_formats(c.card.track), {})
            send("Песня|Élan file:///cover.png")
            until(lambda: c.card.artwork_pending)
            gen, _, complete = start.call_args.args
            c.toggle_hold(c.card)
            send(uri + " file:///unused.png")
            until(lambda: not c.live.usable)
            start.assert_called_once()
            complete(gen, "late")
            self.assertEqual(c.card.track.combined_display, "Élan — Песня")
            self.assertIsNone(c.card.artwork)
            c.toggle_hold(c.card)
            self.assertFalse(c.card.artwork_pending or c.card.artwork or c.card.usable)
            self.assertEqual(c.card.status, PlaybackState.PLAYING)
            self.assertEqual(build_search_query(c.card.track), "")
        until(lambda: c.card.status == PlaybackState.NO_SOURCE)

    def check_art(self, c, send):
        started, resume = Event(), Event()
        fetch = artwork.fetch_artwork_sync

        def delayed(uri, cancel):
            result = fetch(uri, cancel)
            if uri == a.as_uri():
                started.set()
                resume.wait(5)
            return result

        with tempfile.TemporaryDirectory() as tmp, patch.object(artwork, "fetch_artwork_sync", delayed):
            a, b = Path(tmp)/"a.png", Path(tmp)/"b.png"
            pixels(8, 8, 0xFF0000FF).savev(str(a), "png", [], [])
            pixels(8, 8, 0x00FF00FF).savev(str(b), "png", [], [])
            try:
                send(f"A {a.as_uri()}")
                until(started.is_set)
                self.assertTrue(c.card.artwork_pending)
                send(f"B {b.as_uri()}")
                until(lambda: c.card.track.title == "B" and c.card.artwork)
            finally:
                resume.set()
            until(lambda: not c.art._active)
            self.assertEqual(c.card.artwork.uri, b.as_uri())
            self.assertAlmostEqual(c.card.tone[0], 1/3)


if __name__ == "__main__":
    serve(sys.argv[1])
