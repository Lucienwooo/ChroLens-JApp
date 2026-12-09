"""Card hover previews for public media pages (hanime1 / huangguo) that publish no preview clip.

hanime1 pages resolve to plain MP4 files: the card plays the lowest quality file through the
local media proxy. huangguo pages resolve to HLS, which a bare <video> element cannot play, so
ffmpeg cuts a short muted MP4 clip once and later requests reuse the cached file.
"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from network.media_proxy import register_media
from scrapers.media_sites import resolve_media

RESOLVE_GATE = threading.BoundedSemaphore(3)
CLIP_GATE = threading.BoundedSemaphore(2)
CACHE_LOCK = threading.Lock()
RESOLVED = {}            # page url -> (expires, local stream url)
RESOLVE_TTL = 20 * 60
CLIP_LOCKS = {}
CLIP_SECONDS = 8
CLIP_START = 20
CLIP_DIR = os.path.join(tempfile.gettempdir(), 'JAppPreview')
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _stream(page_url, port):
    now = time.monotonic()
    with CACHE_LOCK:
        cached = RESOLVED.get(page_url)
        if cached and cached[0] > now:
            return cached[1], cached[2]
    with RESOLVE_GATE:
        sources = resolve_media(page_url)
    if not sources:
        raise LookupError('no media source')
    source = min(sources, key=lambda item: item.height or 10 ** 6)
    local = register_media(source, port)
    with CACHE_LOCK:
        RESOLVED[page_url] = (now + RESOLVE_TTL, local, source.kind)
        if len(RESOLVED) > 400:
            RESOLVED.pop(next(iter(RESOLVED)), None)
    return local, source.kind


def preview_target(page_url, port):
    """Return ('redirect', url) for a directly playable file or ('file', path) for a cut clip."""
    local, kind = _stream(page_url, port)
    if kind != 'hls':
        return 'redirect', local
    return 'file', _clip(page_url, local)


def _clip(page_url, local_playlist):
    os.makedirs(CLIP_DIR, exist_ok=True)
    name = hashlib.sha256(page_url.encode('utf-8')).hexdigest()[:32] + '.mp4'
    target = os.path.join(CLIP_DIR, name)
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return target
    with CACHE_LOCK:
        lock = CLIP_LOCKS.setdefault(name, threading.Lock())
    with lock:
        if os.path.exists(target) and os.path.getsize(target) > 0:
            return target
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise FileNotFoundError('ffmpeg is required for HLS previews')
        partial = target + '.part.mp4'
        # The playlist is served by JApp's own proxy (headers already applied). These segments use
        # disguised extensions, hence -extension_picky 0; -reconnect* flags hang on such streams.
        command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-rw_timeout', '20000000',
                   '-extension_picky', '0', '-ss', str(CLIP_START), '-i', local_playlist,
                   '-t', str(CLIP_SECONDS), '-an', '-vf', 'scale=-2:270', '-c:v', 'libx264',
                   '-preset', 'veryfast', '-crf', '30', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                   partial]
        with CLIP_GATE:
            result = subprocess.run(command, capture_output=True, timeout=90, creationflags=CREATE_NO_WINDOW)
        if result.returncode or not os.path.exists(partial) or os.path.getsize(partial) == 0:
            # Short videos: retry from the start.
            command[command.index('-ss') + 1] = '0'
            with CLIP_GATE:
                result = subprocess.run(command, capture_output=True, timeout=90, creationflags=CREATE_NO_WINDOW)
        if result.returncode or not os.path.exists(partial) or os.path.getsize(partial) == 0:
            message = result.stderr.decode('utf-8', 'replace').strip()[-300:]
            raise RuntimeError(f'preview clip failed: {message}')
        os.replace(partial, target)
    return target


def serve_file(handler, path, content_type='video/mp4'):
    """Serve a small local file with single-range support so the card can scrub it."""
    size = os.path.getsize(path)
    start, end = 0, size - 1
    match = re.match(r'bytes=(\d*)-(\d*)$', handler.headers.get('Range', '') or '')
    partial = bool(match and (match[1] or match[2]))
    if partial:
        if match[1]:
            start = int(match[1])
            end = min(int(match[2]), size - 1) if match[2] else size - 1
        else:
            start = max(0, size - int(match[2]))
        if start > end:
            handler.send_response(416)
            handler.send_header('Content-Range', f'bytes */{size}')
            handler.end_headers()
            return
    handler.send_response(206 if partial else 200)
    handler.send_header('Content-Type', content_type)
    handler.send_header('Accept-Ranges', 'bytes')
    handler.send_header('Content-Length', str(end - start + 1))
    if partial:
        handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
    handler.send_header('Cache-Control', 'max-age=3600')
    handler.end_headers()
    with open(path, 'rb') as stream:
        stream.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = stream.read(min(65536, remaining))
            if not chunk:
                break
            handler.wfile.write(chunk)
            remaining -= len(chunk)
