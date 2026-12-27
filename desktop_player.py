#!/usr/bin/python3
"""Low-cost XWayland desktop surface used until the GNOME extension is loaded."""
import ctypes as C
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading

os.environ.setdefault('GDK_BACKEND', 'x11')
import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GdkX11', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Gtk, Gdk, GdkX11, GdkPixbuf, GLib, Gio
import cairo

CONFIG = Path(GLib.get_user_config_dir()) / 'fundo-tech' / 'config.json'
UUID = 'fundo-tech@fundo-tech.local'


class XActive:
    def __init__(self):
        self.x = C.CDLL('libX11.so.6')
        self.x.XOpenDisplay.argtypes = [C.c_char_p]
        self.x.XOpenDisplay.restype = C.c_void_p
        self.d = self.x.XOpenDisplay(None)
        if not self.d:
            raise RuntimeError('XWayland indisponível')
        self.x.XDefaultRootWindow.argtypes = [C.c_void_p]
        self.x.XDefaultRootWindow.restype = C.c_ulong
        self.root = self.x.XDefaultRootWindow(self.d)
        self.x.XInternAtom.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
        self.x.XInternAtom.restype = C.c_ulong
        self.atom = self.x.XInternAtom(self.d, b'_NET_ACTIVE_WINDOW', 0)
        self.x.XGetWindowProperty.argtypes = [
            C.c_void_p, C.c_ulong, C.c_ulong, C.c_long, C.c_long, C.c_int, C.c_ulong,
            C.POINTER(C.c_ulong), C.POINTER(C.c_int), C.POINTER(C.c_ulong),
            C.POINTER(C.c_ulong), C.POINTER(C.c_void_p)]
        self.x.XFree.argtypes = [C.c_void_p]

    def active(self):
        typ, n, after, fmt, data = C.c_ulong(), C.c_ulong(), C.c_ulong(), C.c_int(), C.c_void_p()
        status = self.x.XGetWindowProperty(self.d, self.root, self.atom, 0, 1, 0, 0,
            C.byref(typ), C.byref(fmt), C.byref(n), C.byref(after), C.byref(data))
        try:
            return C.cast(data, C.POINTER(C.c_ulong))[0] if status == 0 and data and n.value else 0
        finally:
            if data:
                self.x.XFree(data)


def shell_extension_active():
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        result = bus.call_sync('org.gnome.Shell', '/org/gnome/Shell',
            'org.gnome.Shell.Extensions', 'GetExtensionInfo', GLib.Variant('(s)', (UUID,)),
            None, Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
        return result.get('state') == 1
    except GLib.Error:
        return False


class Player:
    def __init__(self, cfg, probe=False):
        self.cfg = cfg
        self.probe = probe
        self.restart = False
        self.x = XActive()
        self.proc = None
        self.paused = True
        self.lid_closed = False
        self.locked = False
        self.power = None
        self.screensaver = None
        self.watch_power()
        self.frame = None
        self.pix = None
        self.poster = None
        if cfg.get('poster'):
            try:
                self.poster = GdkPixbuf.Pixbuf.new_from_file_at_scale(cfg['poster'], 1920, 1080, True)
            except GLib.Error:
                pass
        self.frames = queue.Queue(maxsize=1)
        self.stop = threading.Event()
        self.width = int(cfg.get('quality', {}).get('width', 640))
        self.height = int(cfg.get('quality', {}).get('height', 360))
        self.fps = int(cfg.get('quality', {}).get('fps', 12))
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_title('Fundo Tech — área de trabalho')
        self.win.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
        self.win.set_decorated(False)
        self.win.set_accept_focus(False)
        self.win.set_focus_on_map(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.stick()
        screen = self.win.get_screen()
        self.win.set_default_size(screen.get_width(), screen.get_height())
        self.win.move(0, 0)
        self.win.connect('realize', self.realize)
        self.win.connect('destroy', lambda *_: Gtk.main_quit())
        self.area = Gtk.DrawingArea()
        self.area.connect('draw', self.draw)
        self.win.add(self.area)
        self.win.show_all()
        self.xid = GdkX11.X11Window.get_xid(self.win.get_window())
        self.start_decoder()
        GLib.timeout_add(max(40, 1000 // self.fps), self.tick)
        GLib.timeout_add(1000, self.update_pause)
        GLib.timeout_add_seconds(5, self.check_extension)
        if probe:
            GLib.timeout_add_seconds(15, Gtk.main_quit)

    def watch_power(self):
        try:
            self.power = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SYSTEM, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None,
                'org.freedesktop.UPower', '/org/freedesktop/UPower',
                'org.freedesktop.UPower', None)
            value = self.power.get_cached_property('LidIsClosed')
            self.lid_closed = bool(value.unpack()) if value else False
            self.power.connect('g-properties-changed', self.power_changed)
        except GLib.Error:
            pass
        try:
            self.screensaver = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None,
                'org.gnome.ScreenSaver', '/org/gnome/ScreenSaver',
                'org.gnome.ScreenSaver', None)
            result = self.screensaver.call_sync('GetActive', None, Gio.DBusCallFlags.NONE, 1000, None)
            self.locked = bool(result.unpack()[0])
            self.screensaver.connect('g-signal', self.screen_changed)
        except GLib.Error:
            pass

    def power_changed(self, proxy, changed, invalidated):
        values = changed.unpack()
        if 'LidIsClosed' in values:
            self.lid_closed = bool(values['LidIsClosed'])

    def screen_changed(self, proxy, sender, name, args):
        if name == 'ActiveChanged':
            self.locked = bool(args.unpack()[0])

    def realize(self, widget):
        widget.get_window().input_shape_combine_region(cairo.Region(), 0, 0)

    def start_decoder(self):
        path = self.cfg.get('playback_path') or self.cfg.get('path')
        args = ['nice', '-n', '10', 'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
                '-filter_threads', '1', '-threads', '1', '-re', '-stream_loop', '-1',
                '-i', path, '-an', '-vf', f'fps={self.fps},scale={self.width}:{self.height}',
                '-pix_fmt', 'rgb24', '-threads', '1', '-f', 'rawvideo', 'pipe:1']
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        proc = self.proc
        size = self.width * self.height * 3
        def read():
            try:
                while not self.stop.is_set():
                    frame = proc.stdout.read(size)
                    if len(frame) != size:
                        break
                    try:
                        self.frames.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self.frames.put_nowait(frame)
                    except queue.Full:
                        pass
            finally:
                proc.stdout.close()
        threading.Thread(target=read, daemon=True).start()
        self.paused = False
        self.update_pause()

    def update_pause(self):
        if self.proc and self.proc.poll() is not None:
            self.restart = True
            Gtk.main_quit()
            return False
        active = self.x.active()
        visible_active = active not in (0, self.xid)
        if visible_active:
            # A minimized or destroyed window can remain the X11 active ID briefly.
            try:
                state = subprocess.run(['xprop', '-id', hex(active), '_NET_WM_STATE'],
                    capture_output=True, text=True, timeout=1)
                visible_active = state.returncode == 0 and '_NET_WM_STATE_HIDDEN' not in state.stdout
            except (OSError, subprocess.TimeoutExpired):
                pass
        pause = not self.probe and (self.lid_closed or self.locked or
            (self.cfg.get('auto_pause', True) and visible_active))
        if pause != self.paused and self.proc:
            try:
                self.proc.send_signal(signal.SIGSTOP if pause else signal.SIGCONT)
                self.paused = pause
            except ProcessLookupError:
                pass
        return True

    def check_extension(self):
        if not self.probe and shell_extension_active():
            Gtk.main_quit()
            return False
        if not self.probe:
            try:
                cfg = json.loads(CONFIG.read_text())
                if not cfg.get('enabled'):
                    Gtk.main_quit()
                    return False
                if cfg != self.cfg:
                    self.restart = True
                    Gtk.main_quit()
                    return False
            except (OSError, ValueError):
                Gtk.main_quit()
                return False
        return True

    def tick(self):
        if not self.paused:
            try:
                self.frame = self.frames.get_nowait()
                self.pix = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(self.frame),
                    GdkPixbuf.Colorspace.RGB, False, 8, self.width, self.height, self.width * 3)
                self.area.queue_draw()
            except queue.Empty:
                pass
        return True

    def draw(self, widget, cr):
        cr.set_source_rgb(0.04, 0.05, 0.06)
        cr.paint()
        pix = self.pix or self.poster
        if not pix:
            return False
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        pw, ph = pix.get_width(), pix.get_height()
        scale = max(w / pw, h / ph)
        cr.save()
        cr.translate((w - pw * scale) / 2, (h - ph * scale) / 2)
        cr.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(cr, pix, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_FAST)
        cr.paint()
        cr.restore()
        return False

    def close(self):
        self.stop.set()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.SIGCONT)
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()


if __name__ == '__main__':
    try:
        cfg = json.loads(CONFIG.read_text())
        if not cfg.get('enabled') or cfg.get('kind') != 'video' or shell_extension_active():
            sys.exit(0)
        player = Player(cfg, '--probe' in sys.argv)
        try:
            Gtk.main()
        finally:
            player.close()
        if player.restart:
            sys.exit(75)
    except (OSError, ValueError, RuntimeError) as exc:
        print('Fundo Tech:', exc, file=sys.stderr)
        sys.exit(1)
