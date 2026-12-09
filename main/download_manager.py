import gc
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid

from scrapers.media_sites import identify, page_id, resolve_media
from utils.search_results import source_urls

try:
    import yt_dlp
except ImportError:
    yt_dlp = None


class DownloadManager:
    def __init__(self, data_dir, media_proxy=None):
        self.data_dir = os.path.abspath(data_dir)
        self.download_dir = os.path.join(self.data_dir, 'Downloads')
        self.state_path = os.path.join(self.data_dir, 'DownloadQueue.json')
        self.lock = threading.RLock()
        self.media_proxy = media_proxy
        self.settings_path = os.path.join(self.data_dir, 'DownloadSettings.json')
        self.settings = self._load_settings()
        self.slot_condition = threading.Condition(self.lock)
        self.active_downloads = set()
        self.jobs = self._load_jobs()
        os.makedirs(self.download_dir, exist_ok=True)

    # Per-site HLS fragment workers (UAV-style caps: MissAV is strict, others tolerate more).
    FRAGMENT_WORKERS = {'missav': 4, 'supjav': 4, 'hanime1': 4, 'jable': 6, 'fs1.app': 6, '123av': 6}
    DEFAULT_SETTINGS = {'max_concurrent': 2, 'rate_limit_mb': 0.0, 'fragment_workers': 0}

    def _load_settings(self):
        settings = dict(self.DEFAULT_SETTINGS)
        try:
            with open(self.settings_path, 'r', encoding='utf-8') as handle:
                stored = json.load(handle)
            if isinstance(stored, dict):
                settings.update({key: stored[key] for key in settings if key in stored})
        except (OSError, ValueError):
            pass
        return self._normalize_settings(settings)

    @staticmethod
    def _normalize_settings(settings):
        def number(value, default, low, high, cast):
            try:
                return min(high, max(low, cast(value)))
            except (TypeError, ValueError):
                return default
        return {
            'max_concurrent': number(settings.get('max_concurrent'), 2, 1, 8, int),
            'rate_limit_mb': round(number(settings.get('rate_limit_mb'), 0.0, 0.0, 10000.0, float), 2),
            'fragment_workers': number(settings.get('fragment_workers'), 0, 0, 16, int),
        }

    def get_settings(self):
        with self.lock:
            return dict(self.settings)

    def update_settings(self, changes):
        with self.lock:
            merged = dict(self.settings)
            if isinstance(changes, dict):
                merged.update({key: changes[key] for key in merged if key in changes})
            self.settings = self._normalize_settings(merged)
            try:
                os.makedirs(self.data_dir, exist_ok=True)
                temp_path = self.settings_path + '.tmp'
                with open(temp_path, 'w', encoding='utf-8') as handle:
                    json.dump(self.settings, handle, ensure_ascii=False, indent=2)
                os.replace(temp_path, self.settings_path)
            except OSError as error:
                print(f'Download settings save failed: {error}')
            self.slot_condition.notify_all()
            return dict(self.settings)

    def _fragment_workers(self, url):
        configured = self.settings.get('fragment_workers') or 0
        host = (urllib.parse.urlsplit(url or '').hostname or '').lower()
        site_cap = next((value for key, value in self.FRAGMENT_WORKERS.items() if key in host), 4)
        return min(configured, site_cap) if configured else site_cap

    def _rate_limit_bytes(self):
        limit = float(self.settings.get('rate_limit_mb') or 0)
        if limit <= 0:
            return None
        # One shared budget split across the downloads that are running now.
        share = max(1, len(self.active_downloads))
        return max(10 * 1024, int(limit * 1024 * 1024 / share))

    def _acquire_slot(self, job_id):
        with self.slot_condition:
            while True:
                job = next((item for item in self.jobs if item['id'] == job_id), None)
                if not job or job.get('cancel_requested'):
                    return False
                if len(self.active_downloads) < self.settings['max_concurrent']:
                    self.active_downloads.add(job_id)
                    if job.get('status') == 'queued':
                        job['status'] = 'downloading'
                        self._persist()
                    return True
                if job.get('status') != 'queued':
                    job['status'] = 'queued'
                    self._persist()
                self.slot_condition.wait(timeout=2)

    def _release_slot(self, job_id):
        with self.slot_condition:
            self.active_downloads.discard(job_id)
            self.slot_condition.notify_all()

    def _load_jobs(self):
        try:
            with open(self.state_path, 'r', encoding='utf-8') as state_file:
                jobs = json.load(state_file)
            if not isinstance(jobs, list):
                return []
            for job in jobs:
                if job.get('status') in ('probing', 'queued', 'downloading', 'finalizing'):
                    job['status'] = 'interrupted'
                    job['error'] = '程式關閉時工作中斷，可重新開始下載。'
            return jobs
        except (OSError, ValueError):
            return []

    def _persist(self):
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            temp_path = self.state_path + '.tmp'
            with open(temp_path, 'w', encoding='utf-8') as state_file:
                json.dump(self.jobs, state_file, ensure_ascii=False, indent=2)
            os.replace(temp_path, self.state_path)
        except OSError as error:
            print(f'Download queue save failed: {error}')

    def _update(self, job_id, persist=True, **changes):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return None
            job.update(changes)
            snapshot = dict(job)
            if persist:
                self._persist()
            return snapshot

    def get_downloads(self):
        with self.lock:
            jobs = [dict(job) for job in reversed(self.jobs)]
        for job in jobs:
            path = job.get('file_path') or ''
            job['file_exists'] = bool(path and os.path.isfile(path))
        return jobs

    def get_completed_file(self, job_id):
        with self.lock:
            job = next((dict(item) for item in self.jobs if item['id'] == job_id), None)
        if not job or job.get('status') != 'completed' or not job.get('file_path'):
            return {'success': False, 'error': '找不到已完成的影片檔案。'}
        path = os.path.realpath(job['file_path'])
        try:
            if os.path.commonpath((self.download_dir, path)) != self.download_dir or not os.path.isfile(path):
                return {'success': False, 'error': '下載檔案不存在或不在下載資料夾內。'}
        except ValueError:
            return {'success': False, 'error': '下載檔案路徑無效。'}
        return {'success': True, 'file_path': path, 'code': job.get('code', ''), 'title': job.get('title', '')}

    def queue_download(self, video):
        video = video if isinstance(video, dict) else {}
        url = str(video.get('url') or '').strip()
        code = str(video.get('code') or '').strip().upper()
        if not url:
            return {'success': False, 'error': '影片沒有可用來源網址。'}

        job = {
            'id': uuid.uuid4().hex,
            'code': code or '未知番號',
            'title': str(video.get('title') or video.get('japanese_title') or code or '影片'),
            'actress': str(video.get('actress') or '').strip(),
            'release_date': self._normalize_date(video.get('release_date') or video.get('date') or video.get('upload_date')),
            'filename_title': str(video.get('japanese_title') or video.get('series_title') or video.get('title') or '').strip(),
            'url': url,
            'source_urls': source_urls(video),
            'status': 'probing',
            'progress': 0,
            'downloaded_bytes': 0,
            'total_bytes': 0,
            'speed': 0,
            'eta': None,
            'formats': [],
            'selected_format': '',
            'file_path': '',
            'error': '',
            'cancel_requested': False,
            'updated_at': time.time(),
        }
        with self.lock:
            self.jobs.append(job)
            self._persist()
            if not os.path.exists(self.state_path):
                self.jobs.pop()
                return {'success': False, 'error': '無法保存下載佇列，請檢查程式資料夾是否可寫入。'}
        threading.Thread(target=self._probe_job, args=(job['id'],), daemon=True).start()
        return {'success': True, 'id': job['id']}

    @staticmethod
    def _normalize_date(value):
        match = re.search(r'(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})', str(value or ''))
        if not match:
            return ''
        return f'{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}'

    @staticmethod
    def _safe_filename_part(value):
        value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value or '').strip())
        return re.sub(r'\s+', ' ', value).strip(' ._')

    @classmethod
    def _build_filename_stem(cls, job):
        values = [
            job.get('code'),
            job.get('actress'),
            cls._normalize_date(job.get('release_date')),
            job.get('filename_title'),
        ]
        parts = [cls._safe_filename_part(value) for value in values]
        parts = [part for part in parts if part and part != '未知']
        stem = '_'.join(parts) or cls._safe_filename_part(job.get('code')) or 'video'
        return stem[:220].rstrip(' ._')

    @staticmethod
    def _retry_sleep(attempt):
        return min(2 ** max(0, int(attempt)), 8)

    @staticmethod
    def _is_dns_resolution_error(error):
        message = str(error).lower()
        return any(text in message for text in (
            'failed to resolve',
            'getaddrinfo failed',
            'name or service not known',
            'temporary failure in name resolution',
        ))

    def _resolve_source(self, url):
        if '123av.com' not in urllib.parse.urlsplit(url).netloc.lower():
            return url, {}

        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
            'Referer': 'https://123av.com/',
        }
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=15) as response:
            page_html = response.read().decode('utf-8', errors='ignore')
        episode_match = re.search(r"player\(JSON\.parse\('(.*?)'\)", page_html)
        if not episode_match:
            raise RuntimeError('123AV 頁面未提供可解析的 embed 資訊。')

        raw_json = episode_match.group(1).replace(r'\/', '/').replace(r'\\/', '/')
        episodes = json.loads(raw_json.encode('utf-8').decode('unicode_escape'))
        embed_url = str(episodes[0].get('url') or '').replace('\\/', '/') if episodes else ''
        embed_parts = urllib.parse.urlsplit(embed_url)
        id_match = re.search(r'/e/([a-zA-Z0-9_]+)', embed_parts.path)
        if not embed_url or not id_match:
            raise RuntimeError('123AV embed 網址格式無法辨識。')

        query = [(key, value) for key, value in urllib.parse.parse_qsl(embed_parts.query, keep_blank_values=True) if key != 'id']
        query.append(('id', id_match.group(1)))
        stream_url = urllib.parse.urlunsplit((
            embed_parts.scheme,
            embed_parts.netloc,
            '/stream',
            urllib.parse.urlencode(query),
            '',
        ))
        origin = urllib.parse.urlunsplit((embed_parts.scheme, embed_parts.netloc, '', '', ''))
        stream_request = urllib.request.Request(stream_url, headers={
            'User-Agent': headers['User-Agent'],
            'Referer': embed_url,
            'Origin': origin,
        })
        with urllib.request.urlopen(stream_request, timeout=15) as response:
            stream_data = json.loads(response.read().decode('utf-8'))
        media_url = stream_data.get('media', {}).get('stream')
        if not media_url:
            raise RuntimeError('123AV 沒有回傳可下載的影片串流。')
        return media_url, {'Referer': embed_url, 'Origin': origin}

    def _extract_info(self, source_url, options, download=False):
        source_is_123av = '123av.com' in urllib.parse.urlsplit(source_url).netloc.lower()
        source_attempts = 3
        for attempt in range(source_attempts):
            try:
                media_url, headers = self._resolve_source(source_url)
                attempt_options = dict(options)
                attempt_options['http_headers'] = headers
                with yt_dlp.YoutubeDL(attempt_options) as downloader:
                    info = downloader.extract_info(media_url, download=download)
                    files = info.get('requested_downloads') or []
                    final_path = files[0].get('filepath') if files else None
                    file_path = (final_path or info.get('filepath') or downloader.prepare_filename(info)) if download else ''
                return info, file_path
            except Exception as error:
                if not self._is_dns_resolution_error(error):
                    raise
                if attempt + 1 >= source_attempts:
                    if source_is_123av:
                        message = f'123AV 串流主機 DNS 無法解析；已重新取得串流網址 {source_attempts} 次仍失敗。'
                    else:
                        message = f'影片主機 DNS 無法解析；已重試 {source_attempts} 次仍失敗。'
                    raise RuntimeError(f'{message}請檢查網路 DNS 或稍後重試。原因：{error}') from error
                time.sleep(self._retry_sleep(attempt))

    @staticmethod
    def _format_bytes(size):
        if not size:
            return ''
        size = float(size)
        for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
            if size < 1024 or unit == 'TB':
                return f'{size:.1f} {unit}'
            size /= 1024

    def _media_options(self, page, options):
        site = identify(page)
        if not site or not page_id(site, page):
            yield page, None, options
            return
        for media in resolve_media(page):
            media_url = media.url
            transfer_options = dict(options)
            if self.media_proxy:
                media_url = self.media_proxy(media)
            elif not media.cdn_headers:
                transfer_options['http_headers'] = media.headers
            else:
                continue
            if media.kind == 'hls':
                transfer_options['force_generic_extractor'] = True
            yield media_url, media, transfer_options

    @staticmethod
    def _format_choices(info, media):
        raw_formats = info.get('formats') or [info]
        ffmpeg = shutil.which('ffmpeg')
        audio = [row for row in raw_formats if row.get('vcodec') == 'none'
                 and row.get('acodec') not in (None, 'none') and row.get('format_id')]
        audio.sort(key=lambda row: (row.get('ext') == 'm4a', row.get('abr') or 0), reverse=True)
        for row in raw_formats:
            format_id = row.get('format_id')
            if not format_id or row.get('vcodec') == 'none' or row.get('has_drm'):
                continue
            audio_track = None
            if row.get('acodec') == 'none':
                if not ffmpeg or not audio:
                    continue
                audio_track = audio[0]
            height = row.get('height') or (media.height if media and media.kind == 'mp4' else 0)
            if not height and media and str(row.get('url', '')).startswith('http://127.0.0.1:'):
                _, height = DownloadManager._probe_dimensions(row['url'], timeout=12)
            size = row.get('filesize') or row.get('filesize_approx') or 0
            if audio_track:
                format_id = f"{format_id}+{audio_track['format_id']}"
                size += audio_track.get('filesize') or audio_track.get('filesize_approx') or 0
            yield {
                'format_id': str(format_id),
                'resolution': f'{height}p' if height else '來源未標示畫質',
                'ext': 'mp4' if audio_track else str(row.get('ext') or 'mp4'),
                'size': int(size),
                'size_text': DownloadManager._format_bytes(size) or '串流估算不可用',
                'has_audio': bool(audio_track or row.get('acodec') not in (None, 'none')),
                'height': height,
            }

    def _enumerate_media(self, pages, options, on_error):
        for page in pages:
            try:
                for url, media, transfer_options in self._media_options(page, options):
                    try:
                        probe = {**transfer_options, 'skip_download': True}
                        if media:
                            with yt_dlp.YoutubeDL(probe) as downloader:
                                info = downloader.extract_info(url, download=False)
                        else:
                            info, _ = self._extract_info(url, probe)
                        yield page, url, media, transfer_options, list(self._format_choices(info, media))
                    except Exception as error:
                        on_error(error)
            except Exception as error:
                on_error(error)

    def _probe_job(self, job_id):
        with self.lock:
            job = next((dict(item) for item in self.jobs if item['id'] == job_id), None)
        if not job:
            return
        try:
            if yt_dlp is None:
                raise RuntimeError('缺少 yt-dlp，請重新執行 JApp 打包腳本以安裝下載元件。')
            options = {
                'quiet': True, 'no_warnings': True, 'noplaylist': True, 'cachedir': False,
                'socket_timeout': 10, 'retries': 1, 'fragment_retries': 1, 'extractor_retries': 1,
            }
            formats = {}
            errors = []
            for _, _, _, _, choices in self._enumerate_media(source_urls(job), options, lambda error: errors.append(str(error))):
                for item in choices:
                    height = item['height']
                    key = f'height-{height}' if height else 'height-unknown'
                    current = formats.get(key)
                    if current is None or (item['has_audio'], item['size']) > (current['has_audio'], current['size']):
                        formats[key] = {**item, 'format_id': key}
            formats = sorted(formats.values(), key=lambda item: (item['height'], item['size']), reverse=True)
            if not formats:
                if errors and all('403' in error for error in errors):
                    raise RuntimeError('所有已探測來源都拒絕存取（HTTP 403）。')
                raise RuntimeError('目前找不到可下載的影片來源。')
            with self.lock:
                current = next((item for item in self.jobs if item['id'] == job_id), None)
                if current and current.get('cancel_requested'):
                    self._update(job_id, status='cancelled', error='已取消下載。')
                    return
                if current:
                    self._update(job_id, status='ready', formats=formats,
                                 selected_format=formats[0]['format_id'],
                                 total_bytes=formats[0]['size'], error='')
        except Exception as error:
            with self.lock:
                current = next((item for item in self.jobs if item['id'] == job_id), None)
                cancelled = bool(current and current.get('cancel_requested'))
            if cancelled:
                self._update(job_id, status='cancelled', error='已取消下載。')
            else:
                self._update(job_id, status='error', error=str(error)[:500])

    def start_download(self, job_id, format_id=''):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return {'success': False, 'error': '找不到下載項目。'}
            if job['status'] in ('downloading', 'queued'):
                return {'success': False, 'error': '此影片已在下載佇列中。'}
            available = {item['format_id'] for item in job.get('formats', [])}
            chosen = str(format_id or job.get('selected_format') or 'best')
            if available and chosen not in available:
                return {'success': False, 'error': '所選影片規格已不存在，請重新取得規格。'}
            job.update(status='downloading', selected_format=chosen, progress=0, error='', cancel_requested=False)
            self._persist()
        threading.Thread(target=self._download_job, args=(job_id,), daemon=True).start()
        return {'success': True}

    def retry_download(self, job_id):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return {'success': False, 'error': '找不到下載項目。'}
            if job['status'] in ('probing', 'queued', 'downloading', 'finalizing'):
                return {'success': False, 'error': '此項目仍在處理中。'}
            job.update(status='probing', progress=0, downloaded_bytes=0, error='', cancel_requested=False)
            self._persist()
        threading.Thread(target=self._probe_job, args=(job_id,), daemon=True).start()
        return {'success': True}

    def _download_job(self, job_id):
        if not self._acquire_slot(job_id):
            self._update(job_id, status='cancelled', error='已取消下載。')
            return
        try:
            self._download_job_inner(job_id)
        finally:
            self._release_slot(job_id)

    def _download_job_inner(self, job_id):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return
            source_url = job['url']
            format_id = job.get('selected_format') or 'best'
            filename_stem = self._build_filename_stem(job)
        try:
            last_saved = 0.0

            def progress_hook(data):
                nonlocal last_saved
                with self.lock:
                    current = next((item for item in self.jobs if item['id'] == job_id), None)
                    if not current:
                        return
                    if current.get('cancel_requested'):
                        raise yt_dlp.utils.DownloadError('Download cancelled by user')
                if data.get('status') == 'finished':
                    self._update(job_id, status='finalizing', progress=99, persist=True)
                    return
                if data.get('status') != 'downloading':
                    return
                total = data.get('total_bytes') or data.get('total_bytes_estimate') or 0
                downloaded = data.get('downloaded_bytes') or 0
                progress = int(downloaded * 100 / total) if total else 0
                now = time.monotonic()
                self._update(
                    job_id,
                    persist=(now - last_saved >= 2 or progress >= 100),
                    progress=min(progress, 99),
                    downloaded_bytes=downloaded,
                    total_bytes=total,
                    speed=data.get('speed') or 0,
                    eta=data.get('eta'),
                )
                if now - last_saved >= 2:
                    last_saved = now

            options = {
                'quiet': True,
                'no_warnings': True,
                'noplaylist': True,
                'cachedir': False,
                'socket_timeout': 45,
                'retries': 8,
                'fragment_retries': 10,
                'extractor_retries': 5,
                'retry_sleep_functions': {
                    'http': self._retry_sleep,
                    'fragment': self._retry_sleep,
                    'extractor': self._retry_sleep,
                },
                'format': format_id,
                'continuedl': True,
                'concurrent_fragment_downloads': self._fragment_workers(source_url),
                'windowsfilenames': True,
                'outtmpl': os.path.join(self.download_dir, f'{filename_stem}.%(ext)s'),
                'progress_hooks': [progress_hook],
            }
            with self.lock:
                rate_limit = self._rate_limit_bytes()
            if rate_limit:
                options['ratelimit'] = rate_limit
            selected = next((row for row in job.get('formats', []) if row['format_id'] == format_id), {})
            self._check_cancelled(job_id)
            if format_id.startswith('height-'):
                self._download_by_quality(job_id, job, selected, options, filename_stem)
                return
            _, file_path = self._extract_info(source_url, options, download=True)
            if not file_path or not os.path.isfile(file_path) or not os.path.getsize(file_path):
                raise RuntimeError('下載結束後找不到有效的影片檔案。')
            with self.lock:
                current = next((item for item in self.jobs if item['id'] == job_id), None)
                if current and current.get('cancel_requested'):
                    self._update(job_id, status='cancelled', error='已取消下載。')
                elif current:
                    self._update(job_id, status='completed', progress=100, file_path=file_path,
                                 total_bytes=os.path.getsize(file_path), error='')
        except Exception as error:
            with self.lock:
                current = next((item for item in self.jobs if item['id'] == job_id), None)
                cancelled = bool(current and current.get('cancel_requested'))
            if cancelled:
                self._update(job_id, status='cancelled', error='已取消下載。')
            else:
                self._update(job_id, status='error', error=str(error)[:500])

    def _check_cancelled(self, job_id):
        with self.lock:
            current = next((item for item in self.jobs if item['id'] == job_id), None)
            if not current or current.get('cancel_requested'):
                raise RuntimeError('已取消下載。')

    @staticmethod
    def _probe_dimensions(path, timeout):
        ffprobe = shutil.which('ffprobe')
        if not ffprobe:
            return 0, 0
        try:
            result = subprocess.run(
                [ffprobe, '-v', 'error', '-analyzeduration', '3000000', '-probesize', '524288',
                 '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
                 '-of', 'csv=p=0:s=x', str(path)],
                capture_output=True, text=True, timeout=timeout,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            match = re.search(r'^(\d+)x(\d+)', result.stdout, re.M)
            if result.returncode == 0 and match:
                return int(match[1]), int(match[2])
        except (OSError, subprocess.TimeoutExpired):
            pass
        return 0, 0

    @staticmethod
    def _verify_height(path, expected_height):
        if not expected_height or not shutil.which('ffprobe'):
            return
        width, height = DownloadManager._probe_dimensions(path, timeout=30)
        if not height:
            raise RuntimeError('下載完成的檔案無法驗證影音畫質。')
        if height < expected_height or (expected_height == 1080 and (width < 1080 or max(width, height) < 1920)):
            raise RuntimeError(f'下載成品未達所選的 {expected_height}p。')

    def _download_by_quality(self, job_id, job, selected, options, filename_stem):
        expected = selected.get('height', 0)
        errors = []
        probe = {**options, 'retries': 1, 'extractor_retries': 1, 'socket_timeout': 10}
        probe.pop('format', None)
        probe.pop('progress_hooks', None)
        for _, url, media, transfer, choices in self._enumerate_media(source_urls(job), probe, lambda error: errors.append(str(error))):
            self._check_cancelled(job_id)
            eligible = [item for item in choices if item['height'] == expected]
            eligible.sort(key=lambda item: (item['has_audio'], item['size']), reverse=True)
            for item in eligible:
                # Each source writes to its own temporary directory so HLS
                # fragments from different mirrors cannot enter the same file.
                staging = None
                try:
                    with tempfile.TemporaryDirectory(prefix='.japp-download-', dir=self.download_dir,
                                                     ignore_cleanup_errors=True) as staging:
                        settings = {**options, **transfer, 'format': item['format_id'],
                                    'retries': options['retries'], 'extractor_retries': options['extractor_retries'],
                                    'socket_timeout': options['socket_timeout'],
                                    'progress_hooks': options['progress_hooks'],
                                    'outtmpl': os.path.join(staging, 'media.%(ext)s'),
                                    'skip_unavailable_fragments': False,
                                    'concurrent_fragment_downloads': 2,
                                    'merge_output_format': 'mp4'}
                        if media:
                            with yt_dlp.YoutubeDL(settings) as downloader:
                                info = downloader.extract_info(url, download=True)
                                files = info.get('requested_downloads') or []
                                file_path = (files[0].get('filepath') if files else None) or info.get('filepath') or downloader.prepare_filename(info)
                        else:
                            _, file_path = self._extract_info(url, settings, download=True)
                        if not file_path or not os.path.isfile(file_path) or not os.path.getsize(file_path):
                            raise RuntimeError('來源沒有產生完整的下載檔案。')
                        self._verify_height(file_path, expected)
                        ext = os.path.splitext(file_path)[1]
                        with self.lock:
                            self._check_cancelled(job_id)
                            final = os.path.join(self.download_dir, filename_stem + ext)
                            suffix = 2
                            while os.path.exists(final):
                                final = os.path.join(self.download_dir, f'{filename_stem} ({suffix}){ext}')
                                suffix += 1
                            os.replace(file_path, final)
                            self._update(job_id, status='completed', progress=100, file_path=final,
                                         total_bytes=os.path.getsize(final), error='')
                            return final
                except Exception as error:
                    self._check_cancelled(job_id)
                    if isinstance(error, OSError):
                        raise
                    errors.append(str(error))
                    self._update(job_id, status='downloading', progress=0, downloaded_bytes=0, speed=0, eta=None)
                finally:
                    if staging and os.path.isdir(staging):
                        # A failed native HLS transfer can keep its part stream
                        # alive in yt-dlp's exception traceback on Windows.
                        gc.collect()
                        shutil.rmtree(staging, ignore_errors=True)
        if expected:
            if any('403' in error for error in errors):
                raise RuntimeError(f'目前無法完成 {expected}p 下載，部分來源拒絕存取。')
            raise RuntimeError(f'目前無法完成 {expected}p 下載，已嘗試其他同畫質來源。')
        raise RuntimeError('目前無法從可用來源完成下載。')

    def cancel_download(self, job_id):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return {'success': False, 'error': '找不到下載項目。'}
            if job['status'] == 'downloading':
                job['cancel_requested'] = True
                self._persist()
                return {'success': True}
            if job['status'] in ('probing', 'queued'):
                job['cancel_requested'] = True
                self.slot_condition.notify_all()
            job.update(status='cancelled', error='已取消下載。')
            self._persist()
            return {'success': True}

    def remove_download(self, job_id):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return {'success': False, 'error': '找不到下載項目。'}
            if job['status'] in ('probing', 'downloading', 'finalizing'):
                return {'success': False, 'error': '工作進行中，請先取消。'}
            self.jobs.remove(job)
            self._persist()
        return {'success': True}

    def delete_download_file(self, job_id):
        with self.lock:
            job = next((item for item in self.jobs if item['id'] == job_id), None)
            if not job:
                return {'success': False, 'error': '找不到下載項目。'}
            if job['status'] in ('probing', 'downloading', 'finalizing'):
                return {'success': False, 'error': '工作進行中，請先取消下載。'}
            file_path = job.get('file_path') or ''
            if not file_path:
                return {'success': False, 'error': '此項目沒有可刪除的下載檔案。'}
            file_path = os.path.realpath(file_path)
            try:
                if os.path.commonpath((self.download_dir, file_path)) != self.download_dir:
                    return {'success': False, 'error': '檔案不在 JApp 下載資料夾內。'}
                if not os.path.isfile(file_path):
                    return {'success': False, 'error': '下載檔案已不存在。'}
                os.remove(file_path)
            except (OSError, ValueError) as error:
                return {'success': False, 'error': str(error)}
            job.update(status='file_deleted', file_path='', error='')
            self._persist()
        return {'success': True}

    def open_download_folder(self):
        os.makedirs(self.download_dir, exist_ok=True)
        try:
            os.startfile(self.download_dir)
            return {'success': True}
        except Exception as error:
            return {'success': False, 'error': str(error)}