"""Prepare a lightweight local playback copy without changing the original."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

PROFILES = [
    {'width': 1280, 'height': 720, 'fps': 24, 'name': 'Alta'},
    {'width': 960, 'height': 540, 'fps': 20, 'name': 'Equilibrada'},
    {'width': 854, 'height': 480, 'fps': 15, 'name': 'Leve'},
    {'width': 640, 'height': 360, 'fps': 12, 'name': 'Econômica'},
    {'width': 480, 'height': 270, 'fps': 12, 'name': 'Mínima'},
]


def available_memory():
    try:
        return os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    except (ValueError, OSError):
        return 3 * 1024**3


def initial_level():
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:
        cores = os.cpu_count() or 2
    memory = available_memory()
    if cores >= 6 and memory >= 6 * 1024**3:
        return 0
    if cores >= 4 and memory >= 4 * 1024**3:
        return 1
    if cores >= 2 and memory >= 2 * 1024**3:
        return 4
    return 4


def encode(source, target, profile):
    w, h, fps = (profile[k] for k in ('width', 'height', 'fps'))
    fd, temp = tempfile.mkstemp(suffix='.mp4', dir=target.parent)
    os.close(fd)
    try:
        subprocess.run([
            'nice', '-n', '5', 'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-filter_threads', '1', '-threads', '2', '-i', str(source), '-an',
            '-vf', f'fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '24',
            '-threads', '2', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-y', temp,
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def playback_speed(path):
    start = time.monotonic()
    result = subprocess.run([
        'nice', '-n', '5', 'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
        '-filter_threads', '1', '-threads', '2', '-i', str(path), '-t', '3', '-an',
        '-pix_fmt', 'rgba', '-threads', '1', '-f', 'rawvideo', '-progress', 'pipe:1',
        '-y', '/dev/null',
    ], capture_output=True, text=True, timeout=30, check=True)
    elapsed = max(time.monotonic() - start, 0.01)
    times = [int(line.split('=', 1)[1]) for line in result.stdout.splitlines()
             if line.startswith('out_time_us=') and line.split('=', 1)[1].isdigit()]
    return max(times, default=0) / 1_000_000 / elapsed


def optimize(source):
    source = Path(source)
    folder = source.parent / 'optimized'
    folder.mkdir(parents=True, exist_ok=True)
    start = initial_level()
    for level in range(start, len(PROFILES)):
        profile = PROFILES[level]
        target = folder / f'{source.stem}-v1-{profile["height"]}p-{profile["fps"]}fps.mp4'
        if not target.is_file():
            encode(source, target, profile)
        try:
            speed = playback_speed(target)
        except (OSError, subprocess.SubprocessError):
            speed = 0
        if speed >= 1.7 or level == len(PROFILES) - 1:
            return str(target), dict(profile, level=level, measured_speed=round(speed, 2))
    raise RuntimeError('Não foi possível preparar o vídeo.')
