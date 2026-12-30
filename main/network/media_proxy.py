"""Serve resolved public media to the existing JApp player and downloader."""

import html
import json
import re
import threading
import time
import uuid
from hashlib import sha256
from urllib.parse import urljoin, urlsplit

from scrapers.media_sites import public_url, request

URI = re.compile(r'(\bURI=")([^"]+)(")')
LOCK = threading.Lock()
TRANSFERS = {}
MAX_AGE = 6 * 3600


def register_media(source, port):
    now = time.monotonic()
    token = uuid.uuid4().hex
    state = LocalMedia(token, source, port)
    with LOCK:
        for old_token, (expires, _) in tuple(TRANSFERS.items()):
            if expires < now:
                TRANSFERS.pop(old_token, None)
        TRANSFERS[token] = (now + MAX_AGE, state)
    return state.url(source.url)


class LocalMedia:
    def __init__(self, token, source, port):
        self.token = token
        self.source = source
        self.port = port
        self.targets = {}

    def url(self, source_url, playlist=False):
        path = urlsplit(source_url).path
        match = re.search(r'\.([a-z0-9]{1,6})$', path, re.I)
        suffix = match[1].lower() if match else ''
        playlist = playlist or suffix == 'm3u8' or (source_url == self.source.url and self.source.kind == 'hls')
        target_id = sha256((str(playlist) + source_url).encode('utf-8')).hexdigest()[:24]
        with LOCK:
            self.targets[target_id] = (source_url, playlist)
        if playlist:
            suffix = 'm3u8'
        elif source_url == self.source.url:
            suffix = 'mp4'
        elif suffix not in {'ts', 'm4s', 'mp4', 'key', 'aac', 'ac3', 'm4a', 'vtt', 'webvtt', 'png'}:
            suffix = 'ts'
        return f'http://127.0.0.1:{self.port}/resolved_media/{self.token}/{target_id}.{suffix}'

    def serve(self, handler, target_id, head=False):
        entry = self.targets.get(target_id)
        if not entry:
            handler.send_error(404)
            return
        target, declared_playlist = entry
        range_value = handler.headers.get('Range')
        with request(target, method='HEAD' if head else 'GET', stream=True, headers=lambda url: {
            'Accept-Encoding': 'identity', **self.source.headers_for(url),
            **({'Range': range_value} if range_value else {})
        }) as response:
            content_type = response.headers.get('Content-Type', '')
            is_hls = declared_playlist or 'mpegurl' in content_type.lower()
            if is_hls and not head:
                payload = bytearray()
                for chunk in response.iter_content(65536):
                    payload.extend(chunk)
                    if len(payload) > 2 * 1024 * 1024:
                        raise ValueError('播放清單超過大小上限。')
                manifest = payload.decode('utf-8-sig')
                if not manifest.lstrip().startswith('#EXTM3U'):
                    raise ValueError('來源沒有提供有效播放清單。')

                def route(value, playlist=False):
                    absolute = urljoin(response.url, value)
                    if not public_url(absolute):
                        raise ValueError('播放清單含有無效的來源。')
                    return self.url(absolute, playlist)

                lines = []
                next_is_playlist = False
                for line in manifest.splitlines():
                    if line.startswith('#'):
                        if line.startswith('#EXT-X-STREAM-INF:'):
                            next_is_playlist = True
                        rendition = line.startswith(('#EXT-X-MEDIA:', '#EXT-X-I-FRAME-STREAM-INF:'))
                        line = URI.sub(lambda m: m[1] + route(m[2], rendition) + m[3], line)
                    elif line.strip():
                        line = route(line.strip(), next_is_playlist)
                        next_is_playlist = False
                    lines.append(line)
                data = ('\n'.join(lines) + '\n').encode()
                handler.send_response(200)
                handler.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                handler.send_header('Content-Length', str(len(data)))
                handler.end_headers()
                handler.wfile.write(data)
                return
            chunks = None if head else response.iter_content(65536)
            prefix = b''
            stripped = False
            if chunks is not None and self.source.strip_ts_prefix and not range_value and (
                    'image/' in content_type.lower() or target.split('?', 1)[0].lower().endswith(('.png', '.ts'))):
                prefix = next(chunks, b'')
                if prefix.startswith(b'\x89PNG'):
                    offset = next((i for i in range(min(8000, len(prefix) - 188 * 4))
                                   if all(prefix[i + 188 * packet] == 0x47 for packet in range(5))), None)
                    if offset is None:
                        raise ValueError('無法辨識來源的 MPEG-TS 封包。')
                    prefix = prefix[offset:]
                    stripped = True
            handler.send_response(response.status_code)
            fallback_type = 'video/mp4' if target == self.source.url and self.source.kind == 'mp4' else 'application/octet-stream'
            if stripped:
                content_type = 'video/mp2t'
            handler.send_header('Content-Type', content_type or fallback_type)
            for header in ('Content-Length', 'Content-Range', 'Accept-Ranges'):
                if header in response.headers and not stripped:
                    handler.send_header(header, response.headers[header])
            handler.end_headers()
            if prefix:
                handler.wfile.write(prefix)
            if chunks is not None:
                for chunk in chunks:
                    handler.wfile.write(chunk)


def serve_media(handler, path, head=False):
    match = re.fullmatch(r'/resolved_media/([a-f0-9]{32})/([a-f0-9]{24})\.\w+', path)
    with LOCK:
        expires, state = TRANSFERS.get(match[1], (0, None)) if match else (0, None)
    if state is None or expires < time.monotonic():
        handler.send_error(404)
        return
    state.serve(handler, match[2], head)


def player_html(url, muted=True, tracks=()):
    safe_url = json.dumps(url).replace('<', '\\u003c')
    muted_attr = ' muted' if muted else ''
    track_html = ''.join(
        f'<track kind="subtitles" src="{html.escape(src)}" srclang="{html.escape(lang)}" '
        f'label="{html.escape(label)}"{" default" if index == 0 else ""}>'
        for index, (lang, label, src) in enumerate(tracks or ()))
    return f'''<!doctype html><html><head><meta charset="utf-8">
<style>html,body,video{{width:100%;height:100%;margin:0;background:#000}}</style>
<script src="/vendor/hls.min.js"></script>
</head><body><video id="video" controls autoplay playsinline crossorigin{muted_attr}>{track_html}</video>
<script>
const video = document.getElementById('video');
const url = {safe_url};
if (url.endsWith('.m3u8') && window.Hls && Hls.isSupported()) {{
    // Small sync panes start low with a short buffer; quality follows the pane size.
    const small = window.innerWidth * window.innerHeight < 640 * 400;
    const hls = new Hls({{capLevelToPlayerSize: true, startLevel: small ? 0 : -1,
                         maxBufferLength: small ? 20 : 30, maxMaxBufferLength: small ? 40 : 600}});
    window.addEventListener('resize', () => {{
        const now = window.innerWidth * window.innerHeight < 640 * 400;
        hls.config.maxBufferLength = now ? 20 : 30;
        hls.config.maxMaxBufferLength = now ? 40 : 600;
    }});
    hls.loadSource(url);
    hls.attachMedia(video);
}} else {{
    video.src = url;
}}
</script><script src="/player_volume.js"></script></body></html>'''.encode('utf-8')
