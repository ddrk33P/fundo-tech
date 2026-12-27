#!/usr/bin/python3
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf, Gio, GLib, Gtk
import native_fallback
import adaptive_quality

UUID = 'fundo-tech@fundo-tech.local'
CONFIG = Path(GLib.get_user_config_dir()) / 'fundo-tech' / 'config.json'
MEDIA = Path(GLib.get_user_data_dir()) / 'fundo-tech' / 'media'


def read_config():
    try:
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=CONFIG.parent,
                                     delete=False) as f:
        tmp = f.name
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, CONFIG)


def import_media(source):
    source = Path(source)
    MEDIA.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    tmp = None
    try:
        with source.open('rb') as src, tempfile.NamedTemporaryFile(dir=MEDIA, delete=False) as dst:
            tmp = Path(dst.name)
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                dst.write(chunk)
        suffix = source.suffix.lower()
        if not suffix or len(suffix) > 12 or not suffix[1:].isalnum():
            suffix = '.media'
        final = MEDIA / (digest.hexdigest() + suffix)
        if final.exists():
            tmp.unlink()
        else:
            os.replace(tmp, final)
        tmp = None
        return final
    finally:
        if tmp and tmp.exists():
            tmp.unlink()


def media_details(path):
    try:
        pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 64, 64, True)
        if pix:
            return 'image', None
    except GLib.Error:
        pass
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-select_streams', 'v:0',
         '-show_entries', 'stream=width,height', '-of', 'json', str(path)],
        capture_output=True, text=True, timeout=30, check=True)
    if not json.loads(result.stdout).get('streams'):
        raise ValueError('O arquivo não contém vídeo.')
    poster = path.with_name(path.name + '.poster.jpg')
    if not poster.exists():
        with tempfile.NamedTemporaryFile(dir=MEDIA, suffix='.jpg', delete=False) as f:
            tmp = Path(f.name)
        try:
            subprocess.run(
                ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                 '-i', str(path), '-frames:v', '1', '-vf',
                 'scale=960:540:force_original_aspect_ratio=increase,crop=960:540',
                 str(tmp)], capture_output=True, timeout=90, check=True)
            os.replace(tmp, poster)
        finally:
            if tmp.exists():
                tmp.unlink()
    return 'video', str(poster)


def player_service(action):
    try:
        subprocess.run(['systemctl', '--user', action, 'fundo-tech-player.service'],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def set_extension(enabled):
    shell = Gio.Settings.new('org.gnome.shell')
    ids = list(shell.get_strv('enabled-extensions'))
    if enabled:
        if UUID not in ids:
            ids.append(UUID)
    else:
        ids = [x for x in ids if x != UUID]
    shell.set_strv('enabled-extensions', ids)
    Gio.Settings.sync()
    # Ask the running shell to activate the installed extension immediately.
    try:
        result = subprocess.run(['gnome-extensions', 'enable' if enabled else 'disable', UUID],
                                capture_output=True, text=True, timeout=10)
        if enabled and result.returncode:
            return False
    except (OSError, subprocess.TimeoutExpired):
        return False
    return True


class Window(Gtk.Window):
    def __init__(self):
        super().__init__(title='Fundo Tech')
        self.set_icon_name('fundo-tech')
        self.set_default_size(510, 360)
        self.set_border_width(20)
        self.connect('delete-event', self.on_delete)
        self.connect('destroy', Gtk.main_quit)
        self.busy = False
        self.cfg = read_config()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add(box)
        title = Gtk.Label()
        title.set_markup('<span size="xx-large" weight="bold">Fundo Tech</span>')
        title.set_xalign(0)
        box.pack_start(title, False, False, 0)
        desc = Gtk.Label(label='Personalize a área de trabalho com uma foto ou um vídeo.')
        desc.set_xalign(0)
        desc.set_line_wrap(True)
        box.pack_start(desc, False, False, 0)
        self.file = Gtk.FileChooserButton(title='Escolher foto ou vídeo')
        filt = Gtk.FileFilter()
        filt.set_name('Fotos e vídeos')
        filt.add_pixbuf_formats()
        filt.add_mime_type('video/*')
        self.file.add_filter(filt)
        if self.cfg.get('path') and Path(self.cfg['path']).is_file():
            self.file.set_filename(self.cfg['path'])
        box.pack_start(self.file, False, False, 0)
        self.pause = Gtk.CheckButton(label='Pausar vídeo quando houver uma janela aberta')
        self.pause.set_active(self.cfg.get('auto_pause', True) is not False)
        box.pack_start(self.pause, False, False, 0)
        info = Gtk.Label(label='A tampa fechada e a suspensão sempre pausam o vídeo. '
                               'Ao voltar à área de trabalho, ele continua.')
        info.set_xalign(0)
        info.set_line_wrap(True)
        box.pack_start(info, False, False, 0)
        row = Gtk.Box(spacing=8)
        box.pack_start(row, False, False, 0)
        self.apply_button = Gtk.Button(label='Aplicar e salvar')
        self.apply_button.get_style_context().add_class('suggested-action')
        self.apply_button.connect('clicked', self.apply)
        row.pack_start(self.apply_button, True, True, 0)
        self.restore_button = Gtk.Button(label='Restaurar fundo normal')
        self.restore_button.connect('clicked', self.restore)
        row.pack_start(self.restore_button, True, True, 0)
        quality = self.cfg.get('quality', {})
        self.quality_label = Gtk.Label(label='Qualidade automática' +
            (' · ' + quality['name'] if quality.get('name') else ''))
        self.quality_label.set_xalign(0)
        box.pack_start(self.quality_label, False, False, 0)
        self.status = Gtk.Label(label='Fundo personalizado ativo.' if self.cfg.get('enabled')
                                else 'Escolha um arquivo para começar.')
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        box.pack_start(self.status, False, False, 0)

    def on_delete(self, *_):
        if self.busy:
            self.status.set_text('Aguarde a cópia do arquivo terminar.')
            return True
        return False

    def set_busy(self, busy):
        self.busy = busy
        self.apply_button.set_sensitive(not busy)
        self.restore_button.set_sensitive(not busy)
        self.file.set_sensitive(not busy)
        self.pause.set_sensitive(not busy)

    def apply(self, *_):
        source = self.file.get_filename()
        if not source or not Path(source).is_file():
            self.status.set_text('Escolha uma foto ou vídeo primeiro.')
            return
        self.set_busy(True)
        self.status.set_text('Preparando o arquivo e ajustando a qualidade ao computador…')
        auto_pause = self.pause.get_active()
        def prepare():
            try:
                path = import_media(source)
                kind, poster = media_details(path)
                playback, quality = (adaptive_quality.optimize(path)
                                     if kind == 'video' else (None, None))
                GLib.idle_add(self.finish, str(path), kind, poster, auto_pause, playback, quality, None)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                GLib.idle_add(self.finish, None, None, None, auto_pause, None, None, str(exc))
        threading.Thread(target=prepare, daemon=True).start()

    def finish(self, path, kind, poster, auto_pause, playback, quality, error):
        self.set_busy(False)
        if error:
            self.status.set_text('Não foi possível preparar o arquivo: ' + error)
            return False
        try:
            self.cfg = dict(enabled=True, path=path, kind=kind, poster=poster,
                            auto_pause=auto_pause)
            if playback and quality:
                self.cfg.update(playback_path=playback, quality=quality)
                self.quality_label.set_text('Qualidade automática · ' + quality['name'] +
                    f" · {quality['width']}×{quality['height']} · {quality['fps']} fps")
            save_config(self.cfg)
            active = set_extension(True)
            if active:
                player_service('stop')
                native_fallback.restore()
                self.status.set_text('Fundo salvo. Feche esta janela para ver o vídeo em movimento.')
            else:
                self.set_busy(True)
                self.status.set_text('Preparando uma prévia estática leve…')
                def preview():
                    try:
                        uri = native_fallback.prepare(path, kind, poster)
                        GLib.idle_add(self.preview_ready, uri, None)
                    except (OSError, ValueError, subprocess.SubprocessError) as exc:
                        GLib.idle_add(self.preview_ready, None, str(exc))
                threading.Thread(target=preview, daemon=True).start()
        except OSError as exc:
            self.status.set_text('Erro ao salvar: ' + str(exc))
        return False

    def preview_ready(self, uri, error):
        self.set_busy(False)
        try:
            if error:
                self.status.set_text('Não foi possível preparar a prévia: ' + error)
            else:
                native_fallback.apply(uri)
                if self.cfg.get('kind') == 'video':
                    player_service('restart')
                    self.status.set_text('Vídeo leve iniciado na área de trabalho.')
                else:
                    player_service('stop')
                    self.status.set_text('Foto aplicada.')
        except (OSError, ValueError) as exc:
            self.status.set_text('Erro ao aplicar a prévia: ' + str(exc))
        return False

    def restore(self, *_):
        try:
            self.cfg['enabled'] = False
            player_service('stop')
            native_fallback.restore()
            save_config(self.cfg)
            set_extension(False)
            self.status.set_text('Fundo normal restaurado. Seus arquivos continuam salvos.')
        except OSError as exc:
            self.status.set_text('Erro ao restaurar: ' + str(exc))


if __name__ == '__main__':
    window = Window()
    window.show_all()
    Gtk.main()
