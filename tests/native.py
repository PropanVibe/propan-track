"""Small generated artwork and bounded waits for native integration tests."""

import os
from pathlib import Path
import socket
import struct
import subprocess
from time import monotonic

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib


def native_controller():
    from propan_track.ui.app import create_controller
    return create_controller()


def require_test_display():
    if (not os.environ.get("TRACK_TEST_WAYLAND")
            or os.environ.get("WAYLAND_DISPLAY") != os.environ["TRACK_TEST_WAYLAND"]
            or os.environ.get("GDK_BACKEND") != "wayland" or "WAYLAND_SOCKET" in os.environ
            or os.environ.get("GSETTINGS_BACKEND") != "memory"):
        raise SystemExit("HELD use check.sh gui with an isolated test display")


def pixels(width, height, tint=0x025194FF):
    image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
    image.fill(tint)
    return image


def jpeg(orientation):
    # APP1 with a big-endian TIFF header and a single IFD entry (Orientation).
    data = pixels(80, 40, 0x00EE00FF).save_to_bufferv("jpeg", [], [])[1]
    exif = bytes.fromhex("457869660000 4D4D002A 00000008 0001 0112 0003 00000001")
    exif += orientation.to_bytes(2, "big") + bytes(6)
    return data[:2] + b"\xff\xe1" + (len(exif)+2).to_bytes(2, "big") + exif + data[2:]


def settle(ms=160):
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, loop.quit)
    loop.run()


def until(ready, timeout=3):
    deadline = monotonic() + timeout
    while not ready():
        if monotonic() >= deadline:
            raise AssertionError("Timed out waiting for native event")
        settle(10)


class XTest:
    """Real hardware input into the verified nested Shell's Xvfb parent only."""

    def __init__(self):
        import ctypes as C
        require_test_display()
        with socket.socket(socket.AF_UNIX) as peer:
            peer.connect(os.environ['TRACK_TEST_WAYLAND'])
            pid, uid, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        proc = Path('/proc') / str(pid)
        assert uid == os.getuid() and (proc/'exe').resolve() == Path('/usr/bin/gnome-shell')
        assert b'--nested' in (proc/'cmdline').read_bytes().split(b'\0')
        env = dict(item.split(b'=', 1) for item in (proc/'environ').read_bytes().split(b'\0') if b'=' in item)
        display, auth = env[b'DISPLAY'].decode(), env[b'XAUTHORITY'].decode()
        assert display.startswith(':') and display[1:].isdigit()
        parent = int(Path(f'/tmp/.X{display[1:]}-lock').read_text())
        assert (Path('/proc')/str(parent)/'exe').resolve() == Path('/usr/bin/Xvfb')
        self.env = {'PATH': '/usr/bin:/bin', 'DISPLAY': display, 'XAUTHORITY': auth}
        parent_windows = subprocess.check_output(['xdotool', 'search', '--pid', str(pid)],
                                                env=self.env, text=True).split()
        assert len(parent_windows) == 1
        subprocess.run(['xdotool', 'windowfocus', '--sync', parent_windows[0]],
                       env=self.env, check=True, timeout=3)
        self.x11 = C.CDLL('libX11.so.6')
        self.xtst = C.CDLL('libXtst.so.6')
        self.x11.XOpenDisplay.argtypes = [C.c_char_p]
        self.x11.XOpenDisplay.restype = C.c_void_p
        self.x11.XFlush.argtypes = [C.c_void_p]
        self.x11.XCloseDisplay.argtypes = [C.c_void_p]
        self.x11.XDefaultRootWindow.argtypes = [C.c_void_p]
        self.x11.XDefaultRootWindow.restype = C.c_ulong
        self.x11.XGetImage.argtypes = [C.c_void_p, C.c_ulong, C.c_int, C.c_int,
                                      C.c_uint, C.c_uint, C.c_ulong, C.c_int]
        self.x11.XGetImage.restype = C.c_void_p
        self.x11.XDestroyImage.argtypes = [C.c_void_p]
        for name in ('XTestFakeKeyEvent', 'XTestFakeButtonEvent'):
            getattr(self.xtst, name).argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
        self.xtst.XTestFakeMotionEvent.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_int, C.c_ulong]
        original = os.environ.get('XAUTHORITY')
        os.environ['XAUTHORITY'] = auth
        try:
            self.display = self.x11.XOpenDisplay(display.encode())
        finally:
            if original is None:
                os.environ.pop('XAUTHORITY', None)
            else:
                os.environ['XAUTHORITY'] = original
        assert self.display, 'Xvfb connection failed'
        self.size = tuple(map(int, subprocess.check_output(
            ['xdotool', 'getdisplaygeometry'], env=self.env, text=True).split()))
        print(f'Native input: Shell pid={pid}, Xvfb {display} pid={parent}, size={self.size}', flush=True)

    def key(self, code, down=True):
        self.xtst.XTestFakeKeyEvent(self.display, code, down, 0)
        self.x11.XFlush(self.display)

    def tap(self, code):
        self.key(code)
        self.key(code, False)

    def point(self, x, y):
        self.xtst.XTestFakeMotionEvent(self.display, -1, round(x), round(y), 0)
        self.x11.XFlush(self.display)

    def button(self, down=True):
        self.xtst.XTestFakeButtonEvent(self.display, 1, down, 0)
        self.x11.XFlush(self.display)

    def click(self, x, y):
        self.point(x, y)
        self.button()
        self.button(False)

    def screenshot(self, path):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'x11grab', '-video_size',
                        '%dx%d' % self.size, '-i', self.env['DISPLAY'], '-frames:v', '1',
                        '-update', '1', str(path)], env=self.env, check=True, timeout=10)

    def frame(self, region):
        """Read the actual Xvfb pixels at native press dispatch, without GTK
        snapshots or a subprocess delay. Encode after the input has completed."""
        import ctypes as C

        class XImage(C.Structure):
            _fields_ = [(name, C.c_int) for name in ('width', 'height', 'xoffset', 'format')]
            _fields_ += [('data', C.c_void_p)]
            _fields_ += [(name, C.c_int) for name in ('byte_order', 'bitmap_unit', 'bitmap_bit_order',
                                                    'bitmap_pad', 'depth', 'stride', 'bpp')]
            _fields_ += [(name, C.c_ulong) for name in ('red', 'green', 'blue')]

        x, y, width, height = region
        handle = self.x11.XGetImage(self.display, self.x11.XDefaultRootWindow(self.display),
                                    x, y, width, height, C.c_ulong(-1), 2)
        assert handle
        try:
            frame = C.cast(handle, C.POINTER(XImage)).contents
            assert (frame.bpp, frame.byte_order, frame.red, frame.green, frame.blue) == (
                32, 0, 0xff0000, 0x00ff00, 0x0000ff)
            return width, height, frame.stride, C.string_at(frame.data, frame.stride*height)
        finally:
            self.x11.XDestroyImage(handle)

    @staticmethod
    def save_frame(frame, path):
        width, height, stride, raw = frame
        rows = b''.join(raw[y*stride:y*stride+width*4] for y in range(height))
        rgb = bytearray(width*height*3)
        rgb[::3], rgb[1::3], rgb[2::3] = rows[2::4], rows[1::4], rows[::4]
        image = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(rgb)), GdkPixbuf.Colorspace.RGB,
                                               False, 8, width, height, width*3)
        image.savev(str(path), 'png', [], [])

    def close(self):
        self.x11.XCloseDisplay(self.display)
