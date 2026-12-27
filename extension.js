import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GdkPixbuf from 'gi://GdkPixbuf';
import Meta from 'gi://Meta';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const PROFILES = [
    {width: 1280, height: 720, fps: 24},
    {width: 960, height: 540, fps: 20},
    {width: 854, height: 480, fps: 15},
    {width: 640, height: 360, fps: 12},
    {width: 480, height: 270, fps: 12},
];

export default class FundoTech extends Extension {
    enable() {
        this._actors = [];
        this._proc = null;
        this._cancel = null;
        this._pending = false;
        this._paused = false;
        this._closed = false;
        this._sleep = false;
        this._subscriptions = [];
        this._dir = Gio.File.new_for_path(GLib.build_filenamev([
            GLib.get_user_config_dir(), 'fundo-tech']));
        GLib.mkdir_with_parents(this._dir.get_path(), 0o700);
        this._file = this._dir.get_child('config.json');
        this._monitor = this._dir.monitor_directory(Gio.FileMonitorFlags.NONE, null);
        this._watch = this._monitor.connect('changed', () => {
            if (this._delay) GLib.source_remove(this._delay);
            this._delay = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 250, () => {
                this._delay = 0;
                this._reload();
                return GLib.SOURCE_REMOVE;
            });
        });
        this._resize = Main.layoutManager.connect('monitors-changed', () => this._reload());
        this._subscribePower();
        this._reload();
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 700, () => {
            this._updatePlayback();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _subscribePower() {
        try {
            const bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, null);
            this._bus = bus;
            this._subscriptions.push(bus.signal_subscribe(
                'org.freedesktop.UPower', 'org.freedesktop.DBus.Properties',
                'PropertiesChanged', '/org/freedesktop/UPower', null,
                Gio.DBusSignalFlags.NONE, (_b, _s, _p, _i, _m, args) => {
                    const [iface, values] = args.deep_unpack();
                    if (iface === 'org.freedesktop.UPower' && 'LidIsClosed' in values) {
                        const value = values.LidIsClosed;
                        this._closed = typeof value === 'boolean' ? value : value.deep_unpack();
                        this._updatePlayback();
                    }
                }));
            this._subscriptions.push(bus.signal_subscribe(
                'org.freedesktop.login1', 'org.freedesktop.login1.Manager',
                'PrepareForSleep', '/org/freedesktop/login1', null,
                Gio.DBusSignalFlags.NONE, (_b, _s, _p, _i, _m, args) => {
                    [this._sleep] = args.deep_unpack();
                    this._updatePlayback();
                }));
            bus.call('org.freedesktop.UPower', '/org/freedesktop/UPower',
                'org.freedesktop.DBus.Properties', 'Get',
                new GLib.Variant('(ss)', ['org.freedesktop.UPower', 'LidIsClosed']),
                null, Gio.DBusCallFlags.NONE, 3000, null, (b, res) => {
                    try {
                        let [value] = b.call_finish(res).deep_unpack();
                        this._closed = typeof value === 'boolean' ? value : value.deep_unpack();
                        this._updatePlayback();
                    } catch (_) {}
                });
        } catch (e) {
            console.warn('Fundo Tech: energia indisponível: ' + e);
        }
    }

    _hasWindow() {
        const workspace = global.workspace_manager.get_active_workspace();
        return global.get_window_actors().some(actor => {
            const win = actor.meta_window;
            if (!win || win.minimized || win.is_skip_taskbar()) return false;
            const type = win.get_window_type();
            if (![Meta.WindowType.NORMAL, Meta.WindowType.DIALOG,
                Meta.WindowType.MODAL_DIALOG, Meta.WindowType.UTILITY].includes(type)) return false;
            return (win.is_on_all_workspaces() || win.get_workspace() === workspace)
                && win.showing_on_its_workspace();
        });
    }

    _stopVideo() {
        if (this._cancel) this._cancel.cancel();
        this._cancel = null;
        if (this._proc) {
            try { this._proc.force_exit(); } catch (_) {}
        }
        this._proc = null;
        this._pending = false;
        this._paused = false;
        this._frame = null;
        this._offset = 0;
    }

    _clearActors() {
        for (const actor of this._actors) actor.destroy();
        this._actors = [];
    }

    _place() {
        this._clearActors();
        if (!this._content) return;
        for (const m of Main.layoutManager.monitors) {
            const actor = new Clutter.Actor({
                x: m.x, y: m.y, width: m.width, height: m.height,
                content: this._content, content_gravity: Clutter.ContentGravity.RESIZE_FILL,
                reactive: false,
            });
            Main.layoutManager._backgroundGroup.add_child(actor);
            this._actors.push(actor);
        }
    }

    _setImage(path) {
        let pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 2560, 2560, true);
        const monitor = Main.layoutManager.primaryMonitor;
        if (monitor && monitor.width && monitor.height) {
            const ratio = monitor.width / monitor.height;
            const w = pix.get_width(), h = pix.get_height();
            const cw = Math.min(w, Math.max(1, Math.round(h * ratio)));
            const ch = Math.min(h, Math.max(1, Math.round(w / ratio)));
            pix = pix.new_subpixbuf(Math.floor((w - cw) / 2), Math.floor((h - ch) / 2), cw, ch);
        }
        this._content.set_data(this._context, pix.get_pixels(),
            pix.get_has_alpha() ? Cogl.PixelFormat.RGBA_8888 : Cogl.PixelFormat.RGB_888,
            pix.get_width(), pix.get_height(), pix.get_rowstride());
    }

    _reload() {
        this._stopVideo();
        this._clearActors();
        this._content = null;
        this._cfg = null;
        try {
            const [ok, bytes] = this._file.load_contents(null);
            if (!ok) return;
            const cfg = JSON.parse(new TextDecoder().decode(bytes));
            if (!cfg.enabled || !cfg.path) return;
            this._cfg = cfg;
            const level = cfg.quality?.level;
            this._runtimeLevel = Number.isInteger(level) && level >= 0 && level < PROFILES.length
                ? level : 3;
            this._context = Clutter.get_default_backend().get_cogl_context();
            this._content = St.ImageContent.new_with_preferred_size(960, 540);
            if (cfg.kind === 'image') this._setImage(cfg.path);
            else if (cfg.poster) this._setImage(cfg.poster);
            this._place();
            this._restoreNativePreview();
            this._updatePlayback();
        } catch (e) {
            console.warn('Fundo Tech: ' + e);
            this._stopVideo();
            this._clearActors();
            this._content = null;
            this._cfg = null;
        }
    }

    _restoreNativePreview() {
        const file = this._dir.get_child('native-backup.json');
        if (!file.query_exists(null)) return;
        try {
            const [ok, bytes] = file.load_contents(null);
            if (!ok) return;
            const backup = JSON.parse(new TextDecoder().decode(bytes));
            const settings = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
            let matched = false;
            for (const key of ['picture-uri', 'picture-uri-dark']) {
                if (settings.settings_schema.has_key(key) &&
                    settings.get_string(key) === backup.fallback_uri &&
                    key in backup.original) {
                    settings.set_string(key, backup.original[key]);
                    matched = true;
                }
            }
            if (matched && 'picture-options' in backup.original)
                settings.set_string('picture-options', backup.original['picture-options']);
            Gio.Settings.sync();
            file.delete(null);
        } catch (e) {
            console.warn('Fundo Tech: restauração da prévia: ' + e);
        }
    }

    _updatePlayback() {
        if (!this._cfg || this._cfg.kind !== 'video') return;
        const pause = this._closed || this._sleep || Main.sessionMode.isLocked
            || Main.sessionMode.isGreeter || Main.overview.visible
            || (this._cfg.auto_pause !== false && this._hasWindow());
        if (pause && this._proc && !this._paused) {
            try { this._proc.send_signal(19); this._paused = true; } catch (_) {}
        } else if (!pause && this._proc && this._paused) {
            try {
                this._proc.send_signal(18);
                this._paused = false;
                this._sampleStart = 0;
                this._sampleFrames = 0;
                this._pump(this._proc, this._stream);
            } catch (_) {}
        } else if (!pause && !this._proc && GLib.get_monotonic_time() >= (this._retryAt ?? 0)) {
            this._startVideo();
        }
    }

    _startVideo() {
        try {
            const {width, height, fps} = PROFILES[this._runtimeLevel ?? 3];
            this._videoWidth = width;
            this._videoHeight = height;
            this._frameSize = width * height * 4;
            this._sampleStart = 0;
            this._sampleFrames = 0;
            const args = ['nice', '-n', '5', 'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
                '-filter_threads', '1', '-threads', '2', '-re', '-stream_loop', '-1',
                '-i', this._cfg.playback_path ?? this._cfg.path, '-an', '-vf',
                `fps=${fps},scale=${width}:${height}:force_original_aspect_ratio=increase,crop=${width}:${height}`,
                '-pix_fmt', 'rgba', '-threads', '1', '-f', 'rawvideo', 'pipe:1'];
            const proc = Gio.Subprocess.new(args,
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
            this._proc = proc;
            this._stream = proc.get_stdout_pipe();
            this._cancel = new Gio.Cancellable();
            this._paused = false;
            this._pump(proc, this._stream);
        } catch (e) {
            this._retryAt = GLib.get_monotonic_time() + 5000000;
            console.warn('Fundo Tech: vídeo indisponível: ' + e);
        }
    }

    _recordFrame() {
        const now = GLib.get_monotonic_time();
        if (!this._sampleStart) this._sampleStart = now;
        this._sampleFrames++;
        const elapsed = (now - this._sampleStart) / 1000000;
        if (elapsed < 5) return false;
        const actual = this._sampleFrames / elapsed;
        const target = PROFILES[this._runtimeLevel].fps;
        this._sampleStart = now;
        this._sampleFrames = 0;
        if (actual < target * 0.75 && this._runtimeLevel < PROFILES.length - 1) {
            this._runtimeLevel++;
            this._stopVideo();
            this._retryAt = 0;
            return true;
        }
        return false;
    }

    _pump(proc, stream) {
        if (this._proc !== proc || this._paused || this._pending) return;
        this._pending = true;
        stream.read_bytes_async(262144, GLib.PRIORITY_DEFAULT, this._cancel, (src, res) => {
            if (this._proc !== proc) return;
            this._pending = false;
            try {
                const chunk = src.read_bytes_finish(res).get_data();
                if (!chunk.length) {
                    this._stopVideo();
                    this._retryAt = GLib.get_monotonic_time() + 5000000;
                    return;
                }
                if (!this._frame) {
                    this._frame = new Uint8Array(this._frameSize);
                    this._offset = 0;
                }
                let pos = 0;
                while (pos < chunk.length) {
                    const n = Math.min(this._frameSize - this._offset, chunk.length - pos);
                    this._frame.set(chunk.subarray(pos, pos + n), this._offset);
                    this._offset += n;
                    pos += n;
                    if (this._offset === this._frameSize) {
                        if (!this._paused && this._content)
                            this._content.set_data(this._context, this._frame,
                                Cogl.PixelFormat.RGBA_8888, this._videoWidth, this._videoHeight, this._videoWidth * 4);
                        this._offset = 0;
                        if (!this._paused && this._recordFrame()) return;
                    }
                }
                this._pump(proc, stream);
            } catch (e) {
                if (this._proc === proc) {
                    console.warn('Fundo Tech: leitura de vídeo: ' + e);
                    this._stopVideo();
                    this._retryAt = GLib.get_monotonic_time() + 5000000;
                }
            }
        });
    }

    disable() {
        if (this._timer) GLib.source_remove(this._timer);
        if (this._delay) GLib.source_remove(this._delay);
        if (this._monitor) {
            this._monitor.disconnect(this._watch);
            this._monitor.cancel();
        }
        if (this._resize) Main.layoutManager.disconnect(this._resize);
        for (const id of this._subscriptions ?? []) this._bus?.signal_unsubscribe(id);
        this._stopVideo();
        this._clearActors();
        this._content = null;
        this._cfg = null;
        this._monitor = null;
        this._bus = null;
        this._timer = this._delay = this._resize = 0;
    }
}
