"""Download tab library: download jobs plus every video file found in the download folder.

Files are addressed by a short id (hash of the real path) so the proxy can serve thumbnails and
previews without exposing arbitrary paths. Thumbnails are single ffmpeg frames cached in
%TEMP%/JAppThumbs, keyed by id, size and modification time.
"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading

VIDEO_EXTENSIONS = {'.mp4', '.m4v', '.webm', '.mkv', '.mov', '.avi', '.wmv', '.flv', '.ts', '.mpg', '.mpeg', '.3gp'}
SKIP_SUFFIXES = ('.part', '.ytdl', '.temp', '.tmp')
MAX_DEPTH = 3
THUMB_DIR = os.path.join(tempfile.gettempdir(), 'JAppThumbs')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
CODE_RE = re.compile(r'(FC2[-_ ]?(?:PPV[-_ ]?)?\d{5,8}|[A-Za-z]{2,10}-\d{2,6})', re.I)
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def file_id(path):
    return hashlib.sha1(os.path.normcase(os.path.realpath(path)).encode('utf-8')).hexdigest()[:16]


def parse_filename(path):
    """Split a file name into code/actress/date/title.

    JApp names downloads CODE_actress_date_title; other names fall back to the code found
    anywhere in the name and the remaining text as the title.
    """
    stem = os.path.splitext(os.path.basename(path))[0]
    match = CODE_RE.search(stem)
    code = match.group(1).upper().replace('_', '-').replace(' ', '-') if match else ''
    result = {'code': code, 'actress': '', 'date': '', 'title': stem}
    parts = stem.split('_')
    if code and len(parts) >= 2 and parts[0].upper().replace('_', '-') == code:
        rest = parts[1:]
        if rest and not DATE_RE.match(rest[0]):
            result['actress'] = rest.pop(0)
        if rest and DATE_RE.match(rest[0]):
            result['date'] = rest.pop(0)
        result['title'] = '_'.join(rest) or stem
    return result


class DownloadLibrary:
    def __init__(self, download_dir):
        self.download_dir = os.path.realpath(download_dir)
        self.lock = threading.Lock()
        self.files = {}
        self.thumb_gate = threading.BoundedSemaphore(2)

    def scan(self):
        """Return [{id, file_path, size, mtime}] for every video file in the download folder."""
        found = []
        if not os.path.isdir(self.download_dir):
            return found
        base_depth = self.download_dir.rstrip(os.sep).count(os.sep)
        for root, dirs, names in os.walk(self.download_dir):
            if root.count(os.sep) - base_depth >= MAX_DEPTH:
                dirs[:] = []
            dirs[:] = [name for name in dirs if not name.startswith('.')]
            for name in names:
                lowered = name.lower()
                if lowered.endswith(SKIP_SUFFIXES) or os.path.splitext(lowered)[1] not in VIDEO_EXTENSIONS:
                    continue
                path = os.path.realpath(os.path.join(root, name))
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                found.append({'id': file_id(path), 'file_path': path, 'size': stat.st_size, 'mtime': stat.st_mtime})
        with self.lock:
            self.files = {item['id']: item['file_path'] for item in found}
        return found

    def register(self, path):
        path = os.path.realpath(path)
        key = file_id(path)
        with self.lock:
            self.files[key] = path
        return key

    def path_for(self, key):
        with self.lock:
            path = self.files.get(str(key or ''))
        if not path or not os.path.isfile(path):
            return None
        try:
            if os.path.commonpath((self.download_dir, path)) != self.download_dir:
                return None
        except ValueError:
            return None
        return path

    def thumbnail(self, key):
        """Path of a cached JPEG frame for the file, created on first request (None on failure)."""
        path = self.path_for(key)
        ffmpeg = shutil.which('ffmpeg')
        if not path or not ffmpeg:
            return None
        stat = os.stat(path)
        os.makedirs(THUMB_DIR, exist_ok=True)
        target = os.path.join(THUMB_DIR, f'{key}_{stat.st_size}_{int(stat.st_mtime)}.jpg')
        if os.path.isfile(target) and os.path.getsize(target) > 0:
            return target
        with self.thumb_gate:
            if os.path.isfile(target) and os.path.getsize(target) > 0:
                return target
            temp = target + '.tmp.jpg'
            for seek in ('60', '5', '0'):
                command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-ss', seek, '-i', path,
                           '-frames:v', '1', '-vf', 'scale=480:-2', '-q:v', '4', temp]
                try:
                    subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=30, creationflags=NO_WINDOW)
                except (OSError, subprocess.SubprocessError):
                    continue
                if os.path.isfile(temp) and os.path.getsize(temp) > 0:
                    os.replace(temp, target)
                    return target
            try:
                os.remove(temp)
            except OSError:
                pass
        return None
