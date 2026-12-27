"""Playerctl discovery and asynchronous, owner-pinned MPRIS reads."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import gi

gi.require_version("Playerctl", "2.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib, Playerctl

from propan_track.localization import _
from propan_track.core.models import PlaybackState, TrackSnapshot, media_field

logger = logging.getLogger(__name__)


ROOT = "org.mpris.MediaPlayer2"
PLAYER = ROOT + ".Player"
PATH = "/org/mpris/MediaPlayer2"
PROPERTIES = "org.freedesktop.DBus.Properties"
DBUS = "org.freedesktop.DBus"
FIELDS = {"Metadata", "PlaybackStatus"}


# Bound native work before unboxing arrays, normalizing Unicode or measuring
# labels. Ignore a malformed field as a whole, never fetch a shortened URI.
MAX_TEXT = 4096
MAX_URI = 8192
MAX_ARTISTS = 128


def _field(metadata, key, kinds="s", limit=MAX_TEXT):
    if (not isinstance(metadata, GLib.Variant) or metadata.get_type_string() != "a{sv}"
            or metadata.n_children() > 256):
        return None
    value = metadata.lookup_value(key, None)
    if value is None or value.get_type_string() not in kinds.split():
        return None
    if value.get_size() > 4 * limit + 1:
        return None
    if value.get_type_string() == "as":
        if value.n_children() > MAX_ARTISTS:
            return None
        names = value.unpack()
        return names if len(", ".join(names)) <= limit else None
    result = value.unpack()
    return None if isinstance(result, str) and len(result) > limit else result


def _snapshot(meta, source_id, display_name):
    return TrackSnapshot.from_raw(
        title=_field(meta, "xesam:title"),
        artists=_field(meta, "xesam:artist", "as s"),
        album=_field(meta, "xesam:album"),
        artwork_uri=_field(meta, "mpris:artUrl", limit=MAX_URI),
        source_uri=_field(meta, "xesam:url", limit=MAX_URI),
        duration_us=_field(meta, "mpris:length", "x t i u d"),
        source_id=source_id,
        source_name=display_name,
        track_id=_field(meta, "mpris:trackid", "o s"),
    )


@dataclass
class _Player:
    source_id: str
    owner: str
    name: str
    cancel: Gio.Cancellable = field(default_factory=Gio.Cancellable)
    subscription: int = 0
    retry: int = 0
    identity_retry: int = 0
    identity_read: Gio.Cancellable | None = None
    reading: bool = False
    published: bool = False
    missing: set = field(default_factory=lambda: FIELDS.copy())
    track: TrackSnapshot = TrackSnapshot()
    status: PlaybackState = PlaybackState.STOPPED


class MprisService:
    """PlayerManager supplies names. Never synchronously ask a player for data."""

    def __init__(self, *, on_source_updated, on_source_removed):
        self._on_source_updated = on_source_updated
        self._on_source_removed = on_source_removed
        self._manager = None
        self._bus = None
        self._appeared = self._owners = 0
        self._pending = {}
        self._players = {}

    def start(self):
        if self._manager is not None:
            return False
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            # Subscribe before enumerating. A single NameOwnerChanged may
            # transfer the name directly, without a gap in the inventory.
            self._owners = self._bus.signal_subscribe(
                DBUS, DBUS, "NameOwnerChanged", "/org/freedesktop/DBus", ROOT,
                Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE, self._owner_changed)
            self._manager = Playerctl.PlayerManager()
            self._appeared = self._manager.connect("name-appeared", self._discover)
            names = self._manager.props.player_names or ()
            for name in names:
                self._discover(self._manager, name)
            return bool(names)
        except Exception:
            self.shutdown()
            logger.warning(_("Could not start looking for sources"))
            return False

    def shutdown(self):
        if self._owners:
            self._bus.signal_unsubscribe(self._owners)
            self._owners = 0
        if self._manager is not None:
            if self._appeared:
                self._manager.disconnect(self._appeared)
                self._appeared = 0
            self._manager = None
        for cancel in self._pending.values():
            cancel.cancel()
        self._pending.clear()
        for player in list(self._players.values()):
            self._detach(player)
        self._bus = None

    def _discover(self, manager, name):
        sid = name.instance or name.name
        if not sid or manager is not self._manager or sid in self._players or sid in self._pending:
            return
        cancel = self._pending[sid] = Gio.Cancellable()

        def resolved(bus, result):
            if self._pending.get(sid) is not cancel:
                return
            del self._pending[sid]
            try:
                owner, = bus.call_finish(result).unpack()
            except GLib.Error:  # Gone during enumeration.
                return
            self._attach(sid, owner)

        self._bus.call(DBUS, "/org/freedesktop/DBus", DBUS, "GetNameOwner",
                       GLib.Variant("(s)", (ROOT + "." + sid,)), GLib.VariantType("(s)"),
                       Gio.DBusCallFlags.NO_AUTO_START, 1000, cancel, resolved)

    def _owner_changed(self, bus, sender, path, interface, signal, args):
        name, old, new = args.unpack()
        if bus is not self._bus or not name.startswith(ROOT + "."):
            return
        sid = name[len(ROOT)+1:]
        if pending := self._pending.pop(sid, None):
            pending.cancel()
        current = self._players.get(sid)
        if current:
            if current.owner != old:
                return
            self._detach(current)
            self._on_source_removed(sid)
        if new and self._manager is not None:
            self._attach(sid, new)

    def _detach(self, player):
        del self._players[player.source_id]
        player.cancel.cancel()
        self._cancel_identity(player)
        self._bus.signal_unsubscribe(player.subscription)
        if player.retry:
            GLib.source_remove(player.retry)

    def _attach(self, sid, owner):
        name = sid.split(".")[0]
        player = _Player(sid, owner, name.capitalize() if name.islower() else name)
        self._players[sid] = player
        player.subscription = self._bus.signal_subscribe(
            owner, PROPERTIES, "PropertiesChanged", PATH, ROOT,
            Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE, self._changed, player)
        self._read_identity(player)
        self._read(player)

    @staticmethod
    def _cancel_identity(player):
        if player.identity_read:
            player.identity_read.cancel()
            player.identity_read = None
        if player.identity_retry:
            GLib.source_remove(player.identity_retry)
            player.identity_retry = 0

    def _set_identity(self, player, value):
        if value is None or value.get_type_string() != "s" or value.get_size() > 1024:
            return False
        identity = media_field(value.get_string())
        if not identity:
            return False
        if player.name != identity:
            player.name = identity
            self._emit(player)
        return True

    def _read_identity(self, player, retry=True):
        player.identity_retry = 0
        cancel = player.identity_read = Gio.Cancellable()

        def ready(bus, result):
            if cancel.is_cancelled():
                return
            player.identity_read = None
            try:
                value = bus.call_finish(result).get_child_value(0).get_variant()
            except GLib.Error:
                value = None
            if not self._set_identity(player, value) and retry:
                player.identity_retry = GLib.timeout_add(200, self._read_identity, player, False)

        self._bus.call(player.owner, PATH, PROPERTIES, "Get", GLib.Variant("(ss)", (ROOT, "Identity")),
                       GLib.VariantType("(v)"), Gio.DBusCallFlags.NO_AUTO_START, 1000, cancel, ready)

    def _read(self, player, retry=True):
        if player.reading or player.retry or not player.missing:
            return
        player.reading = True
        # A signal during GetAll wins per field. Replacing the set on
        # invalidation also invalidates the outstanding reply.
        wanted = player.missing

        def ready(bus, result):
            if player.cancel.is_cancelled():
                return
            player.reading = False
            if wanted is not player.missing:
                self._read(player)
                return
            try:
                self._apply(player, bus.call_finish(result).get_child_value(0), wanted.copy())
            except GLib.Error:
                pass
            if player.cancel.is_cancelled():
                return
            if wanted and retry:
                player.retry = GLib.timeout_add(200, again)
            elif "PlaybackStatus" in wanted and player.published:
                player.status = PlaybackState.STOPPED
                self._emit(player)

        def again():
            player.retry = 0
            self._read(player, retry=False)

        self._bus.call(player.owner, PATH, PROPERTIES, "GetAll", GLib.Variant("(s)", (PLAYER,)),
                       GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NO_AUTO_START,
                       1000, player.cancel, ready)

    def _changed(self, bus, sender, path, interface, signal, args, player):
        if (player.cancel.is_cancelled() or sender != player.owner
                or args.get_type_string() != "(sa{sv}as)"):
            return
        invalid = args.get_child_value(2)
        if invalid.get_size() > 16384 or invalid.n_children() > 256:
            return
        iface = args.get_child_value(0)
        if iface.get_size() > len(PLAYER) + 1:
            return
        props = args.get_child_value(1)
        if iface.get_string() == ROOT:
            value = props.lookup_value("Identity", None) if props.n_children() <= 256 else None
            if value is not None or "Identity" in invalid.unpack():
                self._cancel_identity(player)
                if not self._set_identity(player, value):
                    self._read_identity(player)
            return
        if iface.get_string() != PLAYER:
            return
        refresh = FIELDS.intersection(invalid.unpack())
        if refresh:
            # An older retry must not consume the new read's only retry.
            if player.retry:
                GLib.source_remove(player.retry)
                player.retry = 0
            player.missing = player.missing | refresh
            if "Metadata" in refresh:
                player.track = TrackSnapshot()
            # Retain the last status during the read. A synthetic stop
            # followed by the same Playing would steal automatic selection.
        self._apply(player, props, FIELDS)
        if refresh and not player.cancel.is_cancelled():
            self._read(player)

    def _apply(self, player, props, fields):
        if props.n_children() > 256:
            # Still publish a separately validated metadata invalidation.
            self._emit(player)
            return
        if "Metadata" in fields and (meta := props.lookup_value("Metadata", None)) is not None:
            player.track = _snapshot(meta, player.source_id, player.name)
            player.missing.discard("Metadata")
        if "PlaybackStatus" in fields:
            status = _field(props, "PlaybackStatus", limit=16)
            if status:
                player.status = {"Playing": PlaybackState.PLAYING, "Paused": PlaybackState.PAUSED}.get(
                    status, PlaybackState.STOPPED)
                player.missing.discard("PlaybackStatus")
        self._emit(player)

    def _emit(self, player):
        if player.published or player.missing != FIELDS:
            player.published = True
            self._on_source_updated(player.source_id, player.name, player.status, player.track)
