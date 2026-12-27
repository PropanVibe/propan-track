"""Safe, bounded, asynchronous artwork retrieval and validation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from colorsys import rgb_to_hls
from time import monotonic
from dataclasses import dataclass
from enum import Enum, auto
from hashlib import sha256
from ipaddress import ip_address
import logging
import os
from pathlib import Path
import stat
from typing import Callable, Optional
from urllib.parse import unquote, urljoin, urlparse

import gi

gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Soup", "3.0")
from gi.repository import GdkPixbuf, Gio, GLib, Soup

from propan_track import __version__
from propan_track.core.cards import NEUTRAL
from propan_track.core.models import is_http_uri

logger = logging.getLogger(__name__)

MAX_ARTWORK_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_ARTWORK_DIMENSION = 8192
REQUEST_TIMEOUT_SECONDS = 6.0
DECODE_EDGE = 960
WIDE_EDGE = 1280  # 1280 × 720 has the same pixel count as 960 × 960.
MAX_URI = 8192


@dataclass(frozen=True)
class ArtworkResult:
    """Decoded once per track. Treat pixels as read-only."""

    uri: str
    pixbuf: GdkPixbuf.Pixbuf
    preview: GdkPixbuf.Pixbuf
    tone: tuple[float, float]
    backdrop: Optional[GdkPixbuf.Pixbuf] = None
    file_digest: bytes | None = None


def _unpad_preview(image):
    """Recognize only a centered square or 4:3 picture in a 16:9 thumbnail."""
    w, h = image.get_width(), image.get_height()
    if h < 90 or w*9 != h*16:
        return image
    data = image.get_pixels()
    stride, channels = image.get_rowstride(), image.get_n_channels()

    def distinct(x, y):
        i = y*stride + x*channels
        return any(abs(data[i+c] - data[c]) > 32 for c in range(channels))

    for width in (h, round(h*4/3)):
        pad = (w-width)//2
        # Require a distinct edge on both sides for most of the height.
        if 2*pad + width != w or any(sum(distinct(x, y) for y in range(h)) < .85*h
                                     for x in (pad+1, w-pad-2)):
            continue
        # Check every margin pixel, allowing a little more compression
        # noise in the two columns immediately next to the picture.
        if any(distinct(x, y) for y in range(h) for x in (pad-2, pad-1, w-pad, w-pad+1)):
            continue
        size = (pad-2)*channels
        margins = b"".join(data[i:i+size] for y in range(h)
                           for i in (y*stride, y*stride+w*channels-size))
        for c in range(channels):
            values = margins[c::channels]
            if max(values) - min(values) > 12:
                break
        else:
            return image.new_subpixbuf(pad, 0, width, h)
    return image


def _app_icon(uri, data, width, height):
    parsed = urlparse(uri)
    if parsed.scheme != "file" or parsed.netloc:
        return False
    path = Path(unquote(parsed.path))
    if ".." not in path.parts and (path.match("/usr/share/icons/*/*/apps/*") or
                                   path.match("/opt/google/chrome/product_logo_*.png")):
        return True
    # Chromium can publish a temporary copy. Require an exact match with
    # the installed icon, never just a familiar filename, palette or size.
    if width == height and width in (16, 24, 32, 48, 64, 128, 256):
        icon = Path(f"/usr/share/icons/hicolor/{width}x{width}/apps/google-chrome.png")
        try:
            with icon.open("rb") as source:
                return source.read(len(data)+1) == data
        except OSError:
            pass
    return False


def validate_image_bytes(data: bytes, uri: str) -> Optional[ArtworkResult]:
    """Validate image bytes using GdkPixbufLoader without writing to disk."""
    if not data or len(data) > MAX_ARTWORK_BYTES:
        return None
    # Some incremental loaders return a partial picture even on early EOF.
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"\0\0\0\0IEND\xaeB`\x82"):
        kind = "png"
    elif data.startswith(b"\xff\xd8") and data.rstrip(b"\x00 \r\n\t").endswith(b"\xff\xd9"):
        # Avoid multipart ICC profiles on Debian's legacy loader (CVE-2026-81893).
        if data.count(b"ICC_PROFILE") > 1:
            return None
        kind = "jpeg"
    elif (data.startswith(b"RIFF") and data[8:12] == b"WEBP"
          and int.from_bytes(data[4:8], "little") == len(data) - 8):
        kind = "webp"
    else:
        return None
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type(kind)
    except GLib.Error:  # Optional format loader absent.
        return None
    dimensions: list[tuple[int, int]] = []

    def _on_size_prepared(_loader, width: int, height: int) -> None:
        dimensions.append((width, height))
        edge = max(width, height)
        limit = WIDE_EDGE if width*9 == height*16 else DECODE_EDGE
        if edge > MAX_ARTWORK_DIMENSION:
            _loader.set_size(1, 1)
        elif edge > limit:
            scale = limit / edge
            _loader.set_size(max(1, round(width * scale)), max(1, round(height * scale)))

    loader.connect("size-prepared", _on_size_prepared)
    try:
        loader.write(data)
        loader.close()
    except GLib.Error:
        logger.debug("Invalid %s image", kind)
        try:
            loader.close()
        except GLib.Error:
            pass
        return None

    pixbuf = loader.get_pixbuf()
    if pixbuf is None or pixbuf.get_width() * pixbuf.get_height() > DECODE_EDGE**2:
        return None
    width, height = dimensions[0] if dimensions else (pixbuf.get_width(), pixbuf.get_height())
    if not (0 < width <= MAX_ARTWORK_DIMENSION and 0 < height <= MAX_ARTWORK_DIMENSION):
        logger.debug("Image dimensions out of bounds (%dx%d)", width, height)
        return None

    if _app_icon(uri, data, width, height):
        return None
    pixbuf = pixbuf.apply_embedded_orientation()
    # Average into a tiny colour field once. Linear enlargement softens it
    # without a full-size blur. A subpixbuf shares the intact source pixels.
    sample = _unpad_preview(pixbuf)
    backdrop = None
    if sample.get_width() != sample.get_height():
        backdrop = sample.scale_simple(8, 8, GdkPixbuf.InterpType.BILINEAR)
    digest = sha256(data).digest() if urlparse(uri).scheme == "file" else None
    return ArtworkResult(uri, pixbuf, sample, dominant_tone(sample), backdrop, digest)


class ReadFailure(Enum):
    TEMPORARY = auto()


def fetch_artwork_sync(uri: str, cancel=None) -> ArtworkResult | ReadFailure | None:
    """One attempt. Only explicitly temporary failures qualify for another."""
    cancel = cancel or Gio.Cancellable()
    if (not isinstance(uri, str) or not uri or len(uri) > MAX_URI or cancel.is_cancelled()
            or any(ord(c) < 32 or ord(c) == 127 for c in uri)):
        return None
    try:
        parsed = urlparse(uri)
        if parsed.scheme == "file":
            data = _local_bytes(parsed, cancel)
        elif is_http_uri(uri):
            data = _remote_bytes(uri, cancel)
        else:
            return None
        if data and not cancel.is_cancelled():
            if data is ReadFailure.TEMPORARY:
                return data
            return validate_image_bytes(data, uri)
    except FileNotFoundError:
        return ReadFailure.TEMPORARY
    except GLib.Error as error:
        if not cancel.is_cancelled() and (
                error.matches(Gio.resolver_error_quark(), Gio.ResolverError.TEMPORARY_FAILURE)
                or any(error.matches(Gio.io_error_quark(), code) for code in (
                    Gio.IOErrorEnum.CONNECTION_CLOSED, Gio.IOErrorEnum.CONNECTION_REFUSED,
                    Gio.IOErrorEnum.TIMED_OUT, Gio.IOErrorEnum.NETWORK_UNREACHABLE))):
            return ReadFailure.TEMPORARY
    except (OSError, ValueError, TypeError):
        logger.debug("Artwork unavailable")
    return None


def _local_bytes(parsed, cancel):
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        return None
    path = Path(unquote(parsed.path, errors="strict"))
    if not path.is_absolute() or parsed.query or parsed.fragment or parsed.params:
        return None
    # Pin the inode on Linux without opening a device or waiting on a FIFO.
    # Reopen that reference only, even if the player replaces the pathname.
    fd = os.open(path, os.O_PATH)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_ARTWORK_BYTES or cancel.is_cancelled():
            return None
        if not st.st_size:
            return ReadFailure.TEMPORARY
        with open(f"/proc/self/fd/{fd}", "rb", buffering=0) as source:
            stream = Gio.UnixInputStream.new(source.fileno(), False)
            return _read_bytes(stream, cancel, monotonic() + REQUEST_TIMEOUT_SECONDS)
    finally:
        os.close(fd)


def _read_bytes(stream, cancel, deadline):
    data = bytearray()
    try:
        while len(data) <= MAX_ARTWORK_BYTES and monotonic() < deadline:
            chunk = stream.read_bytes(min(65536, MAX_ARTWORK_BYTES+1-len(data)), cancel)
            if cancel.is_cancelled() or monotonic() >= deadline:
                return None
            if not chunk.get_size():
                return bytes(data)
            data.extend(chunk.get_data())
    finally:
        stream.close(cancel)
    return None


def _public_destination(address):
    if not isinstance(address, Gio.InetSocketAddress) or isinstance(address, Gio.ProxyAddress):
        return False
    ip = ip_address(address.get_address().to_string())
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _guard_connection(message, event, connection, cancel):
    # Inspect each resolved endpoint used by GIO, including fallback addresses.
    # A separate DNS check could disagree with the address actually connected.
    if event == Gio.SocketClientEvent.CONNECTING:
        try:
            if _public_destination(connection.get_remote_address()):
                return
        except (GLib.Error, ValueError, TypeError):
            pass
        cancel.cancel()
        try:
            connection.get_socket().close()
        except GLib.Error:
            pass


def _remote_bytes(uri, cancel):
    deadline = monotonic() + REQUEST_TIMEOUT_SECONDS
    session = Soup.Session(timeout=int(REQUEST_TIMEOUT_SECONDS), user_agent=f"PropanTrack/{__version__}")
    try:
        for _ in range(6):
            if cancel.is_cancelled() or monotonic() >= deadline:
                return None
            message = Soup.Message.new("GET", uri)
            message.add_flags(Soup.MessageFlags.NO_REDIRECT)
            message.connect("network-event", _guard_connection, cancel)
            stream = session.send(message, cancel)
            headers = message.get_response_headers()
            status = message.get_status()
            if status == 200 and headers.get_content_length() <= MAX_ARTWORK_BYTES:
                return _read_bytes(stream, cancel, deadline)
            stream.close(cancel)
            if status in (408, 502, 503, 504) and headers.get_one("Retry-After") is None:
                return ReadFailure.TEMPORARY
            location = headers.get_one("Location")
            if (status not in (301, 302, 303, 307, 308) or not location
                    or len(location) > MAX_URI or any(c.isspace() or ord(c) < 32 for c in location)):
                return None
            target = urljoin(uri, location)
            if (len(target) > MAX_URI or not is_http_uri(target)
                    or (urlparse(uri).scheme == "https" and urlparse(target).scheme != "https")):
                return None
            uri = target
    finally:
        session.abort()
    return None


def dominant_tone(pixbuf):
    """Count coherent hue patches, independent of the surrounding black."""
    side, bins = 40, 24
    sample = pixbuf.scale_simple(side, side, GdkPixbuf.InterpType.BILINEAR)
    data = sample.get_pixels()
    channels, stride = sample.get_n_channels(), sample.get_rowstride()
    patches = {}
    for y in range(side):
        for x in range(side):
            i = y*stride + x*channels
            if channels == 4 and data[i+3] < 128:
                continue
            rgb = data[i:i+3]
            chroma = max(rgb) - min(rgb)
            if chroma < 18:
                continue
            hue, _, sat = rgb_to_hls(*(v/255 for v in rgb))
            if sat >= .22:
                patches[x, y] = round(hue*bins) % bins, chroma

    votes = [0.] * bins
    for (x, y), (hue, chroma) in patches.items():
        # Require adjacent evidence even for individually vivid samples.
        neighbours = 0
        for point in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
            if point in patches and (patches[point][0]-hue) % bins in (0, 1, bins-1):
                neighbours += 1
        if neighbours >= 2:
            votes[hue] += .65 + .35*min(1, chroma/100)
    scores = [vote + .55*(votes[i-1] + votes[(i+1) % bins]) for i, vote in enumerate(votes)]
    best = max(range(bins), key=scores.__getitem__)
    support = scores[best] / (side*side)
    if support < .023:
        return NEUTRAL
    return best/bins, min(.54, .32 + .55*support)


class ArtworkService:
    """Two workers including cancellation cleanup, and one replaceable waiting job."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="artwork")
        self._generation = 0
        self._active = {}
        self._waiting = None
        self._closed = False
        self._timer = self._timeout = None
        self._deadline = None

    def _cancel(self):
        for source in (self._timer, self._timeout):
            if source:
                GLib.source_remove(source)
        self._timer = self._timeout = self._deadline = self._waiting = None
        for cancel in self._active.values():
            cancel.cancel()

    def request(self, uri, on_complete: Callable[[int, Optional[ArtworkResult]], None], *,
                reject_digest=None):
        self._generation += 1
        gen = self._generation
        self._cancel()
        if self._closed:
            return gen

        def expire():
            self._timeout = None
            self._cancel()
            self._deliver(gen, None, on_complete)

        if not uri:
            self._timer = GLib.idle_add(self._empty, gen, on_complete)
        else:
            # One budget from enqueue, including both waits and redirects.
            self._deadline = monotonic() + REQUEST_TIMEOUT_SECONDS
            self._timeout = GLib.timeout_add(int(REQUEST_TIMEOUT_SECONDS*1000), expire)
            self._reject_digest = reject_digest
            self._delays = iter((160, 440))
            if len(self._active) < 2:
                self._start(gen, uri, on_complete)
            else:
                self._waiting = (gen, uri, on_complete)
        return gen

    def _empty(self, gen, callback):
        self._timer = None
        self._deliver(gen, None, callback)

    def _start(self, gen, uri, callback):
        self._timer = None
        if monotonic() >= self._deadline:
            return  # The request timeout will settle the card.
        cancel = self._active[gen] = Gio.Cancellable()

        def work():
            try:
                result = fetch_artwork_sync(uri, cancel)
            except Exception:
                logger.debug("Artwork unavailable", exc_info=True)
                result = None
            if not self._closed:
                GLib.idle_add(self._finished, gen, uri, result, callback)

        try:
            self._pool.submit(work)
        except (RuntimeError, OSError):
            cancel.cancel()
            GLib.idle_add(self._finished, gen, uri, None, callback)

    def _finished(self, gen, uri, result, callback):
        cancel = self._active.pop(gen, None)
        if cancel is None:
            return
        if self._waiting:
            job, self._waiting = self._waiting, None
            self._start(*job)
        if gen != self._generation or self._deadline is None:
            return
        if cancel.is_cancelled() or monotonic() >= self._deadline:
            result = None
        # A readable Chromium file can still contain the preceding track.
        # Spend the existing retry budget before settling the generation.
        if (self._reject_digest and isinstance(result, ArtworkResult)
                and result.file_digest == self._reject_digest):
            result = ReadFailure.TEMPORARY
        if result is ReadFailure.TEMPORARY:
            delay = next(self._delays, None)
            if delay and monotonic() + delay/1000 < self._deadline:
                self._timer = GLib.timeout_add(delay, self._start, gen, uri, callback)
                return
            result = None
        GLib.source_remove(self._timeout)
        self._timeout = self._deadline = None
        self._deliver(gen, result, callback)

    def _deliver(self, gen, result, callback):
        if not self._closed and gen == self._generation:
            callback(gen, result)

    def shutdown(self):
        self._closed = True
        self._cancel()
        self._active.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
