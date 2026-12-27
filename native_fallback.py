import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from gi.repository import Gio, GLib

ROOT = Path(GLib.get_user_data_dir()) / 'fundo-tech' / 'slides'
BACKUP = Path(GLib.get_user_config_dir()) / 'fundo-tech' / 'native-backup.json'
KEYS = ('picture-uri', 'picture-uri-dark', 'picture-options')


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     delete=False) as f:
        temp = f.name
        json.dump(data, f, ensure_ascii=False)
    os.replace(temp, path)


def prepare(path, kind, poster=None):
    # A static preview avoids continuously waking the compositor before the
    # Shell extension has been loaded in the next login.
    image = Path(path) if kind == 'image' else Path(poster) if poster else None
    if not image or not image.is_file():
        raise ValueError('A imagem de prévia não está disponível.')
    return image.resolve().as_uri()


def apply(uri):
    settings = Gio.Settings.new('org.gnome.desktop.background')
    if BACKUP.exists():
        data = json.loads(BACKUP.read_text())
    else:
        data = {'original': {k: settings.get_string(k) for k in KEYS
                             if k in settings.list_keys()}}
    data['fallback_uri'] = uri
    write_json(BACKUP, data)
    for key in KEYS[:2]:
        if key in settings.list_keys():
            settings.set_string(key, uri)
    settings.set_string('picture-options', 'zoom')
    Gio.Settings.sync()


def restore():
    if not BACKUP.exists():
        return
    data = json.loads(BACKUP.read_text())
    settings = Gio.Settings.new('org.gnome.desktop.background')
    uri = data.get('fallback_uri')
    matched = False
    for key in KEYS[:2]:
        if key in settings.list_keys() and settings.get_string(key) == uri:
            settings.set_string(key, data['original'][key])
            matched = True
    if matched and 'picture-options' in data.get('original', {}):
        settings.set_string('picture-options', data['original']['picture-options'])
    Gio.Settings.sync()
    BACKUP.unlink()
