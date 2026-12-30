"""Local AI subtitles for favorites.

Pipeline: ffmpeg (16 kHz mono audio) -> energy VAD windows -> ReazonSpeech K2 v2
(sherpa-onnx CLI) -> Japanese SRT -> FuguMT ja-en -> OPUS-MT en-zh -> OpenCC
s2twp -> Traditional Chinese SRT.

Model packs are the pinned, SHA-256 verified packs published by
UAV-Downloader (Apache-2.0, https://github.com/Alos21750/UAV-Downloader).
Only favorites get subtitles; removing a favorite deletes its subtitle files.
"""

import atexit
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import wave
import zipfile

from utils.helpers import clean_code

PACK_RELEASE = 'https://github.com/Alos21750/UAV-Downloader/releases/download/v3.1.0/'
PACKS = {
    'asr': {
        'file': 'UAV_reazonspeech_asr_v1.zip',
        'size': 186_186_197,
        'sha256': 'cf55e5485e14715beee6e0b12ca2b0998ad73ec755513e80138fa5161693c700',
        'folder': 'reazonspeech_asr_v1',
        'check': 'runtime/sherpa-onnx-offline.exe',
    },
    'translation': {
        'file': 'UAV_local_translation_v1.zip',
        'size': 147_330_565,
        'sha256': '1259a2abeb5026411da39c6f3dcd69ebd70bed654ac9cfaaee0c7373867c0bb4',
        'folder': 'local_translation_v1',
        'check': 'models/opus-mt-en-zh-int8/model.bin',
    },
}
PIPELINE_VERSION = 'japp-reazonspeech-k2v2-fugumt-opus-v1'
SAMPLE_RATE = 16000
FRAME_SECONDS = 0.03
WINDOW_MAX_SECONDS = 25.0
MERGE_GAP_SECONDS = 0.6
CUE_MAX_CHARS = 28
CUE_MAX_SECONDS = 6.0
CUE_PAUSE_SECONDS = 1.2
CUE_MIN_CHARS = 5
FILLER_CUES = frozenset('はいえあんうおねほへ') | {'はい', 'うん', 'ああ', 'えっ', 'あっ', 'んっ', 'ん', 'うぅ', 'あぁ'}
CUE_PUNCTUATION = '。！？!?…'
# Every sherpa-onnx run loads the 180 MB model first (about 6 s), so windows go in large batches.
ASR_BATCH = 120
RETRY_AFTER_SECONDS = 30 * 60
AUDIO_PIECE_SECONDS = 600
AUDIO_WORKERS = 4
MAX_AUTO_RETRIES = 3
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


# ffmpeg downloads still running when JApp closes would keep going in the background.
LIVE_PROCESSES = set()


def _kill_live_processes():
    for process in list(LIVE_PROCESSES):
        try:
            if process.poll() is None:
                process.kill()
        except OSError:
            pass


atexit.register(_kill_live_processes)


class SubtitleError(RuntimeError):
    pass


class SubtitleCancelled(SubtitleError):
    pass


def _srt_time(seconds):
    millis = max(0, int(round(seconds * 1000)))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f'{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}'


def write_srt(path, cues):
    lines = []
    for index, (start, end, text) in enumerate(cues, 1):
        lines += [str(index), f'{_srt_time(start)} --> {_srt_time(end)}', text.strip(), '']
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as handle:
        handle.write('\n'.join(lines))
    os.replace(temp, path)


def srt_to_vtt(text):
    body = re.sub(r'(\d{2}:\d{2}:\d{2}),(\d{3})', r'\1.\2', text.replace('\r\n', '\n'))
    return 'WEBVTT\n\n' + body


def read_srt(path):
    with open(path, 'r', encoding='utf-8') as handle:
        blocks = handle.read().replace('\r\n', '\n').strip().split('\n\n')
    cues = []
    for block in blocks:
        lines = block.split('\n')
        if len(lines) < 3:
            continue
        match = re.match(r'(\d+):(\d+):(\d+),(\d+) --> (\d+):(\d+):(\d+),(\d+)', lines[1])
        if not match:
            continue
        values = [int(value) for value in match.groups()]
        start = values[0] * 3600 + values[1] * 60 + values[2] + values[3] / 1000
        end = values[4] * 3600 + values[5] * 60 + values[6] + values[7] / 1000
        cues.append((start, end, '\n'.join(lines[2:])))
    return cues


def speech_windows(samples):
    """Split 16 kHz int16 audio into speech windows using a relative energy gate."""
    import numpy as np
    frame = int(SAMPLE_RATE * FRAME_SECONDS)
    count = len(samples) // frame
    if count == 0:
        return []
    frames = samples[:count * frame].astype(np.float32).reshape(count, frame)
    energy = np.sqrt(np.mean(frames * frames, axis=1)) + 1e-6
    floor = np.percentile(energy, 20)
    peak = np.percentile(energy, 95)
    threshold = max(floor * 2.5, floor + (peak - floor) * 0.12, 150.0)
    active = energy > threshold
    regions, start = [], None
    for index, value in enumerate(active):
        if value and start is None:
            start = index
        elif not value and start is not None:
            regions.append([start * FRAME_SECONDS, index * FRAME_SECONDS])
            start = None
    if start is not None:
        regions.append([start * FRAME_SECONDS, count * FRAME_SECONDS])
    regions = [region for region in regions if region[1] - region[0] >= 0.15]
    merged = []
    for region in regions:
        if merged and region[0] - merged[-1][1] <= MERGE_GAP_SECONDS and region[1] - merged[-1][0] <= WINDOW_MAX_SECONDS:
            merged[-1][1] = region[1]
        else:
            merged.append(region)
    windows = []
    total = len(samples) / SAMPLE_RATE
    for begin, end in merged:
        begin, end = max(0.0, begin - 0.2), min(total, end + 0.2)
        while end - begin > WINDOW_MAX_SECONDS:
            windows.append((begin, begin + WINDOW_MAX_SECONDS))
            begin += WINDOW_MAX_SECONDS
        if end - begin >= 0.3:
            windows.append((begin, end))
    return windows


def cues_from_tokens(offset, payload):
    """Group sherpa-onnx tokens into readable cues with absolute timestamps."""
    tokens = payload.get('tokens') or []
    stamps = payload.get('timestamps') or []
    text = (payload.get('text') or '').strip()
    if not text:
        return []
    if not tokens or len(tokens) != len(stamps):
        return [(offset, offset + 2.0, text)]
    cues, current, start = [], '', None
    for index, token in enumerate(tokens):
        piece = token.replace('▁', '')
        stamp = float(stamps[index])
        if start is None:
            start = stamp
        current += piece
        next_stamp = float(stamps[index + 1]) if index + 1 < len(tokens) else stamp + 0.5
        split = (
            piece[-1:] in CUE_PUNCTUATION
            or len(current) >= CUE_MAX_CHARS
            or next_stamp - start >= CUE_MAX_SECONDS
            or (next_stamp - stamp >= CUE_PAUSE_SECONDS and len(current) >= CUE_MIN_CHARS)
            or next_stamp - stamp >= CUE_PAUSE_SECONDS * 2.5
            or index + 1 == len(tokens)
        )
        if split and current.strip():
            end = min(next_stamp, stamp + 1.2)
            cues.append((offset + start, offset + max(end, start + 0.6), current.strip()))
            current, start = '', None
    return cues


def tidy_cues(cues):
    """Drop bare filler sounds, order cues and remove overlaps from padded windows."""
    kept = sorted((cue for cue in cues if cue[2].strip('、。！？!?…ー〜っ ') not in FILLER_CUES
                   and len(cue[2].strip('、。！？!?…ー〜っ ')) > 1), key=lambda cue: cue[0])
    result = []
    for start, end, text in kept:
        if result:
            previous = result[-1]
            short = len(previous[2]) < CUE_MIN_CHARS or len(text) < CUE_MIN_CHARS
            if (short and start - previous[1] < 1.0 and previous[2][-1:] not in CUE_PUNCTUATION
                    and len(previous[2]) + len(text) <= CUE_MAX_CHARS):
                result[-1] = (previous[0], max(previous[1], end), previous[2] + text)
                continue
        if result and start < result[-1][1]:
            previous = result[-1]
            result[-1] = (previous[0], max(previous[0] + 0.3, start - 0.02), previous[2])
        result.append((start, end, text))
    return result


class SubtitleManager:
    def __init__(self, data_dir, resolve_stream):
        self.data_dir = os.path.abspath(data_dir)
        self.subtitle_dir = os.path.join(self.data_dir, 'Subtitles')
        self.model_dir = os.path.join(self.data_dir, 'AIModels')
        self.state_path = os.path.join(self.subtitle_dir, 'state.json')
        self.settings_path = os.path.join(self.data_dir, 'SubtitleSettings.json')
        self.resolve_stream = resolve_stream
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.queue = []
        self.current = None
        self.cancel_codes = set()
        # Every favorite is queued; the worker picks the most recently favorited first
        # (manual requests jump ahead), so old favorites are filled in over time.
        self.order = {}
        os.makedirs(self.subtitle_dir, exist_ok=True)
        self.settings = self._load_json(self.settings_path, {'enabled': True, 'chinese': True})
        self.state = self._load_json(self.state_path, {})
        for entry in self.state.values():
            if entry.get('status') in ('queued', 'running', 'idle'):
                entry['status'] = 'queued'
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()

    # ----- persistence -------------------------------------------------
    @staticmethod
    def _load_json(path, default):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                value = json.load(handle)
            if isinstance(value, type(default)):
                if isinstance(default, dict):
                    merged = dict(default)
                    merged.update(value)
                    return merged
                return value
        except (OSError, ValueError):
            pass
        return dict(default) if isinstance(default, dict) else default

    def _save_state(self):
        # Another program (antivirus, indexer, an editor) may hold state.json open for a moment;
        # a failed save must not fail the subtitle job, the next update writes it again.
        with self.lock:
            temp = self.state_path + '.tmp'
            for attempt in range(5):
                try:
                    with open(temp, 'w', encoding='utf-8') as handle:
                        json.dump(self.state, handle, ensure_ascii=False, indent=2)
                    os.replace(temp, self.state_path)
                    return
                except OSError:
                    time.sleep(0.1 * (attempt + 1))

    def get_settings(self):
        with self.lock:
            return dict(self.settings)

    def update_settings(self, changes):
        with self.lock:
            if isinstance(changes, dict):
                for key in ('enabled', 'chinese'):
                    if key in changes:
                        self.settings[key] = bool(changes[key])
            temp = self.settings_path + '.tmp'
            with open(temp, 'w', encoding='utf-8') as handle:
                json.dump(self.settings, handle, ensure_ascii=False, indent=2)
            os.replace(temp, self.settings_path)
            if self.settings['enabled']:
                self.wake.set()
            return dict(self.settings)

    # ----- favorites sync ---------------------------------------------
    @staticmethod
    def _key(video):
        return clean_code(video.get('code') or video.get('raw') or '').upper()

    def paths(self, code):
        safe = re.sub(r'[^A-Za-z0-9_.-]', '_', code)
        return {lang: os.path.join(self.subtitle_dir, f'{safe}.{lang}.srt') for lang in ('ja', 'zh-TW')}

    def sync_favorites(self, videos):
        """Queue new favorites; delete subtitles of codes that are no longer favorites."""
        favorites = {}
        order = {}
        for index, video in enumerate(videos or []):
            key = self._key(video)
            if key and video.get('url') and key not in favorites:
                favorites[key] = video
                # Newest first: later favorited_at, then earlier position in the list.
                order[key] = (str(video.get('favorited_at') or ''), -index)
        with self.lock:
            self.order = order
            for code in [code for code in self.state if code not in favorites]:
                self._delete_code(code)
            for code, video in favorites.items():
                entry = self.state.get(code)
                if entry:
                    entry['url'] = video.get('url')
                    continue
                self.state[code] = {'status': 'queued',
                                    'url': video.get('url'), 'progress': 0,
                                    'stage': '', 'error': '', 'updated': time.time()}
            self._save_state()
        self.wake.set()

    def _delete_code(self, code):
        if self.current == code:
            self.cancel_codes.add(code)
        for path in self.paths(code).values():
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError as error:
                print(f'Subtitle delete failed for {code}: {error}')
        shutil.rmtree(self._work_dir(code), ignore_errors=True)
        self.state.pop(code, None)

    def retry(self, code):
        code = clean_code(code).upper()
        with self.lock:
            entry = self.state.get(code)
            if not entry:
                return False
            entry.update(status='queued', error='', progress=0, stage='', priority=time.time(), attempts=0)
            self._save_state()
        self.wake.set()
        return True

    def status(self, code=None):
        with self.lock:
            if code:
                entry = dict(self.state.get(clean_code(code).upper()) or {})
                if entry:
                    key = clean_code(code).upper()
                    entry['languages'] = [lang for lang, path in self.paths(key).items() if os.path.isfile(path)]
                    if entry.get('status') == 'queued':
                        ahead = [other for other, item in self.state.items() if item.get('status') == 'queued']
                        manual = sorted((c for c in ahead if self.state[c].get('priority')), key=lambda c: self.state[c]['priority'])
                        rest = sorted((c for c in ahead if not self.state[c].get('priority')),
                                      key=lambda c: self.order.get(c, ('', float('-inf'))), reverse=True)
                        order = manual + rest
                        entry['position'] = order.index(key) + 1 if key in order else 0
                return entry
            summary = {}
            for entry in self.state.values():
                summary[entry.get('status', 'queued')] = summary.get(entry.get('status', 'queued'), 0) + 1
            errors = sorted(((code, entry) for code, entry in self.state.items() if entry.get('status') == 'error'),
                            key=lambda pair: pair[1].get('updated', 0), reverse=True)[:3]
            return {'settings': dict(self.settings), 'counts': summary, 'current': self.current,
                    'recent_errors': [{'code': code, 'error': entry.get('error', '')} for code, entry in errors],
                    'current_state': dict(self.state.get(self.current) or {}) if self.current else None}

    def subtitle_vtt(self, code, lang='zh-TW'):
        path = self.paths(clean_code(code).upper()).get(lang)
        if not path or not os.path.isfile(path):
            return ''
        with open(path, 'r', encoding='utf-8') as handle:
            return srt_to_vtt(handle.read())

    def available_languages(self, code):
        return [lang for lang, path in self.paths(clean_code(code).upper()).items() if os.path.isfile(path)]

    # ----- worker ------------------------------------------------------
    def _update(self, code, **changes):
        with self.lock:
            entry = self.state.get(code)
            if entry is None:
                return
            entry.update(changes, updated=time.time())
            self._save_state()

    def _check(self, code):
        if code in self.cancel_codes or code not in self.state:
            raise SubtitleCancelled('已取消收藏')

    def _next_code(self):
        with self.lock:
            if not self.settings.get('enabled') or not self.order:
                return None  # wait for the first favorites sync so ordering is known
            # Network failures (site down, timeouts) are tried again later, up to three times.
            now = time.time()
            for entry in self.state.values():
                if (entry.get('status') == 'error' and entry.get('attempts', 0) < MAX_AUTO_RETRIES
                        and now - entry.get('updated', 0) > RETRY_AFTER_SECONDS):
                    entry.update(status='queued', stage='', progress=0)
            queued = [code for code, entry in self.state.items() if entry.get('status') == 'queued']
            if not queued:
                return None
            manual = [code for code in queued if self.state[code].get('priority')]
            if manual:
                return min(manual, key=lambda code: self.state[code]['priority'])
            return max(queued, key=lambda code: self.order.get(code, ('', float('-inf'))))

    def _run(self):
        while True:
            code = self._next_code()
            if not code:
                self.wake.wait(timeout=30)
                self.wake.clear()
                continue
            with self.lock:
                self.current = code
                self.cancel_codes.discard(code)
                url = self.state[code].get('url')
            self._clean_other_work(code)
            try:
                self._update(code, status='running', stage='準備中', progress=0, error='')
                self._process(code, url)
                self._update(code, status='done', stage='完成', progress=100, pipeline=PIPELINE_VERSION, priority=0, attempts=0)
            except SubtitleCancelled:
                pass
            except Exception as error:
                with self.lock:
                    attempts = (self.state.get(code) or {}).get('attempts', 0) + 1
                if attempts >= MAX_AUTO_RETRIES:
                    shutil.rmtree(self._work_dir(code), ignore_errors=True)
                self._update(code, status='error', stage='', error=str(error)[:300], priority=0, attempts=attempts)
            finally:
                with self.lock:
                    self.current = None
                    if code in self.cancel_codes:
                        self.cancel_codes.discard(code)
                        shutil.rmtree(self._work_dir(code), ignore_errors=True)
                        for path in self.paths(code).values():
                            if os.path.exists(path):
                                os.remove(path)
                time.sleep(1)

    # ----- model packs -------------------------------------------------
    def ensure_pack(self, name, code=None):
        pack = PACKS[name]
        root = os.path.join(self.model_dir, pack['folder'])
        if os.path.isfile(os.path.join(root, pack['check'])):
            return root
        downloads = os.path.join(self.model_dir, '_downloads')
        os.makedirs(downloads, exist_ok=True)
        archive = os.path.join(downloads, pack['file'])
        if not (os.path.isfile(archive) and os.path.getsize(archive) == pack['size']):
            if code:
                self._update(code, stage='下載 AI 模型')
            part = archive + '.part'
            try:
                os.makedirs(downloads, exist_ok=True)
            except OSError as error:
                raise SubtitleError(f'無法建立模型資料夾：{error}') from error
            done = os.path.getsize(part) if os.path.exists(part) else 0
            request = urllib.request.Request(PACK_RELEASE + pack['file'], headers={
                'User-Agent': 'JApp', 'Range': f'bytes={done}-'} if done else {'User-Agent': 'JApp'})
            with urllib.request.urlopen(request, timeout=60) as response, open(part, 'ab' if done and response.status == 206 else 'wb') as handle:
                received = done if response.status == 206 else 0
                last_report = 0
                while True:
                    if code:
                        self._check(code)
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)
                    received += len(chunk)
                    if code and time.time() - last_report > 2:
                        last_report = time.time()
                        self._update(code, stage=f'下載 AI 模型 {received * 100 // pack["size"]}%（{received >> 20}/{pack["size"] >> 20} MB）')
            os.replace(part, archive)
        digest = hashlib.sha256()
        with open(archive, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                digest.update(chunk)
        if digest.hexdigest() != pack['sha256']:
            os.remove(archive)
            raise SubtitleError('AI 模型檔驗證失敗，已刪除，請稍後重試。')
        staging = root + '.extract'
        shutil.rmtree(staging, ignore_errors=True)
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                target = os.path.abspath(os.path.join(staging, member.filename))
                if not target.startswith(os.path.abspath(staging) + os.sep):
                    raise SubtitleError('AI 模型壓縮檔路徑不安全。')
            bundle.extractall(staging)
        shutil.rmtree(root, ignore_errors=True)
        os.replace(staging, root)
        os.remove(archive)
        return root

    # ----- pipeline ----------------------------------------------------
    def _clean_other_work(self, code):
        """Keep the temporary audio of the video being made only, so leftovers of interrupted or
        failed videos never pile up (a 2-hour video needs about 450 MB while it is processed)."""
        root = os.path.join(self.subtitle_dir, '_work')
        keep = os.path.basename(self._work_dir(code))
        try:
            names = os.listdir(root)
        except OSError:
            return
        for name in names:
            if name != keep:
                shutil.rmtree(os.path.join(root, name), ignore_errors=True)

    def _work_dir(self, code):
        return os.path.join(self.subtitle_dir, '_work', re.sub(r'[^A-Za-z0-9_.-]', '_', code))

    def _process(self, code, url):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise SubtitleError('找不到 ffmpeg，請先安裝 ffmpeg 並加入 PATH。')
        paths = self.paths(code)
        # The work folder survives a restart: finished audio pieces are reused, so closing JApp
        # in the middle of a long video does not start the download over.
        work = self._work_dir(code)
        os.makedirs(work, exist_ok=True)
        asr_root = self.ensure_pack('asr', code)
        self._check(code)
        if not os.path.isfile(paths['ja']):
            # Only a fully joined download gets this name (1.4.4 and older left a partial audio.wav).
            audio = os.path.join(work, 'audio-complete.wav')
            if not os.path.isfile(audio):
                self._extract_audio(code, ffmpeg, url, audio)
            self._update(code, stage='辨識日語', progress=40)
            islands = os.path.join(work, 'islands')
            shutil.rmtree(islands, ignore_errors=True)
            os.makedirs(islands)
            cues = self._recognize(code, asr_root, audio, islands)
            if not cues:
                raise SubtitleError('沒有辨識到日語語音。')
            write_srt(paths['ja'], cues)
        if self.settings.get('chinese') and not os.path.isfile(paths['zh-TW']):
            translation_root = self.ensure_pack('translation', code)
            cues = read_srt(paths['ja'])
            self._update(code, stage='翻譯繁中', progress=85)
            texts = self._translate(code, translation_root, [text for _, _, text in cues])
            write_srt(paths['zh-TW'], [(start, end, text or source) for (start, end, source), text in zip(cues, texts)])
        shutil.rmtree(work, ignore_errors=True)

    def _ffmpeg_input(self, ffmpeg, media_url, headers):
        header_text = ''.join(f'{key}: {value}\r\n' for key, value in (headers or {}).items() if key.lower() != 'user-agent')
        command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
                   '-user_agent', (headers or {}).get('User-Agent') or 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36']
        if header_text:
            command += ['-headers', header_text]
        # 123av-style CDNs disguise HLS segments with non-media extensions (.css, .jpg).
        # -reconnect* flags make ffmpeg hang on these HLS streams; rely on rw_timeout instead.
        return command + ['-rw_timeout', '30000000', '-extension_picky', '0']

    def _probe_duration(self, ffmpeg, media_url, headers):
        ffprobe = shutil.which('ffprobe') or os.path.join(os.path.dirname(ffmpeg), 'ffprobe.exe')
        if not os.path.isfile(ffprobe):
            return 0.0
        command = [part for part in self._ffmpeg_input(ffprobe, media_url, headers) if part != '-y']
        command += ['-show_entries', 'format=duration', '-of', 'csv=p=0', media_url]
        try:
            result = subprocess.run(command, capture_output=True, timeout=60, creationflags=NO_WINDOW)
            return float(result.stdout.decode('ascii', errors='ignore').strip() or 0)
        except (subprocess.SubprocessError, ValueError, OSError):
            return 0.0

    def _extract_audio(self, code, ffmpeg, url, target, limit_seconds=None):
        """Download the audio as 16 kHz mono WAV. With a known length the video is fetched as
        ten-minute pieces by four ffmpeg processes at once (about four times faster than one
        stream); finished pieces are kept so an interrupted download resumes."""
        self._update(code, stage='取得影片串流', progress=2)
        try:
            media_url, headers = self.resolve_stream(url)
        except Exception as error:
            raise SubtitleError(f'無法取得影片串流：{error}') from error
        work = os.path.dirname(target)
        duration = 0.0 if limit_seconds else self._probe_duration(ffmpeg, media_url, headers)
        if duration > AUDIO_PIECE_SECONDS * 1.5:
            pieces = [(index * AUDIO_PIECE_SECONDS, min(AUDIO_PIECE_SECONDS, duration - index * AUDIO_PIECE_SECONDS))
                      for index in range(int(-(-duration // AUDIO_PIECE_SECONDS)))]
        else:
            pieces = [(0, limit_seconds or 0)]
        names = [os.path.join(work, f'piece-{index:03d}.wav') for index in range(len(pieces))]
        pending = [index for index, name in enumerate(names) if not os.path.isfile(name)]
        errors = {}
        running = {}
        attempts = {}
        try:
            while pending or running:
                self._check(code)
                while pending and len(running) < AUDIO_WORKERS:
                    index = pending.pop(0)
                    start, length = pieces[index]
                    part = names[index] + '.part.wav'
                    command = self._ffmpeg_input(ffmpeg, media_url, headers)
                    if start:
                        command += ['-ss', str(start)]
                    command += ['-i', media_url]
                    if length:
                        command += ['-t', str(length)]
                    command += ['-vn', '-ac', '1', '-ar', str(SAMPLE_RATE), '-c:a', 'pcm_s16le', part]
                    attempts[index] = attempts.get(index, 0) + 1
                    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                    LIVE_PROCESSES.add(process)
                    running[index] = (process, part)
                time.sleep(1)
                for index, (process, part) in list(running.items()):
                    if process.poll() is None:
                        continue
                    del running[index]
                    LIVE_PROCESSES.discard(process)
                    error = (process.stderr.read() or b'').decode('utf-8', errors='ignore').strip()[-300:]
                    expected = pieces[index][1]
                    size = os.path.getsize(part) if os.path.exists(part) else 0
                    complete = process.returncode == 0 and size > SAMPLE_RATE * 2 and (
                        not expected or size >= (expected - 5) * SAMPLE_RATE * 2)
                    if complete:
                        os.replace(part, names[index])
                    elif attempts[index] < 3:
                        pending.append(index)
                    else:
                        errors[index] = error or f'結束碼 {process.returncode}'
                done = sum(os.path.isfile(name) for name in names)
                fetched = sum(os.path.getsize(part) for _, part in running.values() if os.path.exists(part))
                minutes = (sum(os.path.getsize(name) for name in names if os.path.isfile(name)) + fetched) / (SAMPLE_RATE * 2 * 60)
                total = f' / {duration / 60:.0f}' if duration else ''
                self._update(code, stage=f'取得音訊 {minutes:.0f}{total} 分鐘', progress=min(40, 2 + int(38 * done / len(names))) if len(names) > 1 else min(40, 2 + int(minutes / 3)))
                if errors:
                    break
        finally:
            for process, part in running.values():
                if process.poll() is None:
                    process.kill()
                LIVE_PROCESSES.discard(process)
        if errors:
            raise SubtitleError(f'無法取得影片音訊：{next(iter(errors.values()))}')
        # Join the pieces into one WAV.
        temp = target + '.part'
        with wave.open(temp, 'wb') as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(SAMPLE_RATE)
            for name in names:
                with wave.open(name, 'rb') as piece:
                    output.writeframes(piece.readframes(piece.getnframes()))
        if os.path.getsize(temp) < SAMPLE_RATE * 2:
            os.remove(temp)
            raise SubtitleError('無法取得影片音訊：下載到的音訊是空的')
        os.replace(temp, target)
        for name in names:
            os.remove(name)

    def _recognize(self, code, asr_root, audio, work):
        import numpy as np
        with wave.open(audio, 'rb') as handle:
            samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
        windows = speech_windows(samples)
        if not windows:
            return []
        names = []
        for index, (begin, end) in enumerate(windows):
            name = f'island-{index:05d}.wav'
            with wave.open(os.path.join(work, name), 'wb') as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(SAMPLE_RATE)
                handle.writeframes(samples[int(begin * SAMPLE_RATE):int(end * SAMPLE_RATE)].tobytes())
            names.append(name)
        model = os.path.join(asr_root, 'model')
        runtime = os.path.join(asr_root, 'runtime', 'sherpa-onnx-offline.exe')
        # Several recognizer processes run side by side on machines with many cores.
        cpus = os.cpu_count() or 4
        workers = max(1, min(3, cpus // 8))
        threads = max(1, min(8, (cpus - 1) // workers))
        base = [runtime, f'--tokens={os.path.join(model, "tokens.txt")}',
                f'--encoder={os.path.join(model, "encoder-epoch-99-avg-1.int8.onnx")}',
                f'--decoder={os.path.join(model, "decoder-epoch-99-avg-1.onnx")}',
                f'--joiner={os.path.join(model, "joiner-epoch-99-avg-1.int8.onnx")}',
                f'--num-threads={threads}', '--decoding-method=greedy_search', '--provider=cpu',
                '--debug=false', f'--sample-rate={SAMPLE_RATE}', '--feat-dim=80', '--dither=0']
        cues = []
        skipped = 0
        last_error = ''

        def run_batch(batch):
            result = subprocess.run(base + batch, cwd=work, capture_output=True, timeout=1800,
                                    creationflags=NO_WINDOW)
            lines = [line for line in result.stdout.decode('utf-8', errors='ignore').splitlines() if line.strip().startswith('{')]
            if result.returncode != 0 or len(lines) != len(batch):
                tail = result.stderr.decode('utf-8', errors='ignore').strip().splitlines()[-1:] or [f'結束碼 {result.returncode}']
                return None, tail[0][:200]
            return [json.loads(line) for line in lines], ''

        def run_window_batch(start):
            nonlocal skipped, last_error
            self._check(code)
            batch = names[start:start + ASR_BATCH]
            payloads, error = run_batch(batch)
            if payloads is None:
                # One bad window must not fail the whole video: redo this batch one window at a time.
                payloads = []
                for name in batch:
                    self._check(code)
                    single, error = run_batch([name])
                    if single is None:
                        skipped += 1
                        last_error = error
                        payloads.append({})
                    else:
                        payloads.append(single[0])
            return start, payloads

        from concurrent.futures import ThreadPoolExecutor, as_completed
        finished = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = [pool.submit(run_window_batch, start) for start in range(0, len(names), ASR_BATCH)]
            try:
                for job in as_completed(jobs):
                    start, payloads = job.result()
                    for offset_index, payload in enumerate(payloads):
                        cues.extend(cues_from_tokens(windows[start + offset_index][0], payload))
                    finished += len(payloads)
                    self._update(code, stage=f'辨識日語 {finished}/{len(names)}', progress=40 + int(finished * 45 / len(names)))
            except BaseException:
                for job in jobs:
                    job.cancel()
                raise
        if skipped and skipped >= len(names):
            raise SubtitleError(f'語音辨識程式執行失敗：{last_error}')
        return tidy_cues(cues)

    def _translate(self, code, root, texts):
        try:
            import ctranslate2
            import sentencepiece
            from opencc import OpenCC
        except ImportError as error:
            raise SubtitleError(f'缺少翻譯元件：{error.name}') from error
        threads = max(1, min(8, (os.cpu_count() or 4) - 1))

        def run(model_dir, items, target_token=None, vocabulary=None):
            source = sentencepiece.SentencePieceProcessor(model_file=os.path.join(model_dir, 'source.spm'))
            target = sentencepiece.SentencePieceProcessor(model_file=os.path.join(model_dir, 'target.spm'))
            translator = ctranslate2.Translator(model_dir, device='cpu', compute_type='int8',
                                                inter_threads=1, intra_threads=threads)
            output = []
            for start in range(0, len(items), 16):
                self._check(code)
                batch = []
                for text in items[start:start + 16]:
                    tokens = source.encode(text, out_type=str)
                    if vocabulary is not None:
                        tokens = [token if token in vocabulary else '<unk>' for token in tokens]
                    if target_token:
                        tokens.insert(0, target_token)
                    batch.append(tokens + ['</s>'])
                results = translator.translate_batch(batch, beam_size=4, max_batch_size=16,
                                                     batch_type='examples', max_decoding_length=160)
                for item in results:
                    tokens = [token for token in item.hypotheses[0]
                              if token not in ('<s>', '</s>', '<pad>') and not re.fullmatch(r'>>[^<>]+<<', token)]
                    output.append(target.decode(tokens).strip())
            return output

        unique = list(dict.fromkeys(texts))
        ja_en = os.path.join(root, 'models', 'fugumt-ja-en-int8')
        with open(os.path.join(ja_en, 'vocab.json'), 'r', encoding='utf-8') as handle:
            vocabulary = frozenset(json.load(handle))
        english = run(ja_en, unique, vocabulary=vocabulary)
        self._update(code, stage='翻譯繁中', progress=92)
        chinese = run(os.path.join(root, 'models', 'opus-mt-en-zh-int8'), english, target_token='>>cmn_Hant<<')
        converter = OpenCC('s2twp')
        mapping = {source: converter.convert(text) for source, text in zip(unique, chinese)}
        return [mapping.get(text, '') for text in texts]
