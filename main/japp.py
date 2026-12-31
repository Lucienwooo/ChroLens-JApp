import os
import sys
import time

# Disable web security to allow cross-origin iframe DOM access for Range Replay feature
os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = ('--disable-web-security --disable-site-isolation-trials ' + os.environ.get('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', '')).strip()

import html as html_lib
import json
import webview
import urllib.request
import urllib.parse
import urllib3
import re
import concurrent.futures
import threading
import datetime
import base64
import queue
import mimetypes
import uuid
from webview.dom import DOMEventHandler

from constants import VERSION, AVWIKI_CACHE_FILE, AVWIKI_CACHE_LOCK, DEFAULT_USER_AGENT, JAVMIX_BASE_URL, JAVGURU_BASE_URL, AUTO_PLAY_SCRIPT
from utils.helpers import safe_print, find_free_port, normalize_search_query, is_valid_actress_name, clean_code, get_resource_path, get_data_path, add_cache_buster, parse_actress_from_title
from network.cache import AVWIKI_CACHE, load_metadata_cache, save_metadata_cache
from utils.actress_names import clean_actress_value, actress_search_terms, parse_performers, name_key
from network.http_client import fetch_html_content, check_url_alive, fetch_image_bytes, run_in_executor
from download_manager import DownloadManager
from network.media_proxy import player_html, register_media, serve_media
from network.player_volume import PLAYER_VOLUME_JS
from network.player_subtitles import PLAYER_SUBTITLES_JS
from network.media_preview import preview_target, serve_file as serve_preview_file
from scrapers.media_sites import ROOTS as PUBLIC_MEDIA_SITES, identify as identify_media_site
from scrapers.media_sites import page_id as media_page_id, resolve_media, search_site
from scrapers.media_sites import LISTINGS as MEDIA_LISTINGS, list_site as list_media_site, fetch_cover as fetch_media_cover
from subtitles import SubtitleManager, _kill_live_processes as kill_subtitle_processes
from download_library import DownloadLibrary, parse_filename

SUBTITLE_LABELS = {'zh-TW': '繁中 (AI)', 'ja': '日文 (AI)'}


def proxy_media_covers(rows):
    """hanime1 covers refuse foreign referers and huangguo covers are encrypted: serve both locally,
    and point both card previews at /media_preview."""
    for row in rows or []:
        site = row.get('platform')
        cover = row.get('img') or ''
        if site in ('hanime', 'huangguo') and cover.startswith('https://'):
            row['img'] = (f"http://127.0.0.1:{proxy_port}/media_cover?site={site}&u="
                          + urllib.parse.quote(cover, safe=''))
        if site in ('hanime', 'huangguo') and not row.get('preview') and str(row.get('url', '')).startswith('https://'):
            # Neither site publishes a preview clip; /media_preview builds one from the video itself.
            row['preview'] = (f"http://127.0.0.1:{proxy_port}/media_preview?u="
                              + urllib.parse.quote(row['url'], safe='')
                              + ('#t=40' if site == 'hanime' else ''))  # skip hanime1 intro logos
    return rows


def subtitle_tracks(code):
    manager = getattr(GLOBAL_API, 'subtitle_manager', None) if 'GLOBAL_API' in globals() else None
    if not manager or not code:
        return []
    ccode = clean_code(code).upper()
    return [(lang, SUBTITLE_LABELS[lang], f"/subtitle?code={urllib.parse.quote(ccode)}&lang={lang}")
            for lang in ('zh-TW', 'ja') if lang in manager.available_languages(ccode)]


def subtitle_tracks_html(code):
    tracks = subtitle_tracks(code)
    return ''.join(
        f'<track kind="subtitles" src="{html_lib.escape(src)}" srclang="{lang}" label="{html_lib.escape(label)}"{" default" if index == 0 else ""}>'
        for index, (lang, label, src) in enumerate(tracks))
from utils.search_results import catalog_has_next, merge_search_results, rank_search_results, source_urls
from scrapers.javguru import JavguruScraper
from scrapers.javmix import JavmixScraper
from scrapers.njav import NjavScraper
from scrapers.av123 import Av123Scraper
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

proxy_port = 0
GLOBAL_API = None
TKTUBE_EXTRACTS = {}
AVWIKI_FAILED = False
JAVBUS_FAILED = False
PROXY_POOL = urllib3.PoolManager(
    maxsize=100,
    block=False,
    headers={'Connection': 'keep-alive'},
    retries=urllib3.util.Retry(total=3, backoff_factor=0.2, status_forcelist=[500, 502, 503, 504])
)

EXCLUDE_ACTRESS_TERMS = {
    "中出", "巨乳", "美乳", "爆乳", "潮吹", "高清", "字幕", "破解", "流出", "合集", "下卷", "上卷", "精選",
    "中文字幕", "中文", "近親", "相姦", "亂倫", "強姦", "輪姦", "運動", "性感", "美女", "熟女", "人妻", 
    "主婦", "OL", "學生", "女僕", "教師", "醫生", "護士", "空姐", "痴漢", "野外", "溫泉", "旅館", "露出",
    "自慰", "潮吹", "噴水", "失禁", "榨汁", "乳交", "口交", "肛交", "內射", "高潮", "呻吟", "恍惚",
    "禁慾", "挑逗", "性愛", "進化", "拷貝", "複製", "修復", "洩露", "版本", "合演", "主演", "演出", "新人",
    "約會", "一日", "旅行", "溫泉", "旅館", "酒店", "飯店", "同居", "同床", "同房", "上司", "同事", "客戶",
    "老師", "學生", "同學", "班長", "會長", "校長", "護士", "醫生", "病人", "妹妹", "姐姐", "媽媽", "阿姨",
    "女演員", "女優", "小姐", "大嫂", "媳婦", "婆婆", "無碼", "破解", "字幕", "合集", "系列", "精選",
    "特輯", "推薦", "排行", "熱門", "最新", "經典", "超清", "高清", "完整版", "流出版", "破壞版", "解禁版",
    "未公開", "未發行", "未曝光", "幕後", "花絮", "紀錄", "採訪", "訪談", "對談", "談話", "聊天", "交流",
    "互動", "體驗", "嘗試", "挑戰", "冒險", "探索", "研究", "分析", "調查", "報告", "總結", "回顧", "展望",
    "計劃", "方案", "策略", "方法", "技巧", "秘訣", "指南", "教程", "課程", "培訓", "講座", "研討",
    "動漫", "遊戲", "影視", "音樂", "舞蹈", "戲劇", "曲藝", "書畫", "雕塑", "攝影", "設計", "手工",
    "制服", "黑絲", "網絲", "眼鏡", "美腿", "長腿", "可愛", "漂亮", "苗條", "豐滿", "骨感", "高挑",
    "順從", "調教", "綁架", "監禁", "虐待", "羞恥", "按摩", "自拍",
    "sod", "s1", "moodyz", "ipx", "ebod", "fsd", "das", "idea", "pocket", "prestiges", "prestige",
    "tokyo", "hot", "caribbean", "caribbeancom", "pacopacomama", "1pondo", "10musume", "heyzo",
    "kawaii", "oppai", "honda", "mide", "abp", "dvd", "blu-ray", "bd", "vr", "hd", "fhd", "4k",
    "完全", "配信", "先行", "限定", "作品", "出演", "販售", "開始", "解禁", "特別", "限定", "決定", "保存",
    "豪華", "決定版", "監督", "企劃", "特寫", "密著", "熱愛", "性感", "初出演", "初登場",
    # 新增常規影片標題雜詞，防止誤判為女優名字
    "超級", "連射", "直播", "色情", "以上", "以下", "極致", "極限", "精采", "精彩", "影片", "播放", "下載", "分享", "觀看",
    "第一", "第二", "第三", "第四", "第五", "特別版", "完整版", "破壞版", "解禁版", "流出版", "流出", "破解", "字幕", "無碼",
    "極上", "至高", "巔峰", "完美", "頂級", "一流", "頂尖", "最強", "最棒", "最好", "最大", "最高", "最深", "最久",
    "狂歡", "派對", "聚會", "集體", "多人群交", "群交", "雙飛", "三飛", "大亂交", "亂交", "輪流", "輪番", "輪流射"
}

def is_valid_actress_name(q):
    if not q:
        return False
    q_clean = q.strip().lower()
    # 長度判定：中文女優名字一般為 2 到 6 個字
    if not re.match(r'^[\u4e00-\u9fa5]{2,6}$', q_clean):
        return False
    # 排除常見排除詞
    if q_clean in EXCLUDE_ACTRESS_TERMS or any(term in q_clean for term in EXCLUDE_ACTRESS_TERMS):
        return False
    return True

def safe_print(*args, **kwargs):
    if not sys.is_finalizing():
        try:
            print(*args, **kwargs)
        except:
            pass

def get_resource_path():
    """ 取得打包在 exe 內的唯讀資源路徑 (HTML, CSS, JS 等) """
    if hasattr(sys, '_MEIPASS'):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))

def get_data_path():
    """ 取得持久化資料庫儲存路徑 (確保與打包後的 exe 同目錄，並優先相容本機 dist 目錄) """
    if hasattr(sys, 'frozen'):
        return os.path.dirname(sys.executable)
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        dist_japp_path = os.path.join(base_dir, 'dist', 'JApp')
        if os.path.exists(os.path.join(dist_japp_path, 'Favorites.json')):
            return dist_japp_path
        dist_path = os.path.join(base_dir, 'dist')
        if os.path.exists(os.path.join(dist_path, 'Favorites.json')):
            return dist_path
        return base_dir

def clean_code(raw_code):
    if not raw_code:
        return ""
    c = raw_code.strip().lower()
    # Remove anything in brackets or parentheses (e.g. (無碼洩露) or （合演）)
    c = re.sub(r'[\(\uff08].*?[\)\uff09]', '', c)
    # Remove common garbage suffixes at the end
    c = re.sub(r'-(ub|uncensored|leaked|破解版|正常版)$', '', c)
    # Remove trailing 'v' if it is preceded by a number (e.g. start-423v -> start-423)
    c = re.sub(r'([0-9]+)v$', r'\1', c)
    
    # Special handle for FC2
    if 'fc2' in c:
        fc2_match = re.search(r'(fc2-ppv-\d+|fc2-\d+)', c)
        if fc2_match:
            return fc2_match.group(1)
            
    # Extract the core JAV code: letters/numbers, dash, then numbers
    matches = re.findall(r'([a-z0-9]+-[0-9]+)', c)
    if matches:
        return matches[-1]
    
    # Fallback: clean all non-alphanumeric except dash
    c = re.sub(r'[^a-z0-9\-]', '', c)
    return c


def fetch_url(url):
    success, html = fetch_html_content(url)
    if not success:
        return False, "", "未知", None
    poster_match = re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\']([^"\']+)["\']', html, re.IGNORECASE)
    if not poster_match:
        poster_match = re.search(r'poster=["\']([^"\']+)["\']', html, re.IGNORECASE)
    img_url = poster_match.group(1) if poster_match else ""
    
    # Extract actress name from details page HTML using robust regex (supporting models, actresses, star)
    actress_name = "未知"
    actress_sec = re.search(r'(?:女優|女演員|女优|女演员|Actresses|Models)\s*[:：]\s*(.*?)(?:</div>|</td>|</li>)', html, re.DOTALL | re.IGNORECASE)
    if actress_sec:
        content = actress_sec.group(1)
        actresses = re.findall(r'<a[^>]*href="[^"]*(?:models|actresses|star|model|actress)/[^"]+">([^<]+)</a>', content)
        if not actresses:
            actresses = re.findall(r'<a[^>]*>([^<]+)</a>', content)
        if actresses:
            actress_name = ", ".join(a.strip() for a in actresses if a.strip())
        else:
            plain = re.sub(r'<[^>]+>', '', content).strip()
            if plain:
                actress_name = plain
                
    title = None
    title_match = re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)["\']', html, re.IGNORECASE)
    if not title_match:
        title_match = re.search(r'<title>(.*?)</title>', html, re.IGNORECASE | re.DOTALL)
    if title_match:
        import html as html_module
        title = html_module.unescape(title_match.group(1).strip())
            
    return True, img_url, actress_name, title


def strip_ads(html):
    html = re.sub(r'<script[^>]*?src=["\'][^"\']*?(exoclick|juicyads|trafficjunky|adspyglass|popcash|popunder|clkmon|clkrev|hilltopads|propellerads|adcash|adhese|adnxs|tsyndicate)[^"\']*?["\'][^>]*>.*?</script>', '', html, flags=re.IGNORECASE|re.DOTALL)
    html = re.sub(r'<iframe[^>]*?src=["\'][^"\']*?(exoclick|juicyads|trafficjunky|adspyglass|popcash|popunder|clkmon|clkrev|hilltopads|propellerads|adcash|adhese|adnxs|tsyndicate)[^"\']*?["\'][^>]*>.*?</iframe>', '', html, flags=re.IGNORECASE|re.DOTALL)
    return html

PACKED_JS_RE = re.compile(r"\}\('(.*?)',\s*(\d+),\s*(\d+),\s*'(.*?)'\.split\('\|'\)", re.S)


def unpack_packed_js(html):
    """Decode Dean Edwards p.a.c.k.e.r blocks (Javmix hides its player iframes in them)."""
    out = []
    for payload, radix, count, words in PACKED_JS_RE.findall(html or ''):
        radix = int(radix)
        keys = words.split('|')
        digits = '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'

        def decode(match):
            word = match.group(0)
            value = 0
            try:
                for ch in word:
                    value = value * radix + digits.index(ch)
            except ValueError:
                return word
            return keys[value] if value < len(keys) and keys[value] else word
        try:
            out.append(re.sub(r'\b\w+\b', decode, payload.replace("\\'", "'")))
        except Exception:
            continue
    return '\n'.join(out)


# Javmix player hosts in the order JApp prefers them.
JAVMIX_PLAYER_HOSTS = ('iplayerhls.com', 'streamtape.com', 'lplaygo.com', 'embedorigin.cc', 'minochinos.com', 'vsembed.com')


def javmix_player_embed(html):
    srcs = re.findall(r'<iframe id="embed" src="(https?://[^"]+)"', unpack_packed_js(html))
    for host in JAVMIX_PLAYER_HOSTS:
        for src in srcs:
            if urllib.parse.urlparse(src).hostname in (host, 'www.' + host):
                return src
    return srcs[0] if srcs else None


def resolve_javmix_candidates(target_url):
    s_match = re.search(r'\?s=([^&]+)', target_url)
    if s_match:
        raw_code = urllib.parse.unquote(s_match.group(1)).strip().lower()
        no_hyphen = raw_code.replace('-', '')
        if 'fc2' in raw_code:
            return [
                f'https://javmix.tv/video/mx-{raw_code}/',
                f'https://javmix.tv/fc2ppv/mx-{raw_code}/',
                f'https://javmix.tv/xvideo/mx-x_{raw_code}/'
            ]
        else:
            return [
                f'https://javmix.tv/xvideo/mx-x_{no_hyphen}/',
                f'https://javmix.tv/video/mx-{no_hyphen}/',
                f'https://javmix.tv/xvideo/mx-x_{raw_code}/',
                f'https://javmix.tv/video/mx-{raw_code}/'
            ]
    else:
        alt = target_url
        if '/xvideo/mx-x_' in target_url:
            alt = target_url.replace('/xvideo/mx-x_', '/video/mx-')
        elif '/video/mx-' in target_url:
            alt = target_url.replace('/video/mx-', '/xvideo/mx-x_')
        return [target_url, alt] if alt != target_url else [target_url]


class VideoProxyHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_HEAD(self):
        path = urlparse(self.path).path
        if not path.startswith('/resolved_media/'):
            self.send_error(405)
            return
        try:
            serve_media(self, path, head=True)
        except Exception:
            self.send_error(502, 'Media unavailable')

    def do_GET(self):
        try:
            parsed_path = urlparse(self.path)
            qs = parse_qs(parsed_path.query)

            if parsed_path.path.startswith('/resolved_media/'):
                try:
                    serve_media(self, parsed_path.path)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception:
                    self.send_error(502, 'Media unavailable')
                return

            if parsed_path.path == '/resolved_player':
                with self.server.media_pages_lock:
                    target = self.server.media_pages.get(qs.get('token', [''])[0])
                if not target:
                    self.send_error(404)
                    return
                try:
                    sources = resolve_media(target)
                except Exception:
                    sources = []
                if not sources:
                    self.send_error(404, 'Media unavailable')
                    return
                source = max(sources, key=lambda item: item.height)
                body = player_html(register_media(source, proxy_port), qs.get('muted', ['1'])[0] != '0',
                                   subtitle_tracks(qs.get('code', [''])[0]))
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed_path.path.startswith('/vendor/'):
                # Player libraries ship with JApp (pinned versions, see THIRD_PARTY_NOTICES.md),
                # so the players work without reaching an outside CDN.
                name = parsed_path.path[len('/vendor/'):]
                types = {'hls.min.js': 'application/javascript; charset=utf-8',
                         'plyr.polyfilled.min.js': 'application/javascript; charset=utf-8',
                         'plyr.min.css': 'text/css; charset=utf-8', 'plyr.svg': 'image/svg+xml'}
                path = os.path.join(get_resource_path(), 'vendor', name)
                if name not in types or not os.path.isfile(path):
                    self.send_error(404)
                    return
                with open(path, 'rb') as handle:
                    payload = handle.read()
                self.send_response(200)
                self.send_header('Content-Type', types[name])
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'max-age=86400')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed_path.path == '/player_volume.js':
                payload = (PLAYER_VOLUME_JS + PLAYER_SUBTITLES_JS).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/javascript; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed_path.path == '/media_preview':
                page = qs.get('u', [''])[0]
                if identify_media_site(page) not in ('hanime', 'huangguo') or not media_page_id(identify_media_site(page), page):
                    self.send_error(400)
                    return
                try:
                    kind, target = preview_target(page, proxy_port)
                except Exception as error:
                    safe_print(f"Media preview failed: {error}")
                    self.send_error(502)
                    return
                if kind == 'redirect':
                    self.send_response(302)
                    self.send_header('Location', target)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                else:
                    try:
                        serve_preview_file(self, target)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                return

            if parsed_path.path == '/media_cover':
                site = qs.get('site', [''])[0]
                if site not in ('huangguo', 'hanime'):
                    self.send_error(400)
                    return
                try:
                    payload, content_type = fetch_media_cover(qs.get('u', [''])[0], site)
                except Exception as error:
                    safe_print(f"Media cover failed: {error}")
                    self.send_error(502)
                    return
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'max-age=86400')
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed_path.path == '/subtitle_list':
                manager = getattr(GLOBAL_API, 'subtitle_manager', None)
                code = qs.get('code', [''])[0]
                info = manager.status(code) if manager and code else {}
                info = {key: info.get(key) for key in ('status', 'stage', 'progress', 'error', 'position')}
                info['languages'] = [{'lang': lang, 'label': label, 'src': src} for lang, label, src in subtitle_tracks(code)]
                payload = json.dumps(info, ensure_ascii=False).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed_path.path == '/subtitle':
                manager = getattr(GLOBAL_API, 'subtitle_manager', None)
                body = manager.subtitle_vtt(qs.get('code', [''])[0], qs.get('lang', ['zh-TW'])[0]) if manager else ''
                if not body:
                    self.send_error(404)
                    return
                payload = body.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/vtt; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed_path.path == '/local_player':
                token = qs.get('token', [''])[0]
                if not GLOBAL_API or not GLOBAL_API.get_local_video_path(token):
                    self.send_error(404)
                    return
                code = qs.get('code', ['影片'])[0]
                encoded_code = json.dumps(code, ensure_ascii=False)
                page_html = f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
                    *{{box-sizing:border-box}}html,body{{width:100%;height:100%;margin:0;background:#000;overflow:hidden}}
                    video{{width:100%;height:100%;object-fit:contain}}
                    </style></head><body><video id="player" controls autoplay playsinline>
                    <source src="/local_video?token={token}" type="{GLOBAL_API.get_local_video_mime(token)}">
                    </video><script>
                    const video=document.getElementById('player'), code={encoded_code};
                    const report=(state,detail='')=>parent.postMessage({{type:'japp-playback-state',code,state,detail}},'*');
                    video.addEventListener('loadstart',()=>report('loading','正在載入本機影片'));
                    video.addEventListener('loadedmetadata',()=>report('ready','已讀取影片資訊'));
                    video.addEventListener('playing',()=>report('playing','播放中'));
                    video.addEventListener('waiting',()=>report('waiting','正在讀取檔案'));
                    video.addEventListener('error',()=>{{const err=video.error;parent.postMessage({{type:'japp-playback-error',code,state:'error',detail:err?`本機影片錯誤 ${{err.code}}`:'本機影片讀取失敗'}},'*')}});
                    window.addEventListener('keydown',e=>parent.postMessage({{type:'keydown',key:e.key}},'*'),true);
                    </script><script src="/player_volume.js"></script></body></html>'''
                payload = page_html.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed_path.path == '/local_video':
                self._serve_local_video(qs.get('token', [''])[0])
                return

            if parsed_path.path in ('/download_thumb', '/download_media'):
                library = getattr(GLOBAL_API, 'download_library', None)
                key = qs.get('id', [''])[0]
                if parsed_path.path == '/download_thumb':
                    target = library.thumbnail(key) if library else None
                    content_type = 'image/jpeg'
                else:
                    target = library.path_for(key) if library else None
                    content_type = mimetypes.guess_type(target or '')[0] or 'video/mp4'
                if not target:
                    self.send_error(404)
                    return
                try:
                    serve_preview_file(self, target, content_type)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            
            
            if '/javmix_proxy' in parsed_path.path:
                url_param = qs.get('url', [''])[0]
                if url_param:
                    try:
                        target_url = base64.b64decode(url_param).decode('utf-8')
                    except Exception:
                        target_url = urllib.parse.unquote(url_param)
                        
                    candidates = resolve_javmix_candidates(target_url)
                    html = None
                    valid_target_url = target_url
                    
                    for cand in candidates:
                        cand_html = GLOBAL_API.playwright_fetch_html(cand, timeout_ms=8000) if GLOBAL_API else None
                        if not cand_html:
                            success, fallback = fetch_html_content(cand)
                            if success:
                                cand_html = fallback
                        if cand_html and '見つかりません' not in cand_html and 'Just a moment' not in cand_html:
                            html = cand_html
                            valid_target_url = cand
                            break

                    embed_src = None
                    if html:
                        m_hls = re.search(r'\|([a-zA-Z0-9_-]{8,24})\|iplayerhls\|', html)
                        if m_hls:
                            embed_src = f"https://iplayerhls.com/e/{m_hls.group(1)}"
                        elif re.search(r'https?://iplayerhls\.com/e/([a-zA-Z0-9_-]+)', html):
                            embed_src = re.search(r'https?://iplayerhls\.com/e/[a-zA-Z0-9_-]+', html).group(0)
                        elif re.search(r'\|([a-zA-Z0-9_-]{8,24})\|streamtape\|', html):
                            m_st = re.search(r'\|([a-zA-Z0-9_-]{8,24})\|streamtape\|', html)
                            embed_src = f"https://streamtape.com/e/{m_st.group(1)}"
                        elif re.search(r'\|([a-zA-Z0-9_-]{8,24})\|minochinos\|', html):
                            m_mc = re.search(r'\|([a-zA-Z0-9_-]{8,24})\|minochinos\|', html)
                            embed_src = f"https://minochinos.com/e/{m_mc.group(1)}"
                        elif javmix_player_embed(html):
                            embed_src = javmix_player_embed(html)
                        else:
                            ad_keywords = ['ad', 'banner', 'pop', 'tracker', 'cloudflare', 'google', 'analytics', 'javmix.tv', 'whitetrafsa', 'bance']
                            for src in re.findall(r'<iframe[^>]+src=["\']((?:https?:)?//[^"\']+)["\'\s]', html, re.IGNORECASE):
                                src_lower = src.lower()
                                if any(kw in src_lower for kw in ad_keywords):
                                    continue
                                if src.startswith('//'):
                                    src = 'https:' + src
                                embed_src = src
                                break

                    if embed_src:
                        clean_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="referrer" content="no-referrer">
    <style>
        * {{ margin:0; padding:0; box-sizing:border-box; }}
        html, body {{ width:100%; height:100%; background:#000; overflow:hidden; }}
        iframe {{ position:fixed; top:0; left:0; width:100vw; height:100vh; border:none; }}
    </style>
    <script>
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
        window.open = function() {{ return null; }};
        try {{
            Object.defineProperty(window, 'open', {{ value: function() {{ return null; }}, writable: false, configurable: false }});
        }} catch(e) {{}}
    </script>
</head>
<body>
    <iframe src="{embed_src}" allowfullscreen="true" allow="autoplay; fullscreen" scrolling="no" frameborder="0"></iframe>
</body>
</html>"""
                        encoded = clean_html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return
                    else:
                        code_m = re.search(r'mx-(?:x_)?([a-zA-Z0-9\-]+)', valid_target_url) or re.search(r'\?s=([^&]+)', valid_target_url)
                        if code_m:
                            c = clean_code(urllib.parse.unquote(code_m.group(1))).lower()
                            missav_url = f"https://missav.ws/play/{c}"
                            encoded_url = base64.b64encode(missav_url.encode('utf-8')).decode('utf-8')
                            fallback_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="referrer" content="no-referrer">
    <style>
        * {{ margin:0; padding:0; box-sizing:border-box; }}
        html, body {{ width:100%; height:100%; background:#000; overflow:hidden; }}
        iframe {{ position:fixed; top:0; left:0; width:100vw; height:100vh; border:none; }}
    </style>
    <script>
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
        window.open = function() {{ return null; }};
        try {{
            Object.defineProperty(window, 'open', {{ value: function() {{ return null; }}, writable: false, configurable: false }});
        }} catch(e) {{}}
    </script>
</head>
<body>
    <iframe src="http://127.0.0.1:{proxy_port}/missav_proxy?url={encoded_url}" allowfullscreen="true" allow="autoplay; fullscreen" scrolling="no" frameborder="0"></iframe>
</body>
</html>"""
                            encoded = fallback_html.encode('utf-8')
                            self.send_response(200)
                            self.send_header('Content-Type', 'text/html; charset=utf-8')
                            self.send_header('Content-Length', str(len(encoded)))
                            self.end_headers()
                            self.wfile.write(encoded)
                            return
                self.send_error(404)
                return
                
            elif any(x in parsed_path.path for x in ['/javhdporn_proxy', '/supjav_proxy', '/generic_embed_proxy']):
                url_param = qs.get('url', [''])[0]
                if url_param:
                    target_url = base64.b64decode(url_param).decode('utf-8')
                    html = GLOBAL_API.playwright_fetch_html(target_url) if GLOBAL_API else None
                    if not html:
                        success, fallback_html = fetch_html_content(target_url)
                        if success:
                            html = fallback_html
                    if html:
                        embed_src = None
                        ad_keywords = ['ad', 'banner', 'pop', 'tracker', 'cloudflare', 'google', 'analytics']
                        iframe_matches = re.findall(r'<iframe[^>]+src=["\']((?:https?:)?//[^"\']+)["\'\s]', html, re.IGNORECASE)
                        for src in iframe_matches:
                            src_lower = src.lower()
                            if any(kw in src_lower for kw in ad_keywords):
                                continue
                            if src.startswith('//'):
                                src = 'https:' + src
                            embed_src = src
                            break
                        if embed_src:
                            clean_html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>*{{margin:0;padding:0;}}html,body{{width:100%;height:100%;background:#000;overflow:hidden;}}iframe{{position:fixed;top:0;left:0;width:100vw;height:100vh;border:none;}}</style><script>window.open=function(){{return null;}};</script></head><body><iframe src="{embed_src}" allowfullscreen="true" allow="autoplay; fullscreen" scrolling="no" frameborder="0"></iframe></body></html>"""
                            encoded = clean_html.encode('utf-8')
                            self.send_response(200)
                            self.send_header('Content-Type', 'text/html; charset=utf-8')
                            self.send_header('Content-Length', str(len(encoded)))
                            self.end_headers()
                            self.wfile.write(encoded)
                            return
                self.send_error(404)
                return
            
            elif '/surrit_proxy' in parsed_path.path:
                url_param = qs.get('url', [''])[0]
                if url_param:
                    try:
                        target_url = base64.b64decode(url_param).decode('utf-8')
                    except Exception:
                        target_url = urllib.parse.unquote(url_param)
                    html = GLOBAL_API.playwright_fetch_html(target_url) if GLOBAL_API else None
                    if not html:
                        success, fallback_html = fetch_html_content(target_url)
                        if success:
                            html = fallback_html
                    if html:
                        disable_worker_js = """
                        <script>
                            window.Worker = undefined;
                            window.open = function() { return null; };
                            window.onbeforeunload = null;
                            if (window.Hls) {
                                window.Hls.DefaultConfig = window.Hls.DefaultConfig || {};
                                window.Hls.DefaultConfig.enableWorker = false;
                            }
                            window.addEventListener('keydown', (e) => { window.parent.postMessage({type: 'keydown', key: e.key}, '*'); }, true);
                        </script>
                        """
                        html = html.replace('<head>', '<head><base href="https://surrit.store/">' + disable_worker_js)
                        encoded = html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return
                
            elif '/local_image' in parsed_path.path:
                code_param = qs.get('code', [''])[0]
                fallback_param = qs.get('fallback', [''])[0]
                cache_path = os.path.join(GLOBAL_API.img_cache_dir, code_param) if (GLOBAL_API and code_param) else ""
                
                while fallback_param and '/local_image?' in fallback_param:
                    try:
                        parsed_fb = urllib.parse.urlparse(fallback_param)
                        nested_qs = urllib.parse.parse_qs(parsed_fb.query)
                        if 'fallback' in nested_qs:
                            fallback_param = nested_qs['fallback'][0]
                        else:
                            break
                    except Exception:
                        break

                if cache_path and os.path.exists(cache_path):
                    try:
                        sz = os.path.getsize(cache_path)
                        if sz != 15705 and sz > 1024:
                            with open(cache_path, 'rb') as f:
                                img_data = f.read()
                            self.send_response(200)
                            self.send_header('Content-Type', 'image/jpeg')
                            self.send_header('Content-Length', str(len(img_data)))
                            self.send_header('Cache-Control', 'public, max-age=31536000')
                            self.end_headers()
                            self.wfile.write(img_data)
                            return
                        else:
                            try: os.remove(cache_path)
                            except: pass
                    except Exception as e:
                        safe_print(f"[ImgCache] Failed to serve local image for {code_param}: {e}")
                
                # Auto-download or capture preview cover if cache is missing
                if GLOBAL_API and code_param:
                    if fallback_param and fallback_param.startswith('http') and 'unsplash' not in fallback_param and '127.0.0.1' not in fallback_param:
                        try:
                            GLOBAL_API.download_image_to_cache(code_param, fallback_param)
                            if os.path.exists(cache_path) and os.path.getsize(cache_path) > 1024:
                                with open(cache_path, 'rb') as f:
                                    img_data = f.read()
                                self.send_response(200)
                                self.send_header('Content-Type', 'image/jpeg')
                                self.send_header('Content-Length', str(len(img_data)))
                                self.send_header('Cache-Control', 'public, max-age=31536000')
                                self.end_headers()
                                self.wfile.write(img_data)
                                return
                        except Exception:
                            pass
                    else:
                        captured_url = GLOBAL_API.capture_missing_cover(code_param)
                        if captured_url and os.path.exists(cache_path) and os.path.getsize(cache_path) > 1024:
                            with open(cache_path, 'rb') as f:
                                img_data = f.read()
                            self.send_response(200)
                            self.send_header('Content-Type', 'image/jpeg')
                            self.send_header('Content-Length', str(len(img_data)))
                            self.send_header('Cache-Control', 'public, max-age=31536000')
                            self.end_headers()
                            self.wfile.write(img_data)
                            return

                if fallback_param and 'unsplash' not in fallback_param:
                    self.send_response(302)
                    self.send_header('Location', fallback_param)
                    self.end_headers()
                    return
                else:
                    self.send_error(404)
                    return

            elif '/123av_stream' in parsed_path.path:
                u_param = qs.get('u', [''])[0]
                ref_param = qs.get('ref', ['https://javplayer.cc/'])[0]
                if u_param:
                    try:
                        padding = len(u_param) % 4
                        if padding:
                            u_param += '=' * (4 - padding)
                        try:
                            stream_target_url = base64.urlsafe_b64decode(u_param).decode('utf-8')
                        except Exception:
                            stream_target_url = base64.b64decode(u_param).decode('utf-8')
                    except Exception:
                        stream_target_url = urllib.parse.unquote(u_param)
                    
                    if stream_target_url:
                        try:
                            ref_parts = urllib.parse.urlsplit(ref_param)
                            stream_origin = urllib.parse.urlunsplit((ref_parts.scheme, ref_parts.netloc, '', '', ''))
                            s_headers = {
                                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
                                'Referer': ref_param,
                                'Origin': stream_origin
                            }
                            req_media = urllib.request.Request(stream_target_url, headers=s_headers)
                            with urllib.request.urlopen(req_media, timeout=12) as resp_m:
                                media_bytes = resp_m.read()
                                media_ct = resp_m.headers.get('Content-Type', 'application/octet-stream')
                            
                            if '.m3u8' in stream_target_url or 'mpegurl' in media_ct.lower() or media_bytes.startswith(b'#EXTM3U'):
                                text = media_bytes.decode('utf-8', errors='ignore')
                                out_lines = []

                                def proxy_playlist_uri(uri):
                                    abs_uri = urllib.parse.urljoin(stream_target_url, uri)
                                    if urllib.parse.urlsplit(abs_uri).scheme not in ('http', 'https'):
                                        return abs_uri
                                    encoded_uri = base64.urlsafe_b64encode(abs_uri.encode('utf-8')).decode('ascii')
                                    return f"http://127.0.0.1:{proxy_port}/123av_stream?u={encoded_uri}&ref={urllib.parse.quote(ref_param)}"

                                for line in text.splitlines():
                                    line_s = line.strip()
                                    if not line_s:
                                        out_lines.append(line)
                                    elif line_s.startswith('#'):
                                        out_lines.append(re.sub(
                                            r"""URI=([\"'])(.*?)\1""",
                                            lambda match: f"URI={match.group(1)}{proxy_playlist_uri(match.group(2))}{match.group(1)}",
                                            line,
                                            flags=re.IGNORECASE,
                                        ))
                                    else:
                                        out_lines.append(proxy_playlist_uri(line_s))
                                rewritten = '\n'.join(out_lines).encode('utf-8')
                                self.send_response(200)
                                self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                                self.send_header('Access-Control-Allow-Origin', '*')
                                self.send_header('Content-Length', str(len(rewritten)))
                                self.end_headers()
                                self.wfile.write(rewritten)
                                return
                            else:
                                self.send_response(200)
                                self.send_header('Content-Type', media_ct)
                                self.send_header('Access-Control-Allow-Origin', '*')
                                self.send_header('Content-Length', str(len(media_bytes)))
                                self.send_header('Cache-Control', 'public, max-age=31536000')
                                self.end_headers()
                                self.wfile.write(media_bytes)
                                return
                        except Exception as e_stream:
                            safe_print(f"[123av Stream] Error proxying {stream_target_url}: {e_stream}")
                self.send_error(404)
                return

            elif '/123av_proxy' in parsed_path.path:
                url_param = qs.get('url', [''])[0]
                is_muted = qs.get('muted', ['0'])[0] == '1'
                video_code = str(qs.get('code', [''])[0]).strip() or '未知番號'
                if url_param:
                    try:
                        padded_url = url_param + '=' * ((4 - len(url_param) % 4) % 4)
                        target_url = base64.urlsafe_b64decode(padded_url).decode('utf-8')
                    except Exception:
                        target_url = urllib.parse.unquote(url_param)
                        
                    if '/tw/v/fc2ppv-' in target_url.lower():
                        target_url = re.sub(r'/tw/v/fc2ppv-', '/tw/v/fc2-ppv-', target_url, flags=re.I)
                    elif '/tw/v/fc2_' in target_url.lower():
                        target_url = re.sub(r'/tw/v/fc2_', '/tw/v/fc2-ppv-', target_url, flags=re.I)

                    safe_print(f"[123av Proxy] Resolving video page: {target_url}")
                        
                    headers = {
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
                        'Referer': 'https://123av.com/'
                    }
                    m3u8_url = None
                    vtt_url = ""
                    embed_u = None
                    p_html = ""
                    try:
                        req_page = urllib.request.Request(target_url, headers=headers)
                        with urllib.request.urlopen(req_page, timeout=8) as resp_p:
                            p_html = resp_p.read().decode('utf-8', errors='ignore')
                    except Exception as e_p:
                        safe_print(f"[123av Proxy] Error opening page {target_url}: {e_p}")
                        m_code = re.search(r'/tw/v/([a-zA-Z0-9_\-]+)', target_url)
                        if m_code:
                            raw_k = m_code.group(1)
                            m_num = re.search(r'(\d+)', raw_k)
                            kw_search = m_num.group(1) if ('fc2' in raw_k.lower() and m_num) else raw_k
                            try:
                                s_url = f"https://123av.com/tw/search?keyword={urllib.parse.quote(kw_search)}"
                                req_s_page = urllib.request.Request(s_url, headers=headers)
                                with urllib.request.urlopen(req_s_page, timeout=8) as resp_sp:
                                    sp_html = resp_sp.read().decode('utf-8', errors='ignore')
                                # Only take a search result for the same code; the first result can be another video.
                                want = re.sub(r'[^a-z0-9]', '', (video_code if video_code != '未知番號' else raw_k).lower())
                                m_first_v = next((m for m in re.finditer(r'href=["\'](/tw/v/[^"\']+)["\']', sp_html)
                                                  if want and want in re.sub(r'[^a-z0-9]', '', m.group(1).lower())), None)
                                if m_first_v:
                                    alt_url = "https://123av.com" + m_first_v.group(1)
                                    req_alt = urllib.request.Request(alt_url, headers=headers)
                                    with urllib.request.urlopen(req_alt, timeout=8) as resp_alt:
                                        p_html = resp_alt.read().decode('utf-8', errors='ignore')
                            except Exception as e_alt:
                                safe_print(f"[123av Proxy] Fallback search failed: {e_alt}")
                    
                    if not p_html:
                        safe_print(f"[123av Proxy] Video page returned no HTML: {target_url}")

                    if p_html:
                        m_ep = re.search(r'player\(JSON\.parse\(\'(.*?)\'\)', p_html)
                        if m_ep:
                            try:
                                raw_json = m_ep.group(1).replace(r'\/', '/').replace(r'\\/', '/').encode('utf-8').decode('unicode_escape')
                                episodes = json.loads(raw_json)
                                if episodes:
                                    embed_u = episodes[0].get('url', '').replace('\\/', '/')
                                    m_hid = re.search(r'/e/([a-zA-Z0-9_]+)', embed_u)
                                    if m_hid:
                                        hash_id = m_hid.group(1)
                                        embed_parts = urllib.parse.urlsplit(embed_u)
                                        api_query = urllib.parse.parse_qsl(embed_parts.query, keep_blank_values=True)
                                        api_query = [(key, value) for key, value in api_query if key != 'id']
                                        api_query.append(('id', hash_id))
                                        api_u = urllib.parse.urlunsplit((
                                            embed_parts.scheme,
                                            embed_parts.netloc,
                                            '/stream',
                                            urllib.parse.urlencode(api_query),
                                            ''
                                        ))
                                        api_origin = urllib.parse.urlunsplit((embed_parts.scheme, embed_parts.netloc, '', '', ''))
                                        req_s = urllib.request.Request(api_u, headers={
                                            'User-Agent': headers['User-Agent'],
                                            'Referer': embed_u,
                                            'Origin': api_origin
                                        })
                                        with urllib.request.urlopen(req_s, timeout=8) as resp_s:
                                            s_data = json.loads(resp_s.read().decode('utf-8'))
                                        media = s_data.get('media', {})
                                        m3u8_url = media.get('stream')
                                        vtt_url = media.get('vtt', '')
                            except Exception as e_ep:
                                safe_print(f"[123av Proxy] Error resolving javplayer stream: {e_ep}")

                    if m3u8_url:
                        stream_ref = urllib.parse.urlunsplit((embed_parts.scheme, embed_parts.netloc, '/', '', ''))
                        encoded_stream_ref = urllib.parse.quote(stream_ref, safe='')
                        b64_m3u8 = base64.urlsafe_b64encode(m3u8_url.encode('utf-8')).decode('ascii')
                        stream_proxy_url = f"http://127.0.0.1:{proxy_port}/123av_stream?u={b64_m3u8}&ref={encoded_stream_ref}"
                        
                        vtt_proxy_url = ""
                        if vtt_url:
                            b64_vtt = base64.urlsafe_b64encode(vtt_url.encode('utf-8')).decode('ascii')
                            vtt_proxy_url = f"http://127.0.0.1:{proxy_port}/123av_stream?u={b64_vtt}&ref={encoded_stream_ref}"

                        muted_attr = "muted" if is_muted else ""
                        default_muted_js = "true" if is_muted else "false"
                        safe_video_code = json.dumps(video_code, ensure_ascii=False)

                        page_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>123AV Player</title>
    <link rel="stylesheet" href="http://127.0.0.1:{proxy_port}/vendor/plyr.min.css">
    <script src="http://127.0.0.1:{proxy_port}/vendor/hls.min.js"></script>
    <script src="http://127.0.0.1:{proxy_port}/vendor/plyr.polyfilled.min.js"></script>
    <style>
        * {{ margin:0; padding:0; box-sizing:border-box; }}
        html, body {{ width:100%; height:100%; background:#000; overflow:hidden; }}
        #player-container {{ position:relative; }}
        .plyr {{ width:100%; height:100%; }}
        video {{ width:100%; height:100%; object-fit:contain; }}
        #stream-error {{ position:absolute; z-index:20; inset:0; display:none; align-items:center; justify-content:center; padding:24px; background:rgba(0,0,0,.82); color:#f8fafc; font:14px/1.5 sans-serif; text-align:center; }}
        #stream-error.visible {{ display:flex; }}
        #stream-error button {{ margin-top:12px; padding:8px 14px; border:0; border-radius:6px; background:#0284c7; color:white; cursor:pointer; }}
    </style>
</head>
<body>
    <div id="player-container" style="width:100%;height:100%;">
        <video id="player" playsinline controls crossorigin {muted_attr}>{subtitle_tracks_html(video_code)}</video>
        <div id="stream-error"><div><strong id="stream-error-title"></strong><br><button id="stream-retry">重新載入串流</button></div></div>
    </div>
    <script>
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
        const video = document.getElementById('player');
        const videoCode = {safe_video_code};
        const errorPanel = document.getElementById('stream-error');
        const errorTitle = document.getElementById('stream-error-title');
        let manifestReady = false;
        let networkRetries = 0;
        let mediaRecovered = false;
        let hls = null;
        function reportState(state, detail) {{
            window.parent.postMessage({{type: 'japp-playback-state', code: videoCode, state, detail}}, '*');
        }}
        function showStreamError(detail) {{
            errorTitle.textContent = '[' + videoCode + '] ' + detail;
            errorPanel.classList.add('visible');
            reportState('error', detail);
        }}
        document.getElementById('stream-retry').addEventListener('click', () => {{
            errorPanel.classList.remove('visible');
            networkRetries = 0;
            if (hls) {{ hls.stopLoad(); hls.startLoad(); }}
            else {{ video.load(); }}
        }});
        video.addEventListener('playing', () => reportState('playing', '播放中'));
        video.addEventListener('waiting', () => reportState('waiting', '瀏覽器等待影片資料'));
        video.addEventListener('error', () => showStreamError('媒體錯誤 ' + (video.error ? video.error.code : '未知')));
        if ({default_muted_js}) {{
            video.muted = true;
            video.defaultMuted = true;
        }}
        const streamSrc = '{stream_proxy_url}';
        const vttSrc = '{vtt_proxy_url}';
        
        const plyrOptions = {{
            muted: {default_muted_js},
            controls: ['play-large', 'rewind', 'play', 'fast-forward', 'progress', 'current-time', 'duration', 'mute', 'captions', 'settings', 'pip', 'fullscreen'],
            speed: {{ selected: 1, options: [0.5, 0.75, 1, 1.25, 1.5, 2] }},
            previewThumbnails: {{ enabled: Boolean(vttSrc), src: vttSrc }},
            captions: {{ active: true, language: 'zh-TW', update: true }},
            iconUrl: 'http://127.0.0.1:{proxy_port}/vendor/plyr.svg',
            blankVideo: ''
        }};

        // In a small sync pane (5 or more panes) start at the lowest quality with a short buffer;
        // capLevelToPlayerSize raises quality again when the pane gets bigger.
        const smallPane = () => window.innerWidth * window.innerHeight < 640 * 400;
        const bufferFor = () => smallPane() ? [20, 40] : [60, 120];
        // AI subtitles: Plyr leaves captions off unless a track is picked, so pick the first one
        // (zh-TW when it exists) once the player is ready.
        function startPlyr() {{
            const player = new Plyr(video, plyrOptions);
            window.__jappPlyr = player;
            player.on('ready', () => {{
                if (video.textTracks.length) {{
                    player.currentTrack = 0;
                    player.toggleCaptions(true);
                }}
            }});
            return player;
        }}
        if (Hls.isSupported()) {{
            hls = new Hls({{
                autoStartLoad: true,
                capLevelToPlayerSize: true,
                startLevel: smallPane() ? 0 : -1,
                maxBufferLength: bufferFor()[0],
                maxMaxBufferLength: bufferFor()[1],
                enableWorker: true,
                manifestLoadingMaxRetry: 2,
                levelLoadingMaxRetry: 2,
                fragLoadingMaxRetry: 3
            }});
            hls.loadSource(streamSrc);
            hls.attachMedia(video);
            window.addEventListener('resize', () => {{
                const [length, max] = bufferFor();
                hls.config.maxBufferLength = length;
                hls.config.maxMaxBufferLength = max;
            }});
            hls.on(Hls.Events.MANIFEST_PARSED, () => {{
                manifestReady = true;
                errorPanel.classList.remove('visible');
                reportState('ready', 'HLS manifest 已載入');
                startPlyr();
            }});
            hls.on(Hls.Events.ERROR, (_event, data) => {{
                if (!data.fatal) return;
                const status = data.response && data.response.code ? ' HTTP ' + data.response.code : '';
                const detail = data.type + ' / ' + data.details + status;
                reportState('waiting', detail);
                if (data.type === Hls.ErrorTypes.NETWORK_ERROR && networkRetries < 2) {{
                    networkRetries++;
                    hls.startLoad();
                    return;
                }}
                if (data.type === Hls.ErrorTypes.MEDIA_ERROR && !mediaRecovered) {{
                    mediaRecovered = true;
                    hls.recoverMediaError();
                    return;
                }}
                showStreamError('HLS 載入失敗：' + detail);
            }});
        }} else if (video.canPlayType('application/vnd.apple.mpegurl')) {{
            video.src = streamSrc;
            startPlyr();
        }} else {{
            showStreamError('此 WebView 不支援 HLS 播放');
        }}
        setTimeout(() => {{
            if (!manifestReady && !errorPanel.classList.contains('visible')) {{
                showStreamError('逾時：18 秒內未收到 HLS manifest，請檢查來源連線或重新載入');
            }}
        }}, 18000);
    </script>
    <script src="http://127.0.0.1:{proxy_port}/player_volume.js"></script>
</body>
</html>"""
                        encoded = page_html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return
                    elif embed_u:
                        safe_print(f"[123av Proxy] Stream API unavailable; loading embed fallback: {embed_u}")
                        from html import escape as html_escape
                        fallback_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        * {{ margin:0; padding:0; box-sizing:border-box; }}
        html, body, iframe {{ width:100%; height:100%; border:0; overflow:hidden; background:#000; }}
        iframe {{ position:fixed; inset:0; }}
    </style>
    <script>
        window.open = function() {{ return null; }};
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
    </script>
</head>
<body>
    <iframe src="{html_escape(embed_u, quote=True)}" allow="autoplay; fullscreen; picture-in-picture" allowfullscreen scrolling="no" frameborder="0"></iframe>
</body>
</html>"""
                        encoded = fallback_html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return
                    else:
                        # 123av gave nothing playable: report it so JApp can switch to Javmix.
                        safe_print(f"[123av Proxy] Resolver unavailable: {target_url}")
                        detail = '頁面無法開啟（站方沒有回應）' if not p_html else '沒有提供可播放的串流'
                        error_html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;height:100%;background:#000;color:#e2e8f0;font:14px/1.6 sans-serif;display:flex;align-items:center;justify-content:center;text-align:center}}
</style></head><body><div>[{html_lib.escape(video_code)}] 123av {detail}<br>正在尋找備用來源...</div><script>
window.parent.postMessage({{type:'japp-playback-state', code:{json.dumps(video_code, ensure_ascii=False)}, state:'error', detail:{json.dumps(detail, ensure_ascii=False)}}}, '*');
</script></body></html>"""
                        encoded = error_html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return

            elif '/missav_proxy' in parsed_path.path:
                url_param = qs.get('url', [''])[0]
                if url_param:
                    target_url = base64.b64decode(url_param).decode('utf-8')
                    html = GLOBAL_API.playwright_fetch_html(target_url) if GLOBAL_API else None
                    if not html:
                        success, fallback_html = fetch_html_content(target_url)
                        if success:
                            html = fallback_html
                    if html:
                        html = strip_ads(html)
                        html = html.replace('<head>', '<head><base href="https://missav.ws/"><script>window.open=function(){return null;};window.onbeforeunload=null;window.addEventListener(\'keydown\', (e) => { window.parent.postMessage({type: \'keydown\', key: e.key}, \'*\'); }, true);</script>')
                        encoded = html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return
                self.send_error(404)
                
            elif '/tktube_loader' in parsed_path.path:
                task_id = qs.get('id', [''])[0]
                fallback_param = qs.get('fallback', [''])[0]
                fallback_url = base64.b64decode(fallback_param).decode('utf-8') if fallback_param else ""
                
                loader_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>載入中...</title>
    <style>
        body, html {{
            margin: 0; padding: 0; width: 100%; height: 100%;
            background: #121212; color: #fff;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            display: flex; flex-direction: column; justify-content: center; align-items: center;
            overflow: hidden;
        }}
        .spinner {{
            width: 50px; height: 50px;
            border: 5px solid rgba(255,255,255,0.1);
            border-radius: 50%;
            border-top-color: #ff9800;
            animation: spin 1s ease-in-out infinite;
        }}
        @keyframes spin {{
            to {{ transform: rotate(360deg); }}
        }}
        .text {{
            margin-top: 20px;
            font-size: 14px;
            letter-spacing: 1px;
            color: #aaa;
        }}
    </style>
</head>
<body>
    <div class="spinner"></div>
    <div class="text">自動跳過廣告中，請稍候...</div>
    <script>
        const taskId = "{task_id}";
        const fallbackUrl = "{fallback_url}";
        
        async function checkStatus() {{
            try {{
                const res = await fetch(`/tktube_status?id=${{taskId}}`);
                const data = await res.json();
                if (data.status === "ready") {{
                    const streamUrl = data.url;
                    let playerHtml = "";
                    if (streamUrl.includes(".m3u8")) {{
                        playerHtml = `<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <script src="http://127.0.0.1:{proxy_port}/vendor/hls.min.js"></script>
    <style>
        body, html {{ margin:0; padding:0; width:100%; height:100%; background:#000; overflow:hidden; }}
        video {{ width:100%; height:100%; object-fit:contain; }}
    </style>
</head>
<body>
    <video id="video" controls autoplay playsinline></video>
    <script>
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
        var video = document.getElementById('video');
        var videoSrc = '${{streamUrl}}';
        if (Hls.isSupported()) {{
            var hls = new Hls({{
                maxBufferLength: 60,
                maxMaxBufferLength: 120,
                enableWorker: true,
                lowLatencyMode: true
            }});
            hls.loadSource(videoSrc);
            hls.attachMedia(video);
        }} else if (video.canPlayType('application/vnd.apple.mpegurl')) {{
            video.src = videoSrc;
        }}
    \\/script>
    <script src="http://127.0.0.1:{proxy_port}/player_volume.js"><\\/script>
</body>
</html>`;
                    }} else {{
                        playerHtml = `<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        body, html {{ margin:0; padding:0; width:100%; height:100%; background:#000; overflow:hidden; }}
        video {{ width:100%; height:100%; object-fit:contain; }}
    </style>
</head>
<body>
    <video id="video" src="${{streamUrl}}" controls autoplay playsinline></video>
    <script>
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
    </script>
    <script src="http://127.0.0.1:{proxy_port}/player_volume.js"><\\/script>
</body>
</html>`;
                    }}
                    
                    document.open();
                    document.write(playerHtml);
                    document.close();
                }} else if (data.status === "error") {{
                    console.log("Extraction failed, loading fallback direct embed...");
                    const encodedFallback = btoa(fallbackUrl);
                    window.location.replace(`/tktube_proxy?url=${{encodeURIComponent(encodedFallback)}}`);
                }} else {{
                    setTimeout(checkStatus, 500);
                }}
            }} catch (e) {{
                console.error("Status check failed:", e);
                setTimeout(checkStatus, 1000);
            }}
        }}
        
        checkStatus();
    </script>
</body>
</html>"""
                encoded = loader_html.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return

            elif '/tktube_status' in parsed_path.path:
                task_id = qs.get('id', [''])[0]
                res_data = {"status": "pending"}
                if task_id in TKTUBE_EXTRACTS:
                    res_url = TKTUBE_EXTRACTS[task_id]
                    if res_url == "error" or not res_url:
                        res_data = {"status": "error"}
                    else:
                        res_data = {"status": "ready", "url": res_url}
                
                res_json = json.dumps(res_data).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(res_json)))
                self.end_headers()
                self.wfile.write(res_json)
                return

            elif '/tktube_proxy' in parsed_path.path:
                url_param = qs.get('url', [''])[0]
                if url_param:
                    target_url = base64.b64decode(url_param).decode('utf-8')
                    m = re.search(r'/embed/([0-9]+)/', target_url)
                    video_id = m.group(1) if m else "0"
                    official_embed_url = f"https://tktube.com/zh/embed/{video_id}/"
                    
                    # === ALWAYS Fallback to HTML injection for same-origin DOM access and zero Playwright latency ===
                    video_url = None
                    
                    # === FALLBACK: Serve embed HTML with ad-killer injection ===
                    safe_print(f"[TKTube] Serving HTML injection for {video_id}")
                    html = fetch_html_content(target_url)[1] if fetch_html_content(target_url)[0] else None
                    
                    if html:
                        # 1. 嘗試直接提取串流 URL (Method 1)
                        video_url_match = re.search(r"video_url:\s*['\"]([^'\"]+)['\"]", html)
                        if video_url_match:
                            video_url = video_url_match.group(1)
                            video_alt_url_match = re.search(r"video_alt_url:\s*['\"]([^'\"]+)['\"]", html)
                            video_alt_url = video_alt_url_match.group(1) if video_alt_url_match else ""
                            preview_url_match = re.search(r"preview_url:\s*['\"]([^'\"]+)['\"]", html)
                            preview_url = preview_url_match.group(1) if preview_url_match else ""
                            video_title_match = re.search(r"video_title:\s*['\"]([^'\"]+)['\"]", html)
                            video_title = video_title_match.group(1) if video_title_match else "JApp Player"
                            
                            # 安全地清理標題特殊字元，避免破壞 HTML
                            video_title_escaped = video_title.replace('"', '&quot;').replace("'", "&#39;")
                            
                            def proxy_url_direct(orig_url):
                                if not orig_url:
                                    return ""
                                if orig_url.startswith('/'):
                                    orig_url = "https://tktube.com" + orig_url
                                encoded_url = base64.b64encode(orig_url.encode('utf-8')).decode('utf-8')
                                return f"http://127.0.0.1:{proxy_port}/?url={encoded_url}"
                                
                            video_url_encoded = proxy_url_direct(video_url)
                            video_alt_encoded = proxy_url_direct(video_alt_url)
                            
                            custom_player_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>{video_title_escaped}</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body, html {{
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            background-color: #000;
            overflow: hidden;
            display: flex;
            justify-content: center;
            align-items: center;
        }}
        video {{
            width: 100%;
            height: 100%;
            max-width: 100%;
            max-height: 100%;
            background-color: #000;
            outline: none;
        }}
        .controls-overlay {{
            position: absolute;
            top: 15px;
            right: 15px;
            z-index: 100;
            display: none !important;
            gap: 8px;
        }}
        .quality-btn {{
            background: rgba(0, 0, 0, 0.7);
            color: #ccc;
            border: 1px solid rgba(255, 255, 255, 0.2);
            padding: 6px 12px;
            border-radius: 4px;
            cursor: pointer;
            font-size: 13px;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            font-weight: 500;
            transition: all 0.2s ease;
            backdrop-filter: blur(4px);
        }}
        .quality-btn:hover {{
            background: rgba(255, 255, 255, 0.1);
            color: #fff;
            border-color: rgba(255, 255, 255, 0.5);
        }}
        .quality-btn.active {{
            background: #ff5500;
            color: #fff;
            border-color: #ff5500;
            box-shadow: 0 0 8px rgba(255, 85, 0, 0.5);
        }}
    </style>
</head>
<body>
    <div class="controls-overlay" id="qualityOverlay"></div>
    <video id="player" controls playsinline poster="{preview_url}">
        <source id="videoSource" src="{video_url_encoded}" type="video/mp4">
        Your browser does not support the video tag.
    </video>
    <script>
        const video = document.getElementById('player');
        const source = document.getElementById('videoSource');
        const qualityOverlay = document.getElementById('qualityOverlay');
        
        const qualities = [];
        const sdUrl = "{video_url_encoded}";
        const hdUrl = "{video_alt_encoded}";
        
        if (sdUrl) qualities.push({{ label: 'SD', url: sdUrl }});
        if (hdUrl) qualities.push({{ label: 'HD', url: hdUrl }});
        
        if (qualities.length > 1) {{
            qualities.forEach(q => {{
                const btn = document.createElement('button');
                btn.className = 'quality-btn';
                btn.innerText = q.label;
                
                const defaultHD = qualities.find(x => x.label === 'HD');
                const defaultLabel = defaultHD ? 'HD' : 'SD';
                if (q.label === defaultLabel) {{
                    btn.classList.add('active');
                }}
                
                btn.onclick = () => {{
                    document.querySelectorAll('.quality-btn').forEach(b => b.classList.remove('active'));
                    btn.classList.add('active');
                    const currentTime = video.currentTime;
                    const isPaused = video.paused;
                    source.src = q.url;
                    video.load();
                    video.currentTime = currentTime;
                    if (!isPaused) {{
                        video.play().catch(() => {{}});
                    }}
                }};
                qualityOverlay.appendChild(btn);
            }});
        }}
        
        if (hdUrl && qualities.length > 1) {{
            source.src = hdUrl;
            video.load();
        }}
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
    </script>
    <script src="http://127.0.0.1:{proxy_port}/player_volume.js"></script>
</body>
</html>"""
                            encoded = custom_player_html.encode('utf-8')
                            self.send_response(200)
                            self.send_header('Content-Type', 'text/html; charset=utf-8')
                            self.send_header('Content-Length', str(len(encoded)))
                            self.end_headers()
                            self.wfile.write(encoded)
                            return

                        # Proxy the get_file urls to bypass Referer checks
                        def proxy_tktube_url(match):
                            orig_url = match.group(0)
                            if orig_url.startswith('/'):
                                orig_url = "https://tktube.com" + orig_url
                            encoded_url = base64.b64encode(orig_url.encode('utf-8')).decode('utf-8')
                            return f"http://127.0.0.1:{proxy_port}/?url={encoded_url}"
                        
                        html = re.sub(r'(?:https?://[a-zA-Z0-9\.-]*tktube\.com)?/[a-z]*/?get_file/[^\'\"]+', proxy_tktube_url, html)

                        # Method 3: Remove obfuscated script tags loading exo mobile/pc scripts
                        html = re.sub(
                            r'<script[^>]*?>\s*if\s*\(\s*navigator\.userAgent\.match.*?atob\(.*?</script>',
                            '', html, flags=re.IGNORECASE|re.DOTALL
                        )
                        # Remove known ad scripts
                        html = re.sub(
                            r'<script[^>]*?src=["\'][^"\'"]*(exo_pc|adlib|exoclick|juicyads|trafficjunky|popcash|popunder|propellerads|adnxs)[^"\'"]*(js|php)[^>]*>.*?</script>',
                            '', html, flags=re.IGNORECASE|re.DOTALL
                        )
                        # Method 4: Strip all adv_ keys from flashvars
                        html = re.sub(r'adv_[a-zA-Z0-9_]+\s*:\s*\'[^\']*\'\s*,?\s*', '', html)

                        tktube_ad_killer = """
<script>
(function() {
    window.addEventListener('keydown', (e) => { window.parent.postMessage({type: 'keydown', key: e.key}, '*'); }, true);
    // Block JavaScript popups
    try {
        Object.defineProperty(Window.prototype, 'open', {
            value: function() {
                console.log("[Injected AdBlock] Blocked Window.prototype.open!");
                return null;
            },
            writable: false,
            configurable: false
        });
    } catch(e) {
        window.open = function() {
            console.log("[Injected AdBlock] Blocked window.open!");
            return null;
        };
    }
    window.onbeforeunload = null;

    // Block dynamic script injections (Method 3)
    var _origWrite = document.write;
    document.write = function(str) {
        if (str && (str.includes('exo_') || str.includes('adlib') || str.includes('exoclick') || str.includes('magsrv'))) {
            console.log("[Injected AdBlock] Blocked document.write of ad script:", str);
            return;
        }
        return _origWrite.call(document, str);
    };

    var _origCreateElement = document.createElement;
    document.createElement = function(tagName) {
        var el = _origCreateElement.call(document, tagName);
        if (tagName.toLowerCase() === 'script') {
            var _origSetAttribute = el.setAttribute;
            el.setAttribute = function(name, value) {
                if (name === 'src' && value) {
                    var valLower = value.toLowerCase();
                    if (valLower.includes('exoclick') || valLower.includes('magsrv') || valLower.includes('adlib') || valLower.includes('exo_')) {
                        console.log("[Injected AdBlock] Blocked dynamic script setAttribute:", value);
                        return;
                    }
                }
                return _origSetAttribute.apply(this, arguments);
            };
            Object.defineProperty(el, 'src', {
                set: function(val) {
                    if (val) {
                        var valLower = val.toLowerCase();
                        if (valLower.includes('exoclick') || valLower.includes('magsrv') || valLower.includes('adlib') || valLower.includes('exo_')) {
                            console.log("[Injected AdBlock] Blocked dynamic script src assignment:", val);
                            return;
                        }
                    }
                    el.setAttribute('src', val);
                },
                get: function() {
                    return el.getAttribute('src');
                }
            });
        }
        return el;
    };

    // Block ad XHRs
    try {
        var _origXHRProto = window.XMLHttpRequest.prototype.open;
        window.XMLHttpRequest.prototype.open = function(method, url) {
            if (url && typeof url === 'string') {
                var lowerUrl = url.toLowerCase();
                if (lowerUrl.includes('magsrv.com') || lowerUrl.includes('vast') || lowerUrl.includes('adlib') || lowerUrl.includes('exo_pc') || lowerUrl.includes('exoclick') || lowerUrl.includes('rv16888') || lowerUrl.includes('tklivechat')) {
                    console.log("[Injected AdBlock] Blocked ad XHR:", url);
                    arguments[1] = 'data:application/xml,<VAST version="3.0"></VAST>';
                }
            }
            return _origXHRProto.apply(this, arguments);
        };
    } catch(e) {}

    // Inject CSS to hide ad layouts
    var style = document.createElement('style');
    style.textContent = `
        [class*="popunder"], [id*="popunder"], [class*="ad-container"], [id*="ad-banner"], 
        iframe[src*="magsrv"], iframe[src*="adlib"], iframe[src*="exoclick"], 
        div[style*="z-index: 2147483647"], div[style*="z-index:2147483647"],
        .mg-native-wrap, .exoclick-ad, a[href*="magsrv.com"], a[href*="exoclick"] { 
            display: none !important; 
            visibility: hidden !important; 
            pointer-events: none !important; 
            width: 0 !important; 
            height: 0 !important; 
        }
    `;
    document.head.appendChild(style);

    // Capture event interceptors
    var blockAdEvents = function(e) {
        if (!e.isTrusted) return;
        var target = e.target;
        
        var link = target.closest('a');
        if (link && link.href) {
            var href = link.href.toLowerCase();
            if (!href.startsWith('javascript:') && !href.startsWith('#')) {
                console.log("[Injected AdBlock] Blocked hyperlink event:", link.href);
                e.preventDefault();
                e.stopPropagation();
                return;
            }
        }

        if (target.closest('[target="_blank"]')) {
            console.log("[Injected AdBlock] Blocked target=_blank event");
            e.preventDefault();
            e.stopPropagation();
            return;
        }

        var isControl = target.closest('.fp-controls, .fp-ui, video, button, .loop-btn, [class*="kt-api-btn"], .kt-api-btn-start, .fp-ad-skip, .fp-skip, [class*="fp-skip"], [class*="skip-ad"], .fp-icon');
        if (!isControl) {
            console.log("[Injected AdBlock] Blocked event on non-control:", e.type, target);
            e.preventDefault();
            e.stopPropagation();
        }
    };
    
    document.addEventListener('click', blockAdEvents, true);
    document.addEventListener('mousedown', blockAdEvents, true);
    document.addEventListener('mouseup', blockAdEvents, true);

    document.addEventListener('submit', function(e) {
        console.log("[Injected AdBlock] Blocked form submit!");
        e.preventDefault();
        e.stopPropagation();
    }, true);

    var ticks = 0, openAdClicked = false;
    var t = setInterval(function() {
        ticks++;
        if (ticks > 400) { clearInterval(t); return; }

        var btn = document.querySelector('button.kt-api-btn-start, .kt-api-btn-start, [class*="kt-api-btn"]');
        if (!btn) {
            var allBtnElems = document.querySelectorAll('button, a, div, span');
            for (var i = 0; i < allBtnElems.length; i++) {
                var el = allBtnElems[i];
                if ((el.innerText || '').toLowerCase().includes('open ad')) {
                    btn = el;
                    break;
                }
            }
        }
        if (btn && (btn.offsetParent !== null || btn.offsetWidth > 0) && !openAdClicked) {
            console.log("[Injected AdBlock] Clicking Open AD button...");
            try { 
                btn.click(); 
                openAdClicked = true;
            } catch(e) {}
        }

        var skipBtn = document.querySelector('.fp-ad-skip, .fp-skip, [class*="fp-skip"], [class*="skip-ad"], .skip-ad-btn, [class*="skip"]');
        if (!skipBtn) {
            var allElems = document.querySelectorAll('*');
            for (var i = 0; i < allElems.length; i++) {
                var el = allElems[i];
                if (el.children.length < 4 && (el.innerText || '').toLowerCase().includes('skip ad') && (el.offsetParent !== null || el.offsetWidth > 0)) {
                    skipBtn = el;
                    break;
                }
            }
        }
        if (skipBtn && (skipBtn.offsetParent !== null || skipBtn.offsetWidth > 0)) {
            console.log("[Injected AdBlock] Clicking Skip AD button...");
            try { skipBtn.click(); } catch(e) {}
        }
    }, 150);
})();
</script>
"""

                        # Method 2: Inject Content-Security-Policy meta tag
                        csp_meta = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'self' 'unsafe-inline' 'unsafe-eval' http://127.0.0.1:* ws://127.0.0.1:* https://*.tkcdns.com https://*.tktube.com; media-src *; img-src *; style-src 'self' 'unsafe-inline' https://*.tktube.com; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://*.tktube.com http://127.0.0.1:*;\">"
                        if '<head>' in html:
                            html = html.replace('<head>', f'<head>{csp_meta}<base href="https://tktube.com/">' + tktube_ad_killer)
                        elif '<HEAD>' in html:
                            html = html.replace('<HEAD>', f'<HEAD>{csp_meta}<base href="https://tktube.com/">' + tktube_ad_killer)
                        else:
                            html = csp_meta + '<base href="https://tktube.com/">' + tktube_ad_killer + html

                        encoded = html.encode('utf-8')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', str(len(encoded)))
                        self.end_headers()
                        self.wfile.write(encoded)
                        return
                    else:
                        self.send_response(302)
                        self.send_header('Location', official_embed_url)
                        self.end_headers()
                        return
                self.send_error(404)

            elif parsed_path.path == '/' and 'url' in qs:
                url_param = qs.get('url', [''])[0]
                if url_param:
                    target_url = base64.b64decode(url_param).decode('utf-8')
                    # Method 5: Request-level blocklist in Python proxy
                    lower_url = target_url.lower()
                    ad_keywords = ['exoclick', 'magsrv', 'trafficjunky', 'juicyads', 'popcash', 'popunder', 'propellerads', 'adnxs', 'adlib', 'exo_pc', 'exo_mobile', 'rv16888', 'tklivechat']
                    if any(kw in lower_url for kw in ad_keywords):
                        safe_print(f"[Proxy] Blocked network ad request to: {target_url}")
                        self.send_response(403)
                        self.end_headers()
                        return

                    req_headers = {
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                    }
                    if 'Range' in self.headers:
                        req_headers['Range'] = self.headers['Range']
                    if 'tktube.com' in target_url:
                        req_headers['Referer'] = 'https://tktube.com/'
                            
                    try:
                        r = PROXY_POOL.request(
                            'GET',
                            target_url,
                            headers=req_headers,
                            preload_content=False,
                            timeout=urllib3.util.Timeout(connect=4.0, read=45.0)
                        )
                        content_type = r.headers.get('Content-Type', '')
                        # Intercept and rewrite M3U8 manifests
                        if '.m3u8' in target_url or 'mpegurl' in content_type.lower():
                            text = r.read().decode('utf-8')
                            r.release_conn()
                            lines = text.splitlines()
                            new_lines = []
                            for line in lines:
                                if line.startswith('#') or not line.strip():
                                    new_lines.append(line)
                                else:
                                    uri = line.strip()
                                    if not uri.startswith('http'):
                                        base = target_url.rsplit('/', 1)[0]
                                        uri = f"{base}/{uri}"
                                    encoded_uri = base64.b64encode(uri.encode('utf-8')).decode('utf-8')
                                    new_lines.append(f"http://127.0.0.1:{proxy_port}/?url={encoded_uri}")
                            rewritten_text = '\n'.join(new_lines).encode('utf-8')
                            self.send_response(200)
                            self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                            self.send_header('Content-Length', str(len(rewritten_text)))
                            self.end_headers()
                            self.wfile.write(rewritten_text)
                            return
                            
                        self.send_response(r.status)
                        for k, v in r.headers.items():
                            if k.lower() in ['content-type', 'content-length', 'content-range', 'accept-ranges']:
                                self.send_header(k, v)
                        self.end_headers()
                        while True:
                            chunk = r.read(1024 * 64)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                        r.release_conn()
                        return
                    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError) as conn_err:
                        # Normal browser disconnect when seeking/pausing
                        safe_print(f"[Proxy] Browser disconnected during playback (normal seek/abort): {conn_err}")
                        if 'r' in locals():
                            try: r.release_conn()
                            except: pass
                        return
                    except Exception as e:
                        safe_print(f"Proxy Error for {target_url}: {e}")
                        if 'r' in locals():
                            try: r.release_conn()
                            except: pass
                        self.send_response(302)
                        self.send_header('Location', target_url)
                        self.end_headers()
                        return
                self.send_error(404)
            else:
                self.send_error(404)
        except Exception as e:
            try:
                self.send_error(500, str(e))
            except:
                pass

    def _serve_local_video(self, token):
        file_path = GLOBAL_API.get_local_video_path(token) if GLOBAL_API else None
        if not file_path or not os.path.isfile(file_path):
            self.send_error(404)
            return
        file_size = os.path.getsize(file_path)
        start, end = 0, file_size - 1
        range_header = self.headers.get('Range', '')
        if range_header:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', range_header.strip())
            if not match or (not match.group(1) and not match.group(2)):
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{file_size}')
                self.end_headers()
                return
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else end
            else:
                suffix_length = int(match.group(2))
                start = max(0, file_size - suffix_length)
            if start >= file_size or end < start:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{file_size}')
                self.end_headers()
                return
            end = min(end, file_size - 1)

        content_length = end - start + 1
        self.send_response(206 if range_header else 200)
        self.send_header('Content-Type', GLOBAL_API.get_local_video_mime(token))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(content_length))
        if range_header:
            self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
        self.end_headers()
        try:
            with open(file_path, 'rb') as video_file:
                video_file.seek(start)
                remaining = content_length
                while remaining:
                    chunk = video_file.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            return

PROXY_SERVER = None

def start_proxy_server():
    global PROXY_SERVER, proxy_port
    server = ThreadingHTTPServer(('127.0.0.1', 0), VideoProxyHandler)
    server.media_pages = {}
    server.media_pages_lock = threading.Lock()
    proxy_port = server.server_address[1]
    PROXY_SERVER = server
    threading.Thread(target=server.serve_forever, daemon=True).start()


start_proxy_server()

def fetch_jable_metadata(ccode, api_instance):
    if not api_instance or not api_instance.browser_context:
        return None
    ccode_lower = ccode.lower().strip()
    url = f"https://jable.tv/videos/{ccode_lower}/"
    html = api_instance.playwright_fetch_html(url, timeout_ms=10000)
    if not html or "404 Not Found" in html or "Page not found" in html or "class=\"video-info\"" not in html:
        search_url = f"https://jable.tv/search/{ccode_lower}/"
        html = api_instance.playwright_fetch_html(search_url, timeout_ms=10000)
        if html:
            m_link = re.search(r'href="(https://jable\.tv/videos/[^/]+/)"', html)
            if m_link:
                url = m_link.group(1)
                html = api_instance.playwright_fetch_html(url, timeout_ms=10000)
    if html and "class=\"video-info\"" in html:
        m_title = re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)["\']', html, re.I)
        if not m_title:
            m_title = re.search(r'<title>(.*?)</title>', html, re.I)
        if m_title:
            title_text = m_title.group(1).split(' - ')[0].strip()
            models = re.findall(r'data-original-title="([^"]+)"', html)
            clean_title_text = title_text.replace(ccode.upper(), "").replace(ccode.lower(), "").strip()
            parsed_actress = parse_actress_from_title(clean_title_text)
            if parsed_actress and parsed_actress != "未知":
                return {"actress": parsed_actress, "title": clean_title_text}
            elif models:
                return {"actress": ", ".join(models), "title": clean_title_text}
            else:
                return {"actress": "未知", "title": clean_title_text}
    return None

def _fetch_metadata_info_raw(ccode, api_instance=None, priority=0, only_cache=False):
    if not ccode:
        return {"actress": "未知", "title": None, "date": ""}
        
    ccode_lower = ccode.lower().strip()
    cached = AVWIKI_CACHE.get(ccode_lower)
    if cached:
        if only_cache or (cached.get("date") and cached.get("actress") not in ("未知", "", None)):
            return cached
        
    if only_cache:
        if api_instance and hasattr(api_instance, 'data'):
            for item in api_instance.data:
                if clean_code(item.get("code", "")).upper() == ccode.upper():
                    return {
                        "actress": item.get("actress", "未知"),
                        "title": item.get("title"),
                        "japanese_title": item.get("japanese_title"),
                        "date": item.get("upload_date", "")
                    }
        return cached if cached else {"actress": "未知", "title": None, "japanese_title": None, "date": ""}
        
    non_std_keywords = ["fc2", "md", "mdyd", "sht", "mianbar", "hs", "cc", "tw", "pk", "lu", 
                        "nureane", "octavia", "skmj", "bacj", "aldn", "cead", "rctd", "huntc", 
                        "nact", "jrze", "nsfs", "flav", "uman", "scop", "bonu", "dvaj", "svvrt", "apgh"]
    is_non_std = any(k in ccode_lower for k in non_std_keywords)
    
    actress = (cached.get("actress") if cached else "未知") or "未知"
    title = cached.get("title") if cached else None
    date = (cached.get("date") if cached else "") or ""
    japanese_title = cached.get("japanese_title") if cached else None
    
    if is_non_std and "fc2" in ccode_lower:
        actress = "素人"

    # === AV-Wiki Fetch (urllib first for speed, Playwright as upgrade) ===
    def _parse_avwiki_title_tag(title_text, ccode_upper):
        found_actress = "未知"
        found_jp_title = None
        
        m_actress = re.search(r'([^\s。！？、。\.]+)に出てるAV女優は誰？', title_text)
        if m_actress:
            candidate = m_actress.group(1).strip()
            candidate = re.sub(r'^[「」【】（）\(\)\[\]。、！？\s]+', '', candidate).strip()
            candidate = re.sub(r'に$', '', candidate).strip()
            
            def is_valid_parsed_actress(name):
                if not name or name == "未知":
                    return False
                stop_words = ["無反應", "無反応", "出演", "監督", "企劃", "企畫", "企画", "解禁", "合集", "破解", "字幕", "正常版", "無修正", "感覺", "感觉", "感覺到", "感受到", "暴漢", "對策", "對付", "行為", "護身術"]
                if any(sw in name for sw in stop_words):
                    return False
                if not (2 <= len(name) <= 8):
                    return False
                if not re.match(r'^[一-龥぀-ゟ゠-ヿ]+$', name):
                    return False
                return True
                
            if is_valid_parsed_actress(candidate):
                found_actress = candidate
                
        if found_actress != "未知":
            m_title = re.search(rf'{re.escape(ccode_upper)}：(.+?)\s*{re.escape(found_actress)}に?出てるAV女優は誰？', title_text)
            if m_title and m_title.group(1).strip():
                found_jp_title = m_title.group(1).strip()
            else:
                m_title2 = re.search(rf'：(.+?)\s*{re.escape(found_actress)}に', title_text)
                if m_title2:
                    found_jp_title = m_title2.group(1).strip()
        else:
            m_title = re.search(rf'{re.escape(ccode_upper)}：(.+?)阻海に出てるとかそういう表記', title_text)
            m_title = re.search(rf'{re.escape(ccode_upper)}：(.+?)に出てるAV女優は誰？', title_text)
            if m_title and m_title.group(1).strip():
                found_jp_title = m_title.group(1).strip()
                
        return found_actress, found_jp_title

    global AVWIKI_FAILED, JAVBUS_FAILED
    
    if not is_non_std and not AVWIKI_FAILED:
        avwiki_urls = [f"https://av-wiki.net/{ccode_lower}/"]
        # If code has leading digits before letters (e.g. 546erofv-380 -> erofv-380, 758japorn-091 -> japorn-091)
        stripped_prefix = re.sub(r'^\d{3,4}', '', ccode_lower)
        if stripped_prefix != ccode_lower and len(stripped_prefix) > 3:
            avwiki_urls.append(f"https://av-wiki.net/{stripped_prefix}/")
            
        for avwiki_url in avwiki_urls:
            avwiki_html = None
            # Try urllib first (fast, no overhead)
            try:
                _headers = {'User-Agent': DEFAULT_USER_AGENT}
                _req = urllib.request.Request(avwiki_url, headers=_headers)
                with urllib.request.urlopen(_req, timeout=3) as _r:
                    avwiki_html = _r.read().decode('utf-8', errors='ignore')
            except Exception:
                pass
            
            # Playwright fallback if urllib failed
            if not avwiki_html and api_instance and getattr(api_instance, 'browser_context', None):
                try:
                    avwiki_html = api_instance.playwright_fetch_html(avwiki_url, timeout_ms=4000)
                except Exception as e:
                    safe_print(f"Playwright av-wiki fetch failed: {e}")
                    
            if avwiki_html:
                try:
                    m_title_tag = re.search(r'<title>(.*?)</title>', avwiki_html, re.IGNORECASE | re.DOTALL)
                    if m_title_tag:
                        title_text = m_title_tag.group(1)
                        found_actress, found_jp_title = _parse_avwiki_title_tag(title_text, ccode.upper())
                        if found_actress != "未知":
                            actress = found_actress
                        if found_jp_title:
                            japanese_title = found_jp_title
                            title = found_jp_title
                    
                    # Fallback to HTML body table parsing if actress name is still unknown
                    if actress == "未知":
                        m_body_actresses = re.search(r'AV女優名\s*[:：]\s*(.*?)</li>', avwiki_html, re.DOTALL)
                        if m_body_actresses:
                            actresses = re.findall(r'<a[^>]*>([^<]+)</a>', m_body_actresses.group(1))
                            if not actresses:
                                actresses = [re.sub(r'<[^>]+>', '', m_body_actresses.group(1)).strip()]
                            actresses = [a.strip() for a in actresses if a.strip() and a.strip() != '未知']
                            if actresses:
                                actress = ", ".join(actresses)
                    
                    # Extract 配信日 / 発売日 / 公開日
                    m_avwiki_date = re.search(r'(?:配信(?:開始)?日|発売(?:開始)?日|公開日)\s*[:：]\s*(\d{4}[-/年\.]\d{1,2}[-/月\.]\d{1,2})', avwiki_html)
                    if m_avwiki_date:
                        raw_d = m_avwiki_date.group(1).replace('/', '-').replace('.', '-').replace('年', '-').replace('月', '-').replace('日', '')
                        parts = raw_d.split('-')
                        if len(parts) >= 3:
                            try:
                                date = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                            except:
                                date = raw_d
                    
                    if actress != "未知" or japanese_title or date:
                        res = {"actress": actress, "title": title, "japanese_title": japanese_title, "date": date}
                        AVWIKI_CACHE[ccode_lower] = res
                        return res
                except Exception as e:
                    safe_print(f"av-wiki parse error for {ccode}: {e}")

    # === MissAV Fetch ===
    missav_url = f"https://missav.ws/zh/{ccode_lower}"
    missav_html = None
    try:
        _headers = {
            'User-Agent': DEFAULT_USER_AGENT,
            'Referer': 'https://missav.ws/'
        }
        _req = urllib.request.Request(missav_url, headers=_headers)
        with urllib.request.urlopen(_req, timeout=3) as _r:
            missav_html = _r.read().decode('utf-8', errors='ignore')
    except Exception:
        pass
        
    if not missav_html and api_instance and getattr(api_instance, 'browser_context', None):
        try:
            missav_html = api_instance.playwright_fetch_html(missav_url, timeout_ms=4000)
        except Exception as e:
            safe_print(f"Playwright MissAV fetch failed: {e}")
            
    if missav_html:
        try:
            m_title_tag = re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)["\']', missav_html, re.IGNORECASE)
            if not m_title_tag:
                m_title_tag = re.search(r'<title>(.*?)</title>', missav_html, re.IGNORECASE | re.DOTALL)
            
            detail_title = None
            if m_title_tag:
                import html as html_module
                detail_title = html_module.unescape(m_title_tag.group(1).strip())
                
            actress_matches = re.findall(r'href="[^"]*actresses/([^"]+)"[^>]*>([^<]+)</a>', missav_html)
            missav_actresses = []
            if actress_matches:
                raw_names = list(set(name.strip() for url_part, name in actress_matches if name.strip()))
                stop_words = ["排行", "排名", "女優排行", "名單", "名册", "榜", "202", "199", "198", "actresses", "stars", "models"]
                for name in raw_names:
                    if not any(sw in name for sw in stop_words) and name not in ["女優", "女演員", "女优", "女演员", "Actresses", "Models", "モデル"]:
                        missav_actresses.append(name)
                        
            missav_actress = ", ".join(missav_actresses) if missav_actresses else "未知"
            
            if detail_title:
                clean_t = detail_title
                clean_t = re.sub(re.escape(ccode), '', clean_t, flags=re.IGNORECASE).strip()
                clean_t = re.sub(r'^(hd|1080p|720p|高清|字幕|中字|無碼破解|一般版)\s*', '', clean_t, flags=re.IGNORECASE).strip()
                clean_t = re.sub(r'^[\[【\(（].*?[\]】\)）]', '', clean_t).strip()
                clean_t = re.sub(r'\s*-\s*MissAV.*$', '', clean_t, flags=re.IGNORECASE).strip()
                if not title:
                    title = clean_t
                if not japanese_title:
                    japanese_title = clean_t
                
            if missav_actress != "未知" and actress == "未知":
                actress = missav_actress
            
            if not date:
                m_missav_date = re.search(r'(?:發行日期|上映日期|公開日|Release Date)\s*[:：]?\s*(?:<[^>]+>)*\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})', missav_html, re.IGNORECASE)
                if not m_missav_date:
                    m_missav_date = re.search(r'<time[^>]*>(\d{4}[-/]\d{1,2}[-/]\d{1,2})</time>', missav_html)
                if m_missav_date:
                    raw_d = m_missav_date.group(1).replace('/', '-')
                    parts = raw_d.split('-')
                    if len(parts) >= 3:
                        try:
                            date = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                        except:
                            date = raw_d
                
            if actress != "未知" or japanese_title or date:
                res = {"actress": actress, "title": title, "japanese_title": japanese_title, "date": date}
                AVWIKI_CACHE[ccode_lower] = res
                return res
        except Exception as e:
            safe_print(f"MissAV parse error for {ccode}: {e}")

    cover = ""
    if not JAVBUS_FAILED and api_instance and getattr(api_instance, 'browser_context', None):
        try:
            javbus_url = f"https://www.javbus.com/{ccode.upper()}"
            html = api_instance.playwright_fetch_html(javbus_url, timeout_ms=6000)
            if html:
                if "Age Verification" in html or "所在地區年齡檢測" in html or "你是否已經成年" in html:
                    pass
                else:
                    m_actresses = re.findall(r'<a href="https://www\.javbus\.com/star/[^"]+">([^<]+)</a>', html)
                    if not m_actresses:
                        m_actresses = re.findall(r'<a href="https://www\.javbus\.com/star/[^"]+">([^<]+)</a>', html)
                    if m_actresses:
                        actress = ", ".join(m_actresses)
                    m_title = re.search(r'<h3>(.*?)</h3>', html)
                    if m_title:
                        title = m_title.group(1).strip()
                    m_date = re.search(r'<span class="header">(?:發行日期|出版日期):</span>\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2})', html)
                    if m_date and not date:
                        raw_d = m_date.group(1).strip().replace('/', '-')
                        parts = raw_d.split('-')
                        if len(parts) >= 3:
                            try:
                                date = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                            except:
                                date = raw_d
                    m_cover = re.search(r'<a[^>]+class=["\']bigImage["\'][^>]+href=["\']([^"\']+)["\']', html)
                    if m_cover:
                        cover = m_cover.group(1).strip()
                        
                    if actress != "未知" or title or cover or date:
                        res = {"actress": actress, "title": title, "japanese_title": japanese_title, "date": date, "cover": cover}
                        AVWIKI_CACHE[ccode_lower] = res
                        return res
        except Exception as e:
            safe_print(f"Playwright JavBus fetch failed: {e}")
        
    if actress == "未知" and (japanese_title or title):
        cand_a = parse_actress_from_title(japanese_title or title, ccode)
        if cand_a != "未知":
            actress = cand_a
    res = {"actress": actress, "title": title, "japanese_title": japanese_title, "date": date, "cover": cover}
    if (actress != "未知" or japanese_title or date) or (api_instance and getattr(api_instance, 'browser_context', None)):
        AVWIKI_CACHE[ccode_lower] = res
    return res

def fetch_metadata_info(ccode, api_instance=None, priority=0, only_cache=False):
    """Fetch metadata and normalize the actress field; repair junk names already cached."""
    res = _fetch_metadata_info_raw(ccode, api_instance, priority, only_cache)
    if not isinstance(res, dict):
        return res
    original = res.get("actress")
    cleaned = clean_actress_value(original)
    if cleaned == original:
        return res
    fixed = dict(res, actress=cleaned)
    key = str(ccode or "").lower().strip()
    if key and AVWIKI_CACHE.get(key) is res:
        AVWIKI_CACHE[key] = fixed
    return fixed

# 123av health: (checked_at, reachable). A failed check is trusted for 2 minutes so that every
# sync pane and background job does not wait out its own timeout while the site is down.
AV123_HEALTH = {'checked': 0.0, 'ok': True}
AV123_HEALTH_LOCK = threading.Lock()
AV123_DOWN_TTL = 120
AV123_UP_TTL = 600


def mark_av123_reachable(ok):
    with AV123_HEALTH_LOCK:
        AV123_HEALTH['checked'] = time.time()
        AV123_HEALTH['ok'] = bool(ok)


def av123_known_down():
    with AV123_HEALTH_LOCK:
        return not AV123_HEALTH['ok'] and time.time() - AV123_HEALTH['checked'] < AV123_DOWN_TTL


def av123_reachable():
    with AV123_HEALTH_LOCK:
        age = time.time() - AV123_HEALTH['checked']
        if age < (AV123_UP_TTL if AV123_HEALTH['ok'] else AV123_DOWN_TTL):
            return AV123_HEALTH['ok']
    ok = False
    try:
        req = urllib.request.Request('https://123av.com/tw', headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=4) as resp:
            ok = resp.status < 500
    except urllib.error.HTTPError as error:
        ok = error.code < 500
    except Exception:
        ok = False
    mark_av123_reachable(ok)
    return ok


PLAYBACK_FALLBACK_CACHE = {}

JAVMIX_FALLBACK = {
    '/tw/new': 'https://javmix.tv/',
    '/tw/censored': 'https://javmix.tv/video/',
    '/tw/uncensored-leaked': 'https://javmix.tv/xvideo/',
    '/tw/uncensored': 'https://javmix.tv/fc2ppv/',
}


def javmix_fallback_url(av123_url, page_num):
    path = urllib.parse.urlparse(av123_url).path.rstrip('/')
    base = JAVMIX_FALLBACK.get(path)
    if not base:
        return ''
    return base if page_num <= 1 else f"{base}page/{page_num}/"


def tidy_javmix_rows(rows):
    """Javmix list titles carry the running time in front and the date at the end."""
    for row in rows:
        title = re.sub(r'^\d*min\.\s*', '', row.get('title') or '').strip()
        date = row.get('upload_date') or ''
        if date and title.endswith(date):
            title = title[:-len(date)].strip()
        row['title'] = title or row.get('code', '')
        if not row.get('japanese_title') or re.match(r'^\d*min\.', row.get('japanese_title', '')):
            row['japanese_title'] = row['title']
        if not row.get('img') and row.get('cover'):
            row['img'] = row['cover']
    return rows


# Results of detect_uncensored_leaked: code -> (checked_at, result or None).
LEAKED_PROBE_CACHE = {}
LEAKED_PROBE_LOCK = threading.Lock()
LEAKED_HIT_TTL = 24 * 3600
LEAKED_MISS_TTL = 30 * 60


class Api:
    def __init__(self):
        self.data = []
        self.save_lock = threading.RLock()
        self.local_video_lock = threading.RLock()
        self.local_video_tokens = {}
        self.data_path = os.path.join(get_data_path(), 'Favorites.json')
        self.download_manager = DownloadManager(get_data_path(), media_proxy=lambda source: register_media(source, proxy_port))
        self.download_library = DownloadLibrary(self.download_manager.download_dir)
        self.subtitle_manager = SubtitleManager(get_data_path(), self._resolve_subtitle_stream)
        self.img_cache_dir = os.path.join(os.path.dirname(self.data_path), 'favorites_images')
        self.history_path = os.path.join(get_data_path(), 'History.json')
        self.watched_history = []
        self._checked_uncensored_cache = set()
        self.load_history()
        
        def try_repair_json(file_path):
            if not os.path.exists(file_path):
                return None
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read().strip()
            except Exception as e:
                safe_print(f"Repair: Failed to read {file_path}: {e}")
                return None
            
            if not content:
                return None
            
            if content.startswith('[') and not content.endswith(']'):
                safe_print(f"Repair: File {file_path} seems truncated. Attempting to repair...")
                lines = content.splitlines()
                # 逐步去掉最後幾行測試
                for drop_count in range(0, min(50, len(lines))):
                    test_lines = lines if drop_count == 0 else lines[:-drop_count]
                    test_str = "\n".join(test_lines).strip()
                    if test_str.endswith(','):
                        test_str = test_str[:-1].strip()
                    test_str += "\n]"
                    try:
                        data = json.loads(test_str)
                        safe_print(f"Repair: Successfully repaired {file_path} by dropping {drop_count} lines! Loaded {len(data)} items.")
                        return data
                    except Exception:
                        continue
                
                # 逐字元截斷測試
                for idx in range(len(content), max(0, len(content) - 2000), -1):
                    test_str = content[:idx].strip()
                    if test_str.endswith(','):
                        test_str = test_str[:-1].strip()
                    test_str += "\n]"
                    try:
                        data = json.loads(test_str)
                        safe_print(f"Repair: Successfully repaired {file_path} by character slicing! Loaded {len(data)} items.")
                        return data
                    except Exception:
                        continue
            return None

        # 收集候選檔案
        data_dir = os.path.dirname(self.data_path)
        self.cleanup_stale_favorites_temp_files(data_dir)
        candidates = [
            os.path.join(data_dir, 'Favorites.json'),
            os.path.join(data_dir, 'Favorites.json.tmp'),
            os.path.join(data_dir, 'Favorites.json.corrupted.bak'),
        ]
        
        # 開發環境下，也把 main/ 目錄下的可能檔案當作備份候選
        if not hasattr(sys, 'frozen'):
            base_dir = os.path.dirname(os.path.abspath(__file__))
            if os.path.abspath(data_dir) != os.path.abspath(base_dir):
                candidates.extend([
                    os.path.join(base_dir, 'Favorites.json'),
                    os.path.join(base_dir, 'Favorites.json.tmp'),
                    os.path.join(base_dir, 'Favorites.json.corrupted.bak')
                ])

        loaded_options = []
        
        for path in candidates:
            if not os.path.exists(path):
                continue
            
            # 嘗試正常讀取
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    val = json.load(f)
                    if isinstance(val, list):
                        loaded_options.append((val, path, 'normal'))
                        safe_print(f"Favorites Loader: Successfully read {path} directly. Len={len(val)}")
            except Exception:
                pass
                
            # 嘗試修復讀取
            try:
                rep = try_repair_json(path)
                if rep is not None and isinstance(rep, list):
                    loaded_options.append((rep, path, 'repaired'))
            except Exception:
                pass

        best_data = []
        chosen_path = None
        chosen_status = None
        
        for val, path, status in loaded_options:
            if len(val) > len(best_data):
                best_data = val
                chosen_path = path
                chosen_status = status

        if best_data:
            self.data = best_data
            safe_print(f"Favorites Loader: Loaded {len(self.data)} items from {chosen_path} ({chosen_status})")
            
            need_rewrite = (chosen_status == 'repaired') or (os.path.abspath(chosen_path) != os.path.abspath(self.data_path))
            actress_fixed = 0
            for item in self.data:
                if isinstance(item, dict) and 'actress' in item:
                    cleaned_actress = clean_actress_value(item.get('actress'))
                    if cleaned_actress != item.get('actress'):
                        item['actress'] = cleaned_actress
                        actress_fixed += 1
            if actress_fixed:
                safe_print(f"Favorites Loader: Normalized {actress_fixed} actress fields.")
                need_rewrite = True
            if need_rewrite:
                safe_print(f"Favorites Loader: Active file {self.data_path} needs rewrite/fix. Saving current restored favorites...")
                self.save_videos(self.data)
        else:
            self.data = []
            safe_print("Favorites Loader: No valid favorites data found. Starting with empty list.")
        
        self.sync_favorites_images_cache()
        self.export_favorites_txt()
        self.subtitle_manager.sync_favorites(self.data)
        threading.Thread(target=self.migrate_legacy_favorites, daemon=True).start()
        threading.Thread(target=self.heal_favorites_background, daemon=True).start()
        threading.Thread(target=self.enrich_favorites_metadata_background, daemon=True).start()
        threading.Thread(target=self.auto_upgrade_uncensored_loop, daemon=True).start()
        
        self.categories_path = os.path.join(get_data_path(), 'CustomCategories.json')
        self.current_version = VERSION
        from version_manager import VersionManager
        self.version_manager = VersionManager(self.current_version, logger=print)
        self._update_flow_lock = threading.Lock()
        self.update_progress = {"status": "idle", "percent": 0, "detail": "", "error": None}
        self._window = None
        
        self.playwright_queue = queue.PriorityQueue()
        self.playwright_counter = 0
        self.playwright_counter_lock = threading.Lock()
        self.browser_context = None
        self.playwright_err = None
        
        global GLOBAL_API
        GLOBAL_API = self
        
        threading.Thread(target=self.init_playwright_background, daemon=True).start()
                
    def get_custom_category_state(self):
        default = {"categories": [], "categoryVideos": {}}
        try:
            if not os.path.exists(self.categories_path):
                return default
            with open(self.categories_path, 'r', encoding='utf-8') as f:
                payload = json.load(f)
            if not isinstance(payload, dict):
                return default
            categories = payload.get('categories') if isinstance(payload.get('categories'), list) else []
            category_videos = payload.get('categoryVideos') if isinstance(payload.get('categoryVideos'), dict) else {}
            clean_categories = []
            seen_ids = set()
            for cat in categories:
                if not isinstance(cat, dict):
                    continue
                cat_id = str(cat.get('id') or '').strip()
                name = str(cat.get('name') or '').strip()
                if not cat_id or not name or cat_id in seen_ids:
                    continue
                clean_categories.append({"id": cat_id, "name": name})
                seen_ids.add(cat_id)
            clean_map = {}
            for cat_id, codes in category_videos.items():
                if not str(cat_id).strip() or not any(c.get('id') == str(cat_id) for c in clean_categories):
                    continue
                unique = []
                for code in codes if isinstance(codes, list) else []:
                    c = str(code).strip().lower()
                    if c and c not in unique:
                        unique.append(c)
                clean_map[str(cat_id)] = unique
            return {"categories": clean_categories, "categoryVideos": clean_map}
        except Exception as e:
            safe_print(f"Custom category load error: {e}")
            return default

    def save_custom_category_state(self, payload=None):
        try:
            if payload is None:
                payload = {"categories": [], "categoryVideos": {}}
            if isinstance(payload, str):
                payload = json.loads(payload)
            if not isinstance(payload, dict):
                payload = {"categories": [], "categoryVideos": {}}
            categories = payload.get('categories') if isinstance(payload.get('categories'), list) else []
            category_videos = payload.get('categoryVideos') if isinstance(payload.get('categoryVideos'), dict) else {}
            clean_categories = []
            seen_ids = set()
            for cat in categories:
                if not isinstance(cat, dict):
                    continue
                cat_id = str(cat.get('id') or '').strip()
                name = str(cat.get('name') or '').strip()
                if not cat_id or not name or cat_id in seen_ids:
                    continue
                clean_categories.append({"id": cat_id, "name": name})
                seen_ids.add(cat_id)
            clean_map = {}
            for cat_id, codes in category_videos.items():
                cat_key = str(cat_id).strip()
                if not cat_key or not any(c.get('id') == cat_key for c in clean_categories):
                    continue
                values = []
                if isinstance(codes, list):
                    for code in codes:
                        c = str(code).strip().lower()
                        if c and c not in values:
                            values.append(c)
                clean_map[cat_key] = values
            data = {"categories": clean_categories, "categoryVideos": clean_map}
            os.makedirs(os.path.dirname(self.categories_path), exist_ok=True)
            with open(self.categories_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return data
        except Exception as e:
            safe_print(f"Custom category save error: {e}")
            return {"categories": [], "categoryVideos": {}}

    def get_videos(self):
        import urllib.parse
        processed = []
        for item in self.data:
            copied = dict(item)
            code = item.get('code')
            orig_img = item.get('img', '')
            if code and orig_img:
                encoded_fallback = urllib.parse.quote(orig_img)
                copied['img'] = f"http://127.0.0.1:{proxy_port}/local_image?code={code}&fallback={encoded_fallback}"
            processed.append(copied)
        return processed

    def open_favorites_txt(self):
        favorites_path = os.path.join(os.path.dirname(os.path.abspath(self.data_path)), 'Favorites.txt')
        if not os.path.exists(favorites_path):
            self.export_favorites_txt([self.data_path])
        try:
            os.startfile(favorites_path)
            return {'success': True}
        except Exception as error:
            return {'success': False, 'error': str(error)}

    def queue_download(self, video):
        source = dict(video) if isinstance(video, dict) else {}
        code = clean_code(source.get('code') or source.get('raw') or '').upper()
        favorite = next((
            item for item in self.data
            if clean_code(item.get('code') or item.get('raw') or '').upper() == code
        ), {})
        cached_metadata = AVWIKI_CACHE.get(code.lower(), {})
        metadata_values = {
            'actress': cached_metadata.get('actress'),
            'upload_date': cached_metadata.get('date'),
            'title': cached_metadata.get('title'),
            'japanese_title': cached_metadata.get('japanese_title'),
        }
        for key in ('actress', 'upload_date', 'title', 'japanese_title'):
            if not source.get(key) and favorite.get(key):
                source[key] = favorite[key]
            if not source.get(key) and metadata_values.get(key):
                source[key] = metadata_values[key]
        source['release_date'] = (
            source.get('release_date')
            or cached_metadata.get('date')
            or source.get('upload_date')
            or favorite.get('upload_date')
        )
        source['series_title'] = source.get('series_title') or cached_metadata.get('title')
        if source.get('url') == favorite.get('url') or source.get('url') in (favorite.get('source_urls') or []):
            source['source_urls'] = source_urls(source, favorite)
        return self.download_manager.queue_download(source)

    def get_downloads(self):
        return self.download_manager.get_downloads()

    def get_download_library(self):
        """Download jobs plus every video file in the download folder, as card rows."""
        jobs = self.download_manager.get_downloads()
        files = self.download_library.scan()
        favorites = {}
        for item in self.data or []:
            key = clean_code(item.get('code') or item.get('raw') or '').upper()
            if key and key not in favorites:
                favorites[key] = item
        base = f'http://127.0.0.1:{proxy_port}'

        def enrich(row, code, file_path):
            favorite = favorites.get(code, {}) if code else {}
            cached = AVWIKI_CACHE.get(code.lower(), {}) if code else {}
            parsed = parse_filename(file_path) if file_path else {}
            row['code'] = code or parsed.get('code') or row.get('code') or ''
            actress = (row.get('actress') or favorite.get('actress') or cached.get('actress') or parsed.get('actress') or '')
            row['actress'] = clean_actress_value(actress) or ''
            row['title'] = row.get('title') or favorite.get('title') or cached.get('title') or parsed.get('title') or row['code']
            row['japanese_title'] = favorite.get('japanese_title') or cached.get('japanese_title') or ''
            row['upload_date'] = (row.get('release_date') or favorite.get('upload_date') or cached.get('date')
                                  or parsed.get('date') or '')
            row['type'] = favorite.get('type') or ''
            cover = favorite.get('img') or cached.get('cover') or ''
            if file_path:
                key = self.download_library.register(file_path)
                row['file_id'] = key
                row['img'] = f'{base}/download_thumb?id={key}'
                row['preview'] = f'{base}/download_media?id={key}#t=60'
            else:
                row['img'] = cover
                row['preview'] = ''
            return row

        rows, claimed = [], set()
        for job in jobs:
            path = job.get('file_path') or ''
            exists = bool(job.get('file_exists'))
            if exists:
                claimed.add(os.path.normcase(os.path.realpath(path)))
            row = dict(job)
            row['kind'] = 'job'
            row['key'] = 'job:' + job['id']
            row['mtime'] = job.get('updated_at') or 0
            rows.append(enrich(row, clean_code(job.get('code') or '').upper(), path if exists else ''))
        for item in files:
            if os.path.normcase(item['file_path']) in claimed:
                continue
            parsed = parse_filename(item['file_path'])
            row = {'kind': 'file', 'key': 'file:' + item['id'], 'status': 'local', 'file_exists': True,
                   'file_path': item['file_path'], 'total_bytes': item['size'], 'mtime': item['mtime'],
                   'file_name': os.path.basename(item['file_path'])}
            rows.append(enrich(row, clean_code(parsed.get('code') or '').upper(), item['file_path']))
        return {'success': True, 'items': rows, 'folder': self.download_manager.download_dir}

    def get_library_playback(self, key):
        path = self.download_library.path_for(key)
        if not path:
            return {'success': False, 'error': '找不到這個本地影片檔案。'}
        parsed = parse_filename(path)
        return self._prepare_local_video(path, parsed.get('code') or '', parsed.get('title') or '')

    def _prepare_local_video(self, file_path, code='', title=''):
        file_path = os.path.realpath(str(file_path or ''))
        allowed_extensions = {'.mp4', '.m4v', '.webm', '.mkv', '.mov', '.avi', '.wmv', '.flv', '.ts', '.mpg', '.mpeg', '.3gp'}
        if not os.path.isfile(file_path) or os.path.splitext(file_path)[1].lower() not in allowed_extensions:
            return {'success': False, 'error': '檔案不存在或不是支援的影片格式。'}
        filename = os.path.basename(file_path)
        title = title or os.path.splitext(filename)[0]
        code_match = re.search(r'[A-Za-z]{2,10}-\d{2,}', filename)
        code = code or (code_match.group(0).upper() if code_match else title)
        token = uuid.uuid4().hex
        with self.local_video_lock:
            if len(self.local_video_tokens) >= 64:
                self.local_video_tokens.pop(next(iter(self.local_video_tokens)))
            self.local_video_tokens[token] = file_path
        player_url = f'http://127.0.0.1:{proxy_port}/local_player?token={token}&code={urllib.parse.quote(code)}'
        return {'success': True, 'player_url': player_url, 'url': player_url, 'code': code, 'title': title, 'is_local': True,
                'file_path': file_path}

    def prepare_local_video(self, file_path):
        return self._prepare_local_video(file_path)

    def get_download_playback(self, job_id):
        result = self.download_manager.get_completed_file(job_id)
        if not result.get('success'):
            return result
        return self._prepare_local_video(result['file_path'], result.get('code'), result.get('title'))

    def get_local_video_path(self, token):
        with self.local_video_lock:
            return self.local_video_tokens.get(token)

    def get_local_video_mime(self, token):
        file_path = self.get_local_video_path(token)
        if not file_path:
            return 'application/octet-stream'
        extension = os.path.splitext(file_path)[1].lower()
        known_types = {'.mkv': 'video/x-matroska', '.ts': 'video/mp2t', '.3gp': 'video/3gpp'}
        return known_types.get(extension) or mimetypes.guess_type(file_path)[0] or 'application/octet-stream'

    def delete_download_file(self, job_id):
        return self.download_manager.delete_download_file(job_id)

    def start_download(self, job_id, format_id=''):
        return self.download_manager.start_download(job_id, format_id)

    def retry_download(self, job_id):
        return self.download_manager.retry_download(job_id)

    def cancel_download(self, job_id):
        return self.download_manager.cancel_download(job_id)

    def remove_download(self, job_id):
        return self.download_manager.remove_download(job_id)

    def open_download_folder(self):
        return self.download_manager.open_download_folder()

    def toggle_devtools(self):
        pass

    def get_cached_metadata(self, ccodes):
        res = {}
        for c in ccodes:
            cl = c.lower()
            if cl in AVWIKI_CACHE:
                entry = AVWIKI_CACHE[cl]
                if isinstance(entry, dict):
                    entry = dict(entry, actress=clean_actress_value(entry.get('actress')))
                res[cl] = entry
                res[c] = entry
            elif cl in self.__dict__.get('_actress_lookup_done', ()):
                entry = {"actress": "未知", "title": None, "japanese_title": None, "date": ""}
                res[cl] = entry
                res[c] = entry
        return res

    def get_metadata(self, ccode):
        res = fetch_metadata_info(ccode, self)
        return res if res else {"actress": "未知", "title": None}

    def resolve_unknown_actresses(self, ccodes, limit=24):
        """Fetch actress names for codes that have no usable name yet; results are cached."""
        attempted = self.__dict__.setdefault('_actress_resolve_attempted', set())
        pending = []
        for raw in ccodes or []:
            code = clean_code(str(raw or '')).upper()
            key = code.lower()
            if not code or key in attempted or code.startswith(('FC2', 'HANIME-', 'HUANGGUO', 'SUPJAV-')):
                continue
            cached = AVWIKI_CACHE.get(key) or {}
            if clean_actress_value(cached.get('actress')) not in ('未知', '素人'):
                continue
            attempted.add(key)
            pending.append(code)
            if len(pending) >= max(1, min(int(limit or 24), 40)):
                break

        def resolve(code):
            try:
                meta = fetch_metadata_info(code, self) or {}
                return code, clean_actress_value(meta.get('actress'))
            except Exception as error:
                safe_print(f"Resolve actress failed for {code}: {error}")
                return code, '未知'

        found = {}
        if pending:
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                for code, actress in executor.map(resolve, pending):
                    if actress not in ('未知', '素人'):
                        found[code] = actress
        # Include names that were already cached so the caller can update every row.
        for raw in ccodes or []:
            code = clean_code(str(raw or '')).upper()
            if code and code not in found:
                cached = clean_actress_value((AVWIKI_CACHE.get(code.lower()) or {}).get('actress'))
                if cached not in ('未知', '素人'):
                    found[code] = cached
        return {'success': True, 'actresses': found, 'resolved': len(pending)}

    def get_favorite_actress_videos(self, terms, page=1):
        """Search every platform for one favorite actress (name plus aliases)."""
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            page = 1
        names = []
        for term in terms or []:
            for name in actress_search_terms(term, limit=4):
                if name not in names:
                    names.append(name)
        names = names[:3]
        if not names:
            return {'success': False, 'videos': [], 'has_next': False}
        keys = {name_key(name) for name in names}
        title_keys = [key for key in keys if len(key) >= 3]

        def matches(video):
            for group in parse_performers(video.get('actress')):
                if keys & {name_key(n) for n in [group['name'], *group['aliases']]}:
                    return True
            labels = [video.get('title'), video.get('japanese_title'), *(video.get('search_labels') or [])]
            text = name_key(' '.join(str(label) for label in labels if label))
            return any(key in text for key in title_keys)

        rows, has_next, any_success = {}, False, False
        for name in names:
            try:
                result = self.search_all_platforms(name, page) or {}
            except Exception as error:
                safe_print(f"Favorite actress search failed for {name}: {error}")
                continue
            any_success = True
            if int(result.get('total_pages') or 1) > page:
                has_next = True
            for video in result.get('videos') or []:
                code = clean_code(video.get('code')).upper()
                if not code or code in rows or not matches(video):
                    continue
                video['code'] = code
                video['actress'] = clean_actress_value(video.get('actress'))
                rows[code] = video
        return {'success': any_success, 'videos': list(rows.values()), 'has_next': has_next}

    def request_actress_async(self, ccode):
        # Check cache first — return immediately if already available
        ccode_lower = ccode.lower().strip()
        if ccode_lower in AVWIKI_CACHE:
            return True
        inflight = self.__dict__.setdefault('_actress_lookup_inflight', set())
        gate = self.__dict__.setdefault('_actress_lookup_gate', threading.BoundedSemaphore(4))
        if ccode_lower in inflight:
            return True
        inflight.add(ccode_lower)
        def background_fetch():
            # Wait for browser context to be ready, but with shorter intervals
            for _ in range(20):
                if self.browser_context or sys.is_finalizing():
                    break
                time.sleep(0.3)
            try:
                with gate:  # every listing card is verified now; keep the sources from being flooded
                    fetch_metadata_info(ccode, self, priority=10)
            finally:
                inflight.discard(ccode_lower)
                # Let polling cards settle even when no source knew this code.
                self.__dict__.setdefault('_actress_lookup_done', set()).add(ccode_lower)
        threading.Thread(target=background_fetch, daemon=True).start()
        return True

    def get_preview_data(self, url):
        if not url: return ""
        import base64
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        req = urllib.request.Request(url, headers=headers)
        try:
            data = urllib.request.urlopen(req, timeout=10).read()
            encoded = base64.b64encode(data).decode('utf-8')
            return f"data:video/mp4;base64,{encoded}"
        except Exception as e:
            safe_print("Preview fetch error:", e)
            return ""

    def cleanup_stale_favorites_temp_files(self, data_dir):
        active_mtime = None
        try:
            with open(self.data_path, 'r', encoding='utf-8') as f:
                active_is_valid = isinstance(json.load(f), list)
            if active_is_valid:
                active_mtime = os.path.getmtime(self.data_path)
        except (OSError, ValueError, json.JSONDecodeError):
            pass

        stale_before = time.time() - 3600
        temp_pattern = re.compile(r'^Favorites\.json\.\d+\.\d+\.tmp$')
        try:
            filenames = os.listdir(data_dir)
        except OSError:
            return

        for filename in filenames:
            if not temp_pattern.fullmatch(filename):
                continue

            temp_path = os.path.join(data_dir, filename)
            try:
                temp_mtime = os.path.getmtime(temp_path)
            except OSError:
                continue
            if temp_mtime >= stale_before:
                continue

            is_valid_snapshot = False
            try:
                with open(temp_path, 'r', encoding='utf-8') as f:
                    is_valid_snapshot = isinstance(json.load(f), list)
            except Exception:
                pass

            if is_valid_snapshot and (active_mtime is None or temp_mtime > active_mtime):
                continue

            try:
                os.remove(temp_path)
            except OSError as e:
                safe_print(f"Favorites temp cleanup failed for {temp_path}: {e}")

    def save_videos(self, new_data):
        with self.save_lock:
            cleaned_data = []
            for item in new_data:
                c_item = dict(item)
                if 'actress' in c_item:
                    c_item['actress'] = clean_actress_value(c_item.get('actress'))
                img = c_item.get('img', '')
                while img and '/local_image?' in img:
                    try:
                        parsed = urllib.parse.urlparse(img)
                        qs = urllib.parse.parse_qs(parsed.query)
                        if 'fallback' in qs:
                            img = qs['fallback'][0]
                        else:
                            break
                    except Exception:
                        break
                c_item['img'] = img
                cleaned_data.append(c_item)
            self.data = cleaned_data
            subtitle_manager = getattr(self, 'subtitle_manager', None)
            if subtitle_manager:
                try:
                    subtitle_manager.sync_favorites(cleaned_data)
                except Exception as error:
                    safe_print(f"Subtitle sync failed: {error}")
            try:
                paths_to_save = [self.data_path]
                # In development mode, also save to main/Favorites.json if self.data_path is different
                if not hasattr(sys, 'frozen'):
                    curr_file = globals().get('__file__', sys.argv[0] if sys.argv else '.')
                    base_dir = os.path.dirname(os.path.abspath(curr_file))
                    dev_path = os.path.join(base_dir, 'Favorites.json')
                    if os.path.abspath(dev_path) != os.path.abspath(self.data_path):
                        paths_to_save.append(dev_path)
                    
                    # Also save to main/dist/JApp/Favorites.json if it exists and is different
                    dist_japp_path = os.path.join(base_dir, 'dist', 'JApp', 'Favorites.json')
                    if os.path.exists(os.path.dirname(dist_japp_path)) and os.path.abspath(dist_japp_path) != os.path.abspath(self.data_path) and os.path.abspath(dist_japp_path) != os.path.abspath(dev_path):
                        paths_to_save.append(dist_japp_path)
                
                for path in paths_to_save:
                    dir_name = os.path.dirname(path)
                    if dir_name:
                        os.makedirs(dir_name, exist_ok=True)
                    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
                    try:
                        with open(tmp_path, 'w', encoding='utf-8') as f:
                            json.dump(self.data, f, ensure_ascii=False, indent=2)
                        
                        if os.path.exists(path):
                            backup_dir = os.path.join(dir_name, '.backups')
                            os.makedirs(backup_dir, exist_ok=True)
                            base_name = os.path.basename(path)
                            import shutil
                            for i in range(4, 0, -1):
                                old_bk = os.path.join(backup_dir, f"{base_name}.bak{i}")
                                new_bk = os.path.join(backup_dir, f"{base_name}.bak{i+1}")
                                if os.path.exists(old_bk):
                                    try: os.replace(old_bk, new_bk)
                                    except: pass
                            try:
                                shutil.copy2(path, os.path.join(backup_dir, f"{base_name}.bak1"))
                            except: pass
                        
                        for attempt in range(5):
                            try:
                                os.replace(tmp_path, path)
                                break
                            except (PermissionError, OSError) as pe:
                                if attempt < 4:
                                    time.sleep(0.1)
                                else:
                                    safe_print(f"Save replace failed for {path}: {pe}")
                    finally:
                        if os.path.exists(tmp_path):
                            try:
                                os.remove(tmp_path)
                            except OSError as e:
                                safe_print(f"Favorites temp cleanup failed for {tmp_path}: {e}")
                    
                # Synchronize Favorites.txt alongside Favorites.json
                self.export_favorites_txt(paths_to_save)
                self.sync_favorites_images_cache()
                return True
            except Exception as e:
                safe_print("Save error:", e)
                return False

    def export_favorites_txt(self, paths=None):
        try:
            lines = []
            for item in getattr(self, 'data', []):
                code = item.get('code') or item.get('raw') or ''
                if not code:
                    continue
                actress = item.get('actress') or '未知'
                
                # Extract joined date as YYYY-MM-DD
                rel = str(item.get('relative_time') or '')
                up = str(item.get('upload_date') or '')
                date_str = None
                
                m_join = re.search(r'加入日期[:：]?\s*(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', rel)
                if m_join:
                    date_str = f"{m_join.group(1)}-{int(m_join.group(2)):02d}-{int(m_join.group(3)):02d}"
                elif up:
                    m_up = re.search(r'(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', up)
                    if m_up:
                        date_str = f"{m_up.group(1)}-{int(m_up.group(2)):02d}-{int(m_up.group(3)):02d}"
                if not date_str:
                    m_rel = re.search(r'(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', rel)
                    if m_rel:
                        date_str = f"{m_rel.group(1)}-{int(m_rel.group(2)):02d}-{int(m_rel.group(3)):02d}"
                if not date_str:
                    date_str = time.strftime("%Y-%m-%d")
                    
                lines.append(f"{date_str}_{code}_{actress}")
                
            txt_content = "\n".join(lines) + "\n"
            
            target_dirs = set()
            if paths:
                for p in paths:
                    d = os.path.dirname(os.path.abspath(p))
                    if d: target_dirs.add(d)
            else:
                d1 = os.path.dirname(os.path.abspath(self.data_path))
                if d1: target_dirs.add(d1)
                curr_file = globals().get('__file__', sys.argv[0] if sys.argv else '.')
                base_dir = os.path.dirname(os.path.abspath(curr_file))
                target_dirs.add(base_dir)
                dist_dir = os.path.join(base_dir, 'dist', 'JApp')
                if os.path.exists(dist_dir):
                    target_dirs.add(dist_dir)
                    
            for d in target_dirs:
                out_txt = os.path.join(d, 'Favorites.txt')
                try:
                    with open(out_txt, 'w', encoding='utf-8') as tf:
                        tf.write(txt_content)
                except Exception as ex:
                    safe_print(f"Error writing Favorites.txt to {out_txt}: {ex}")
                    
            # 非同步更新：加入配信開始日與片名的豐富版本
            threading.Thread(
                target=self._export_favorites_txt_enriched,
                args=(list(target_dirs),),
                daemon=True
            ).start()
        except Exception as e:
            safe_print("export_favorites_txt error:", e)

    def _fetch_avwiki_release_info(self, code):
        """從 av-wiki.net 取得配信開始日與作品タイトル。"""
        if not code:
            return None, None
        ccode_lower = code.lower()
        avwiki_url = f"https://av-wiki.net/{ccode_lower}/"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
            'Accept-Language': 'ja,zh-TW;q=0.9'
        }
        release_date = None
        series_title = None
        try:
            req = urllib.request.Request(avwiki_url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as resp:
                html = resp.read().decode('utf-8', errors='ignore')
            # av-wiki 使用 <dl><dt>...key...<dd>...value 結構
            # 抓配信開始日
            m_date = re.search(
                r'<dt>配信開始日</dt>\s*<dd>([\d\-/]+)</dd>',
                html
            )
            if m_date:
                release_date = m_date.group(1).strip()
            # 抓作品タイトル（片名）
            m_title = re.search(
                r'<dt>作品タイトル</dt>\s*<dd>(.*?)</dd>',
                html,
                re.DOTALL
            )
            if m_title:
                series_title = re.sub(r'<[^>]+>', '', m_title.group(1)).strip()
            # 備援：從 title tag 抽取片名
            if not series_title:
                m_pg_title = re.search(r'<title>(.*?)</title>', html, re.IGNORECASE | re.DOTALL)
                if m_pg_title:
                    pg_title = m_pg_title.group(1)
                    m_s = re.search(r'[\uff1a：](.+?)(?:に出てる|$)', pg_title)
                    if m_s:
                        series_title = re.sub(r'\s+', ' ', m_s.group(1)).strip()
        except Exception:
            pass
        return release_date, series_title

    def _export_favorites_txt_enriched(self, target_dirs):
        """背景執行：逐條查詢 av-wiki 補充資訊後，以豐富格式重寫 Favorites.txt。"""
        if not self.data:
            return
        try:
            lines = []
            for item in self.data:
                code = item.get('code') or item.get('raw') or ''
                if not code:
                    continue
                actress = item.get('actress') or '未知'
                
                rel = str(item.get('relative_time') or '')
                up = str(item.get('upload_date') or '')
                date_str = None
                
                m_join = re.search(r'加入日期[:：]?\s*(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', rel)
                if m_join:
                    date_str = f"{m_join.group(1)}-{int(m_join.group(2)):02d}-{int(m_join.group(3)):02d}"
                elif up:
                    m_up = re.search(r'(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', up)
                    if m_up:
                        date_str = f"{m_up.group(1)}-{int(m_up.group(2)):02d}-{int(m_up.group(3)):02d}"
                if not date_str:
                    m_rel = re.search(r'(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', rel)
                    if m_rel:
                        date_str = f"{m_rel.group(1)}-{int(m_rel.group(2)):02d}-{int(m_rel.group(3)):02d}"
                if not date_str:
                    date_str = time.strftime("%Y-%m-%d")
                
                # 不抓 FC2 的 av-wiki 資料（通常無法命中）
                release_date = None
                series_title = None
                if not str(code).upper().startswith("FC2"):
                    release_date, series_title = self._fetch_avwiki_release_info(code)
                    time.sleep(0.15)  # 禮貌延遲
                
                parts = [date_str, code, actress]
                if release_date:
                    parts.append(release_date)
                if series_title:
                    parts.append(series_title)
                lines.append("_".join(parts))
                
            txt_content = "\n".join(lines) + "\n"
            for d in target_dirs:
                if not d:
                    continue
                out_txt = os.path.join(d, 'Favorites.txt')
                try:
                    with open(out_txt, 'w', encoding='utf-8') as tf:
                        tf.write(txt_content)
                except Exception as ex:
                    safe_print(f"Error writing enriched Favorites.txt to {out_txt}: {ex}")
            safe_print(f"Favorites.txt enriched export complete. {len(lines)} entries written.")
        except Exception as e:
            safe_print(f"_export_favorites_txt_enriched error: {e}")

    def download_image_to_cache(self, code, img_url):
        if not img_url or 'unsplash' in img_url or '/local_image?' in img_url:
            return
        cache_path = os.path.join(self.img_cache_dir, code)
        if os.path.exists(cache_path):
            sz = os.path.getsize(cache_path)
            if sz != 15705 and sz > 1024:
                return
            else:
                try: os.remove(cache_path)
                except: pass
        
        os.makedirs(self.img_cache_dir, exist_ok=True)
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Referer': 'https://123av.com/'
        }
        if 'tktube' in img_url or 'tkcdns' in img_url:
            headers['Referer'] = 'https://tktube.com/'
            
        try:
            req = urllib.request.Request(img_url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
                if len(data) != 15705 and len(data) > 1024:
                    with open(cache_path, 'wb') as f:
                        f.write(data)
                    safe_print(f"[ImgCache] Downloaded cache for {code} ({len(data)} bytes)")
        except Exception as e:
            safe_print(f"[ImgCache] Failed to download {img_url} for {code}: {e}")

    def capture_missing_cover(self, code):
        if not code: return None
        try:
            from scrapers.av123 import Av123Scraper
            from utils.helpers import clean_code, get_123av_url
            
            scraper = Av123Scraper(self)
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36', 'Referer': 'https://123av.com/'}
            
            ccode = clean_code(code)
            m_fc2 = re.search(r'FC2.*?(\d+)', str(code), re.I)
            kw = m_fc2.group(1) if m_fc2 else ccode
            search_u = f'https://123av.com/tw/search?keyword={urllib.parse.quote(kw)}'
            req = urllib.request.Request(search_u, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                html = resp.read().decode('utf-8', errors='ignore')
            res = scraper.parse_list(html, search_u)
            vids = res.get('videos', [])
            matched_vid = None
            if vids:
                if m_fc2:
                    num = m_fc2.group(1)
                    for v in vids:
                        if num in v.get('code', '') or num in v.get('url', ''):
                            matched_vid = v
                            break
                if not matched_vid:
                    for v in vids:
                        if clean_code(v.get('code', '')).upper() == ccode.upper():
                            matched_vid = v
                            break
                if not matched_vid:
                    matched_vid = vids[0]
            
            cover_img = matched_vid.get('img') if matched_vid else None
            matched_url = matched_vid.get('url') if matched_vid else None
            matched_prev = matched_vid.get('preview') if matched_vid else ''
            
            if not cover_img:
                direct_u = get_123av_url(code)
                try:
                    req_d = urllib.request.Request(direct_u, headers=headers)
                    with urllib.request.urlopen(req_d, timeout=8) as resp_d:
                        p_html = resp_d.read().decode('utf-8', errors='ignore')
                    m_p = re.search(r'poster=([^\'\"&]+)', p_html)
                    if m_p:
                        cover_img = urllib.parse.unquote(m_p.group(1))
                        matched_url = direct_u
                except Exception:
                    pass
            
            if cover_img and 'unsplash' not in cover_img:
                self.download_image_to_cache(code, cover_img)
                for it in self.data:
                    if it.get('code') == code or clean_code(it.get('code', '')) == ccode:
                        it['img'] = cover_img
                        if matched_url: it['url'] = matched_url
                        if matched_prev: it['preview'] = matched_prev
                        break
                return cover_img
        except Exception as e:
            safe_print(f"[ImgCache] Failed to capture cover for {code}: {e}")
        return None

    def sync_favorites_images_cache(self):
        try:
            os.makedirs(self.img_cache_dir, exist_ok=True)
            active_codes = set()
            code_to_url = {}
            for item in self.data:
                code = item.get('code')
                if code:
                    active_codes.add(code)
                    code_to_url[code] = item.get('img')
                    
            if os.path.exists(self.img_cache_dir):
                for file in os.listdir(self.img_cache_dir):
                    file_path = os.path.join(self.img_cache_dir, file)
                    if os.path.isfile(file_path) and file not in active_codes:
                        try:
                            os.remove(file_path)
                            safe_print(f"[ImgCache] Removed obsolete cache file for {file}")
                        except Exception as e:
                            pass
                        
            def download_worker():
                has_updates = False
                for code in active_codes:
                    if sys.is_finalizing(): break
                    cache_path = os.path.join(self.img_cache_dir, code)
                    needs_dl = (not os.path.exists(cache_path)) or (os.path.getsize(cache_path) <= 1024) or (os.path.getsize(cache_path) == 15705)
                    if needs_dl:
                        raw_img_url = code_to_url.get(code, '')
                        if raw_img_url and 'unsplash' not in raw_img_url and '/local_image?' not in raw_img_url:
                            self.download_image_to_cache(code, raw_img_url)
                        else:
                            new_img = self.capture_missing_cover(code)
                            if new_img:
                                has_updates = True
                        time.sleep(0.3)
                if has_updates and not sys.is_finalizing():
                    self.save_videos(self.data)
                        
            threading.Thread(target=download_worker, daemon=True).start()
        except Exception as e:
            safe_print(f"[ImgCache] sync error: {e}")

    def recapture_video_info(self, raw_code, target_uncensored=True):
        if not raw_code:
            return None
        ccode = clean_code(raw_code).upper()
        if not ccode:
            return None
            
        c_lower = ccode.lower()
        is_fc2 = "FC2" in ccode or "fc2" in c_lower
        
        # 1. Target Uncensored-leaked first if requested and not FC2
        if target_uncensored and not is_fc2:
            uncensored_res = self.detect_uncensored_leaked(ccode)
            if uncensored_res and uncensored_res.get("url"):
                meta = fetch_metadata_info(ccode, self, only_cache=True)
                actress = meta.get("actress", "未知") if meta else "未知"
                if actress == "未知":
                    actress = parse_actress_from_title(uncensored_res.get("title", ""), ccode)
                img = uncensored_res.get("img", "")
                if img and 'unsplash' not in img:
                    self.download_image_to_cache(ccode, img)
                return {
                    "raw": raw_code,
                    "clean": c_lower,
                    "code": ccode,
                    "url": uncensored_res["url"],
                    "img": img,
                    "preview": uncensored_res.get("preview", ""),
                    "found": True,
                    "type": "無碼破解版",
                    "actress": actress,
                    "title": uncensored_res.get("title", ""),
                    "japanese_title": meta.get("japanese_title") if meta else uncensored_res.get("title", "")
                }

        # 2. Search across platforms for best available version
        search_results = self.search_all_platforms(ccode)
        videos = search_results.get("videos", [])
        matches = [v for v in videos if clean_code(v.get("code", "")).upper() == ccode]
        
        best = None
        if matches:
            for m in matches:
                if m.get("type") == "無碼破解版":
                    best = m
                    break
                elif m.get("type") == "FC2":
                    best = m
            if not best:
                best = matches[0]
                
        # 3. Direct probe on 123av if search didn't find it
        if not best:
            from utils.helpers import get_123av_url
            constructed_url = get_123av_url(ccode)
            item_type = "FC2" if is_fc2 else "一般"
            actress_name = "素人" if is_fc2 else "未知"
            cover_img = ""
            preview_img = ""
            jp_title = ""
            
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
                'Referer': 'https://123av.com/'
            }
            try:
                req_page = urllib.request.Request(constructed_url, headers=headers)
                with urllib.request.urlopen(req_page, timeout=6) as resp_p:
                    if resp_p.status == 200:
                        p_html = resp_p.read().decode('utf-8', errors='ignore')
                        m_poster = re.search(r'poster=([^\'"&\\<>]+)', p_html)
                        if m_poster:
                            cover_img = urllib.parse.unquote(m_poster.group(1)).split('\\')[0].split('"')[0].strip()
                        m_prev = re.search(r'data-preview=[\'"]([^\'"]+)[\'"]', p_html)
                        if m_prev:
                            preview_img = m_prev.group(1)
                        m_title = re.search(r'<title>(.*?)</title>', p_html, re.I | re.S)
                        if m_title:
                            jp_title = m_title.group(1).split(' - 123AV')[0].strip()
            except Exception:
                pass
                
            meta_info = fetch_metadata_info(ccode, self, only_cache=True)
            if meta_info:
                if meta_info.get("actress") and meta_info["actress"] != "未知":
                    actress_name = meta_info["actress"]
                if not cover_img and meta_info.get("cover"):
                    cover_img = meta_info["cover"]
                if not jp_title:
                    jp_title = meta_info.get("japanese_title") or meta_info.get("title") or ""
                    
            if actress_name == "未知" and jp_title:
                parsed_a = parse_actress_from_title(jp_title, ccode)
                if parsed_a != "未知":
                    actress_name = parsed_a
                    
            if cover_img and 'unsplash' not in cover_img:
                self.download_image_to_cache(ccode, cover_img)
                
            best = {
                "raw": raw_code,
                "clean": c_lower,
                "code": ccode,
                "url": constructed_url,
                "img": cover_img,
                "preview": preview_img,
                "found": True,
                "type": item_type,
                "actress": actress_name,
                "title": jp_title,
                "japanese_title": jp_title
            }
            
        if best:
            if not best.get("img") and best.get("cover"):
                best["img"] = best["cover"]
            if not best.get("preview") and best.get("cover"):
                best["preview"] = best["cover"]
            if best.get("img") and 'unsplash' not in best.get("img"):
                self.download_image_to_cache(ccode, best["img"])
                
        return best

    def fetch_video_info(self, raw_code):
        return self.recapture_video_info(raw_code, target_uncensored=True)

    @staticmethod
    def _favorite_has_video_url(item):
        url = str(item.get("url") or "").strip()
        try:
            parts = urllib.parse.urlsplit(url)
            return (
                parts.scheme in ("http", "https")
                and bool(parts.hostname)
                and bool(parts.path.strip("/"))
                and "s" not in urllib.parse.parse_qs(parts.query)
                and not parts.path.lower().startswith("/tw/v/fc2ppv-")
            )
        except ValueError:
            return False

    def migrate_legacy_favorites(self):
        if not getattr(self, 'data', None):
            return 0
            
        safe_print("Favorites Migrator: Checking for outdated/legacy format entries in favorites...")
        migrated_count = 0
        changed = False
        
        for idx in range(len(self.data)):
            item = self.data[idx]
            is_legacy = False
            raw_code = ""
            
            if isinstance(item, str):
                is_legacy = True
                raw_code = item.strip()
            elif isinstance(item, dict):
                raw_code = item.get("code") or item.get("raw") or item.get("clean") or ""
                if not raw_code and item.get("url"):
                    m = re.search(r'/v/([a-zA-Z0-9_\-]+)', item["url"])
                    if m: raw_code = m.group(1)
                
                needed_keys = ["raw", "clean", "code", "url", "img", "found", "type", "actress"]
                if any(k not in item for k in needed_keys):
                    is_legacy = True
                elif not self._favorite_has_video_url(item):
                    is_legacy = True
            else:
                continue
                
            if sys.is_finalizing():
                break
            if is_legacy and raw_code:
                ccode = clean_code(raw_code).upper()
                try:
                    recaptured = self.recapture_video_info(raw_code, target_uncensored=True)
                except (RuntimeError, Exception) as e:
                    if sys.is_finalizing():
                        break
                    safe_print(f"Migration error for {raw_code}: {e}")
                    recaptured = None
                if recaptured:
                    existing = item if isinstance(item, dict) else {}
                    valid_source = self._favorite_has_video_url(existing)
                    if valid_source:
                        source_url = existing["url"]
                        source_type = existing.get("type") or recaptured.get("type", "一般")
                    else:
                        source_url = recaptured.get("url") or existing.get("url", "")
                        source_type = recaptured.get("type") or existing.get("type", "一般")
                        if existing.get("type") in ("無碼破解版", "無碼", "歐美無碼", "FC2") and source_type != existing["type"]:
                            continue
                    release_date = existing.get("upload_date") or recaptured.get("upload_date")
                    today = time.strftime("%Y-%m-%d")
                    new_item = {
                        **existing,
                        "id": existing.get("id"),
                        "raw": existing.get("raw") or raw_code,
                        "clean": existing.get("clean") or ccode.lower(),
                        "code": existing.get("code") or ccode,
                        "title": existing.get("title") or recaptured.get("title") or ccode,
                        "japanese_title": existing.get("japanese_title") or recaptured.get("japanese_title") or ccode,
                        "url": source_url,
                        "img": existing.get("img") or recaptured.get("img") or "",
                        "preview": existing.get("preview") or recaptured.get("preview") or "",
                        "found": True,
                        "type": source_type,
                        "actress": existing.get("actress") or recaptured.get("actress") or "未知",
                        "upload_date": release_date or today,
                        "relative_time": existing.get("relative_time") or f"加入日期: {today}",
                        "favorited_at": existing.get("favorited_at") or release_date or today,
                    }
                    if source_url != existing.get("url"):
                        new_item["source_urls"] = source_urls(recaptured)
                    
                    self.data[idx] = new_item
                    migrated_count += 1
                    changed = True
                    safe_print(f"Favorites Migrator: Modernized [{ccode}] -> {new_item['type']} ({new_item['url']})")
                time.sleep(0.3)
                    
        if changed and not sys.is_finalizing():
            safe_print(f"Favorites Migrator: Complete! Rewrote {migrated_count} favorites to latest schema with uncensored priority.")
            self.save_videos(self.data)
            try:
                if len(webview.windows) > 0:
                    webview.windows[0].evaluate_js("if(typeof loadData === 'function') { loadData(); }")
            except Exception:
                pass
                
        return migrated_count

    def enrich_videos_with_metadata(self, videos):
        if not videos:
            return []
            
        favorite_actress = {}
        for item in self.data or []:
            name = clean_actress_value(item.get("actress"))
            if name not in ("未知", "素人"):
                favorite_actress[clean_code(item.get("code", "")).upper()] = name

        def enrich_video(v):
            v["actress"] = clean_actress_value(v.get("actress"))
            ccode = v.get("code")
            if ccode and not ccode.startswith(('HANIME-', 'HUANGGUO', 'SUPJAV-')):
                # Listing pages mix titles, tags and studio names into the performer slot, so a
                # scraped name is only a hint: the card shows a name once it comes from the
                # per-code metadata lookup (av-wiki / MissAV / JavBus cache) or the user's favorites.
                key = clean_code(ccode).upper()
                cached = AVWIKI_CACHE.get(key.lower())
                if isinstance(cached, dict):
                    v["actress"] = clean_actress_value(cached.get("actress"))
                    v["actress_verified"] = True
                elif key in favorite_actress:
                    v["actress"] = favorite_actress[key]
                    v["actress_verified"] = True
                elif not key.startswith('FC2'):
                    v["actress_verified"] = False
                meta_info = fetch_metadata_info(ccode, self, only_cache=True)
                if meta_info:
                    if meta_info.get("japanese_title"):
                        v["japanese_title"] = meta_info["japanese_title"]
                    if meta_info.get("date") and not v.get("upload_date"):
                        v["upload_date"] = meta_info["date"]
                    if meta_info.get("title") and (not v.get("title") or ccode in v.get("title")):
                        prefix = ""
                        m_prefix = re.match(r'(\[[^\]]+\])', v.get("title", ""))
                        if m_prefix: 
                            prefix = m_prefix.group(1) + " "
                        v["title"] = prefix + meta_info["title"]
            return v
            
        import concurrent.futures
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as enrich_executor:
                enriched = list(enrich_executor.map(enrich_video, videos))
        except (RuntimeError, Exception):
            enriched = [enrich_video(v) for v in videos]
        return enriched

    def _resolve_subtitle_stream(self, url):
        site = identify_media_site(url or '')
        if site and media_page_id(site, url):
            sources = resolve_media(url)
            if not sources:
                raise RuntimeError('找不到可用的影片串流。')
            source = min(sources, key=lambda item: item.height or 0)
            return register_media(source, proxy_port), {}
        return self.download_manager._resolve_source(url)

    def get_subtitle_status(self, code=None):
        return self.subtitle_manager.status(code)

    def generate_subtitle(self, code):
        return {'success': self.subtitle_manager.retry(code)}

    def get_subtitle_settings(self):
        return self.subtitle_manager.get_settings()

    def set_subtitle_settings(self, changes):
        return self.subtitle_manager.update_settings(changes)

    def get_download_settings(self):
        return self.download_manager.get_settings()

    def set_download_settings(self, changes):
        return self.download_manager.update_settings(changes)

    def _ui_settings_path(self):
        return os.path.join(get_data_path(), 'UiSettings.json')

    def get_ui_settings(self):
        try:
            with open(self._ui_settings_path(), 'r', encoding='utf-8') as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def set_ui_setting(self, key, value):
        """Persist a small UI preference (pywebview private mode clears localStorage on exit)."""
        if key not in ('auto_preview', 'sync_presets', 'auto_update_check', 'skipped_update_version'):
            return False
        data = self.get_ui_settings()
        if data.get(key) == value:
            return True
        data[key] = value
        path = self._ui_settings_path()
        if key == 'sync_presets' and os.path.isfile(path):
            # Keep the last three versions of the file before changing saved presets.
            backup_dir = os.path.join(os.path.dirname(path), '.backups')
            try:
                os.makedirs(backup_dir, exist_ok=True)
                for i in (2, 1):
                    older = os.path.join(backup_dir, f'UiSettings.json.bak{i}')
                    if os.path.exists(older):
                        os.replace(older, os.path.join(backup_dir, f'UiSettings.json.bak{i + 1}'))
                import shutil
                shutil.copy2(path, os.path.join(backup_dir, 'UiSettings.json.bak1'))
            except OSError as error:
                safe_print(f"UiSettings backup failed: {error}")
        with open(path + '.tmp', 'w', encoding='utf-8') as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(path + '.tmp', path)
        return True

    def get_media_listings(self, site):
        return [{"key": key, "label": label, "url": url} for key, (label, url) in MEDIA_LISTINGS.get(site, {}).items()]

    def search_media_site(self, site, query, page=1):
        if site not in MEDIA_LISTINGS or not str(query or '').strip():
            return {"videos": [], "total_pages": 1, "current_page": 1}
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            page = 1
        try:
            rows, total = search_site(site, str(query).strip(), page)
            proxy_media_covers(rows)
        except Exception as error:
            safe_print(f"Search {site} error: {error}")
            rows, total = [], 1
        return {"videos": rows, "total_pages": max(total, 1), "current_page": page}

    def search_all_platforms(self, query, page=1):
        if not query:
            return {"videos": [], "total_pages": 1, "current_page": 1}
            
        from utils.helpers import normalize_search_query, clean_code
        query = normalize_search_query(query)
        import urllib.parse
        encoded_query = urllib.parse.quote(query)
        
        try:
            page = int(page)
        except:
            page = 1
        if page < 1:
            page = 1

        def parse_sort_date(item):
            d = str(item.get("upload_date") or "")
            m = re.search(r'(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', d)
            if m:
                return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            rel = str(item.get("relative_time") or "")
            m2 = re.search(r'(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})', rel)
            if m2:
                return f"{m2.group(1)}-{int(m2.group(2)):02d}-{int(m2.group(3)):02d}"
            return ""

        all_videos = []
        max_total_pages = [1]
        
        if not query:
            return {"videos": [], "total_pages": 1, "current_page": page}

        # 保留各站卡片欄位，由搜尋結果合併邏輯統一處理。
        def fetch_123av():
            try:
                from scrapers.av123 import Av123Scraper
                av123 = Av123Scraper(self)
                av123_url = f"https://123av.com/tw/search?keyword={encoded_query}&page={page}"
                s, html = av123.fetch(av123_url)
                v_list = []
                if s:
                    res = av123.parse_list(html, av123_url)
                    p_tot = res.get("total_pages", 1)
                    if p_tot > max_total_pages[0]: max_total_pages[0] = p_tot
                    v_list = res.get("videos", [])
                    # 若為第1頁且有多頁，預抓第2頁以擴充搜尋豐富度
                    if page == 1 and p_tot > 1:
                        try:
                            s2, h2 = av123.fetch(f"https://123av.com/tw/search?keyword={encoded_query}&page=2")
                            if s2:
                                r2 = av123.parse_list(h2, "")
                                v_list.extend(r2.get("videos", []))
                        except Exception:
                            pass
                    # 若搜尋詞包含連字號或無連字號番號，探測變體格式
                    clean_q = clean_code(query).upper()
                    if '-' in query and clean_q != query.upper():
                        nohyphen = clean_q.replace('-', '')
                        if nohyphen != clean_q:
                            try:
                                s_alt, h_alt = av123.fetch(f"https://123av.com/tw/search?keyword={urllib.parse.quote(nohyphen)}&page={page}")
                                if s_alt:
                                    r_alt = av123.parse_list(h_alt, "")
                                    v_list.extend(r_alt.get("videos", []))
                            except Exception:
                                pass
                return v_list
            except Exception as e:
                safe_print(f"Search 123av error: {e}")
                return []

        def fetch_javmix():
            try:
                from scrapers.javmix import JavmixScraper
                javmix = JavmixScraper(self)
                jm_url = f"https://javmix.tv/?s={encoded_query}" if page == 1 else f"https://javmix.tv/page/{page}/?s={encoded_query}"
                s, html = javmix.fetch(jm_url)
                if s:
                    res = javmix.parse_list(html, jm_url)
                    p_tot = res.get("total_pages", 1)
                    if p_tot > max_total_pages[0]: max_total_pages[0] = p_tot
                    return res.get("videos", [])
            except Exception as e:
                safe_print(f"Search Javmix error: {e}")
                return []

        def fetch_javguru():
            try:
                from scrapers.javguru import JavguruScraper
                javguru = JavguruScraper(self)
                jg_url = f"https://jav.guru/?s={encoded_query}" if page == 1 else f"https://jav.guru/page/{page}/?s={encoded_query}"
                s, html = javguru.fetch(jg_url)
                if s:
                    res_items = javguru.parse_list(html, jg_url)
                    formatted = []
                    for it in res_items:
                        title_str = it.get("title") or ""
                        url_str = it.get("url") or ""
                        is_unc = any(k in title_str.lower() or k in url_str.lower() for k in ['decensored', 'uncensored', 'leaked', '無碼', '破解'])
                        formatted.append({
                            "code": it.get("code"),
                            "title": title_str,
                            "img": it.get("cover") or it.get("img") or "",
                            "preview": it.get("preview", ""),
                            "url": url_str,
                            "type": "無碼破解版" if is_unc else "歐美無碼",
                            "actress": it.get("actress", "未知"),
                            "relative_time": "最新",
                            "upload_date": ""
                        })
                    return formatted
            except Exception as e:
                safe_print(f"Search JavGuru error: {e}")
                return []

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            legacy = [executor.submit(fetch) for fetch in (fetch_123av, fetch_javmix, fetch_javguru)]
            additional = [executor.submit(search_site, site, query, page) for site in PUBLIC_MEDIA_SITES]
            for task in legacy:
                try:
                    all_videos.extend(task.result() or [])
                except Exception as error:
                    safe_print(f"Search aggregation error: {error}")
            for task in additional:
                try:
                    rows, total = task.result()
                    all_videos.extend(rows)
                    max_total_pages[0] = max(max_total_pages[0], total)
                except Exception as error:
                    safe_print(f"Source search error: {error}")

        combined = merge_search_results(all_videos)
        combined = self.enrich_videos_with_metadata(combined)
        combined = rank_search_results(combined, query, parse_sort_date)

        return {
            "videos": combined,
            "total_pages": max(max_total_pages[0], 1),
            "current_page": page
        }

    def fetch_tktube_info(self, ccode):
        tktube_url = f"https://tktube.com/zh/search/{ccode}/"
        success, html = fetch_html_content(tktube_url)
        if success:
            res = self.parse_tktube_html(html, ccode)
            if res: return res
            
        tktube_url_2 = f"https://tktube.com/zh/search/{ccode.replace('-', '--')}/"
        success, html = fetch_html_content(tktube_url_2)
        if success:
            res = self.parse_tktube_html(html, ccode)
            if res: return res
            
        tktube_url_3 = f"https://tktube.com/zh/search/?q={ccode}"
        success, html = fetch_html_content(tktube_url_3)
        if success:
            res = self.parse_tktube_html(html, ccode)
            if res: return res
            
        return None

    def parse_tktube_html(self, html, ccode):
        best_uncensored = None
        best_normal = None
        uncensored_keywords = ["馬賽克破壞", "破除馬賽克", "馬賽克解除", "去馬賽克", "無修正", "無碼", "破解", "解除馬賽克", "破壞版"]
        
        blocks = html.split('<div class="item')[1:]
        for block in blocks:
            href_m = re.search(r'href="([^"]+)"', block)
            if not href_m: continue
            video_url = href_m.group(1)
            
            title_m = re.search(r'alt="([^"]+)"', block)
            if not title_m:
                title_m = re.search(r'<strong class="title">\s*(.*?)\s*</strong>', block, re.DOTALL)
            title = title_m.group(1).strip() if title_m else ""
            
            img_url = ""
            for attr in ["data-original", "data-src", "src"]:
                img_m = re.search(attr + r'="([^"]+)"', block)
                if img_m and img_m.group(1) and not any(x in img_m.group(1) for x in ["placeholder", "clear.gif", "transparent"]):
                    img_url = img_m.group(1)
                    break
            if not img_url:
                img_m = re.search(r'src="([^"]+)"', block)
                img_url = img_m.group(1) if img_m else ""
            
            preview_m = re.search(r'data-preview="([^"]+)"', block)
            preview_url = preview_m.group(1) if preview_m else ""
            
            if video_url.startswith('/'):
                video_url = "https://tktube.com" + video_url
                
            lower_title = title.lower()
            lower_url = video_url.lower()
            
            if ccode in lower_title or ccode.replace("-", "") in lower_title or ccode in lower_url or ccode.replace("-", "") in lower_url:
                is_uncensored = any(kw in lower_title for kw in uncensored_keywords)
                video_data = {
                    "url": video_url,
                    "img": img_url,
                    "preview": preview_url,
                    "type": "無碼破解版" if is_uncensored else "正常版"
                }
                if is_uncensored:
                    if not best_uncensored:
                        best_uncensored = video_data
                else:
                    if not best_normal:
                        best_normal = video_data
                        
        if best_uncensored:
            return best_uncensored
        if best_normal:
            return best_normal
        return None

    def _merge_video_entries(self, v1, v2):
        actress1 = v1.get("actress", "未知")
        actress2 = v2.get("actress", "未知")
        
        def is_valid_actress(name):
            if not name: return False
            return name.strip() not in ["", "未知", "未知女優", "新加入", "女優", "None", "undefined"]
            
        final_actress = actress1
        if not is_valid_actress(actress1) and is_valid_actress(actress2):
            final_actress = actress2
        elif is_valid_actress(actress1) and is_valid_actress(actress2):
            names = set(a.strip() for a in actress1.split(",") + actress2.split(","))
            final_actress = ", ".join(sorted(names))
            
        cover = v1.get("cover") or v1.get("img") or v2.get("cover") or v2.get("img") or ""
        preview = v1.get("preview") or v2.get("preview") or ""
        url = v1.get("url") or v2.get("url") or ""
        v_type = v1.get("type") or v2.get("type") or "正常版"
        
        if v1.get("type") == "無碼破解版" or v2.get("type") == "無碼破解版":
            v_type = "無碼破解版"
        elif v1.get("type") == "FC2" or v2.get("type") == "FC2":
            v_type = "FC2"
            
        return {
            "code": v1.get("code") or v2.get("code"),
            "title": v1.get("title") or v2.get("title"),
            "cover": cover,
            "preview": preview,
            "url": url,
            "type": v_type,
            "actress": clean_actress_value(final_actress),
            "relative_time": v1.get("relative_time") or v2.get("relative_time"),
            "upload_date": v1.get("upload_date") or v2.get("upload_date")
        }

    def get_favorite_filter_page(self, base_url, page=1):
        try:
            page = int(page)
            target = urllib.parse.urlsplit(base_url)
        except (TypeError, ValueError):
            return {"success": False}
        scrapers = {
            '123av.com': Av123Scraper,
            'javmix.tv': JavmixScraper,
            'jav.guru': JavguruScraper,
            'njav.tv': NjavScraper,
        }
        if (page < 1 or target.scheme != 'https' or target.netloc not in scrapers):
            return {"success": False}
        params = [(key, value) for key, value in urllib.parse.parse_qsl(target.query) if key != 'page']
        path = target.path
        if target.hostname in ('javmix.tv', 'jav.guru'):
            path = re.sub(r'/page/\d+/?$', '/', path).rstrip('/') + '/'
            if page > 1:
                path += f'page/{page}/'
        elif page > 1:
            params.append(('page', page))
        url = target._replace(path=path, query=urllib.parse.urlencode(params), fragment='').geturl()
        scraper = scrapers[target.hostname](self)
        success, markup = scraper.fetch(url)
        if not success:
            return {"success": False}
        parsed = scraper.parse_list(markup, url)
        rows = parsed.get('videos', []) if isinstance(parsed, dict) else parsed
        rows = self.enrich_videos_with_metadata(rows or [])
        return {"success": True, "videos": rows, "has_next": catalog_has_next(markup, url, page)}

    def get_home_videos(self, url=None):
        if not url:
            url = "https://123av.com/tw/new"
            
        page_num = 1
        page_match = re.search(r'[?&]page=(\d+)', url)
        if page_match:
            page_num = int(page_match.group(1))
            
        listing_site = identify_media_site(url)
        if listing_site in MEDIA_LISTINGS:
            base_url = re.sub(r'[?&]page=\d+', '', url).rstrip('?').rstrip('&')
            try:
                rows, total = list_media_site(listing_site, base_url, page_num)
                proxy_media_covers(rows)
            except Exception as error:
                safe_print(f"Listing {listing_site} error: {error}")
                return {"videos": [], "total_pages": 1, "current_page": page_num}
            return {"videos": rows, "total_pages": total, "current_page": page_num}

        if "123av.com" in url:
            clean_url = re.sub(r'[?&]page=\d+', '', url).rstrip('?').rstrip('&')
            connector = "&" if "?" in clean_url else "?"
            target_url = f"{clean_url}{connector}page={page_num}" if page_num > 1 else clean_url
            
            scraper = Av123Scraper(self)
            # While 123av is known to be down, go straight to the fallback instead of waiting.
            success, html = (False, '') if av123_known_down() else scraper.fetch(target_url)
            if success:
                res = scraper.parse_list(html, target_url)
                if res.get("videos"):
                    mark_av123_reachable(True)
                    self.enrich_videos_with_metadata(res.get("videos", []))
                    return res
            mark_av123_reachable(False)
            # 123av sometimes stops answering (Cloudflare 522). Show the matching Javmix listing
            # instead of an empty tab, and say so.
            fallback = javmix_fallback_url(clean_url, page_num)
            if fallback:
                ok, jm_html = JavmixScraper(self).fetch(fallback)
                if ok:
                    res = JavmixScraper(self).parse_list(jm_html, fallback)
                    videos = tidy_javmix_rows(res.get("videos", []))
                    if videos:
                        self.enrich_videos_with_metadata(videos)
                        return {"videos": videos, "total_pages": res.get("total_pages") or page_num,
                                "current_page": page_num, "source_fallback": "javmix",
                                "notice": "123av 目前無法連線（站方伺服器沒有回應），暫時改用 Javmix 的列表"}
            return {"videos": [], "total_pages": 1, "current_page": page_num, "error": "source_unreachable",
                    "notice": "123av 目前無法連線（站方伺服器沒有回應），備用來源也沒有取得影片，請稍後再試"}
            
        elif "javmix.tv" in url:
            # We must map page_num to javmix's URL format
            if page_num > 1:
                if "/page/" not in url:
                    if url.endswith("/"):
                        url = f"{url}page/{page_num}/"
                    else:
                        url = f"{url}/page/{page_num}/"
                else:
                    url = re.sub(r'/page/\d+/', f'/page/{page_num}/', url)
                    
            scraper = JavmixScraper(self)
            success, html = scraper.fetch(url)
            if success:
                res = scraper.parse_list(html, url)
                self.enrich_videos_with_metadata(res.get("videos", []))
                return res
                
        elif "jav.guru" in url:
            clean_url = re.sub(r'[?&]page=\d+', '', url).rstrip('?').rstrip('&')
            connector = "&" if "?" in clean_url else "?"
            target_url = f"{clean_url}{connector}page={page_num}" if page_num > 1 else clean_url
            
            # jav.guru page URLs are actually like https://jav.guru/category/decensored/page/2/
            if page_num > 1 and "/page/" not in target_url:
                if target_url.endswith("/"):
                    target_url = f"{target_url}page/{page_num}/"
                else:
                    target_url = f"{target_url}/page/{page_num}/"
            elif page_num > 1:
                 target_url = re.sub(r'/page/\d+/', f'/page/{page_num}/', target_url)
                 
            scraper = JavguruScraper(self)
            success, html = scraper.fetch(target_url)
            if success:
                # Javguru scraper returns list
                videos = scraper.parse_list(html, target_url)
                # Fallback pagination estimation since guru scraper doesn't parse pages currently
                self.enrich_videos_with_metadata(videos)
                return {"videos": videos, "total_pages": page_num + 5, "current_page": page_num}
                
        elif "njav.tv" in url:
            # ... njav is not used for home currently based on new spec, but just in case
            scraper = NjavScraper(self)
            target_url = url
            success, html = scraper.fetch(target_url)
            if success:
                videos = scraper.parse_list(html, target_url)
                self.enrich_videos_with_metadata(videos)
                return {"videos": videos, "total_pages": page_num + 5, "current_page": page_num}

        return {"videos": [], "total_pages": 1, "current_page": page_num}

    def fetch_page_and_parse_dates(self, base_url, page_num):
        if not base_url:
            base_url = "https://123av.com/tw/new"
            
        if "123av.com" in base_url:
            clean_url = re.sub(r'[?&]page=\d+', '', base_url).rstrip('?').rstrip('&')
            connector = "&" if "?" in clean_url else "?"
            target_url = f"{clean_url}{connector}page={page_num}" if page_num > 1 else clean_url
            from scrapers.av123 import Av123Scraper
            scraper = Av123Scraper(self)
            success, html = scraper.fetch(target_url)
            if success:
                res = scraper.parse_list(html, target_url)
                videos = res.get("videos", [])
                self.enrich_videos_with_metadata(videos)
                return videos
            return []
        elif "javmix.tv" in base_url:
            target_url = base_url
            if page_num > 1:
                if "/page/" not in target_url:
                    target_url = f"{target_url.rstrip('/')}/page/{page_num}/"
                else:
                    target_url = re.sub(r'/page/\d+/', f'/page/{page_num}/', target_url)
            from scrapers.javmix import JavmixScraper
            scraper = JavmixScraper(self)
            success, html = scraper.fetch(target_url)
            if success:
                res = scraper.parse_list(html, target_url)
                videos = res.get("videos", [])
                self.enrich_videos_with_metadata(videos)
                return videos
            return []
        else:
            clean_url = re.sub(r'[?&]page=\d+', '', base_url).rstrip('?').rstrip('&')
            connector = "&" if "?" in clean_url else "?"
            target_url = f"{clean_url}{connector}page={page_num}" if page_num > 1 else clean_url
            from scrapers.av123 import Av123Scraper
            scraper = Av123Scraper(self)
            success, html = scraper.fetch(target_url)
            if success:
                res = scraper.parse_list(html, target_url)
                videos = res.get("videos", [])
                self.enrich_videos_with_metadata(videos)
                return videos
            return []

    def scan_pages_for_date(self, base_url, target_prefix):
        if not target_prefix:
            return []
            
        scan_url = base_url if base_url else "https://123av.com/tw/new"
        
        page1_videos = self.fetch_page_and_parse_dates(scan_url, 1)
        if page1_videos and any(v.get('upload_date', '').startswith(target_prefix) for v in page1_videos):
            matching_pages = [1]
            for p in range(2, 6):
                time.sleep(0.05)
                vids = self.fetch_page_and_parse_dates(scan_url, p)
                if any(v.get('upload_date', '').startswith(target_prefix) for v in vids):
                    matching_pages.append(p)
                elif vids and vids[-1].get('upload_date', '') and vids[-1].get('upload_date', '') < target_prefix:
                    break
            return matching_pages

        low = 1
        high = 5000
        target_page = -1
        
        while low <= high:
            mid = (low + high) // 2
            time.sleep(0.05)
            videos = self.fetch_page_and_parse_dates(scan_url, mid)
            if not videos:
                high = mid - 1
                continue
                
            newest_date = videos[0].get('upload_date', '')
            oldest_date = videos[-1].get('upload_date', '')
            
            has_match = any(v.get('upload_date', '').startswith(target_prefix) for v in videos)
            if has_match:
                target_page = mid
                break
                
            if oldest_date and oldest_date > target_prefix:
                low = mid + 1
            else:
                high = mid - 1
                
        if target_page == -1:
            matching_pages = []
            for p in range(1, 6):
                time.sleep(0.05)
                videos = self.fetch_page_and_parse_dates(scan_url, p)
                if any(v.get('upload_date', '').startswith(target_prefix) for v in videos):
                    matching_pages.append(p)
            return matching_pages
            
        matching_pages = []
        for p in range(max(1, target_page - 3), min(5001, target_page + 4)):
            time.sleep(0.05)
            videos = self.fetch_page_and_parse_dates(scan_url, p)
            if videos and any(v.get('upload_date', '').startswith(target_prefix) for v in videos):
                matching_pages.append(p)
                
        return sorted(list(set(matching_pages)))

    def get_playback_fallback(self, code):
        """Javmix player for the same code, used when the 123av player cannot play. Only a result
        whose code matches exactly is used; nothing saved (favorites, presets) is changed."""
        ccode = clean_code(code or '').upper()
        if not ccode or ccode in ('未知番號',):
            return {'success': False, 'reason': '沒有番號，無法尋找備用來源'}
        cached = PLAYBACK_FALLBACK_CACHE.get(ccode)
        if cached and time.time() - cached[0] < 1800:
            return cached[1]
        result = {'success': False, 'reason': f'Javmix 也找不到 {ccode}'}
        try:
            scraper = JavmixScraper(self)
            search_url = f"https://javmix.tv/?s={urllib.parse.quote(ccode)}"
            ok, page_html = scraper.fetch(search_url)
            if not ok:
                result = {'success': False, 'reason': 'Javmix 目前也無法連線'}
            else:
                rows = scraper.parse_list(page_html, search_url).get('videos', [])
                match = next((row for row in rows if row.get('url') and
                              clean_code(row.get('code') or '').upper() == ccode), None)
                if match:
                    embed = self.get_embed_url(match['url'], ccode)
                    if embed:
                        result = {'success': True, 'source': 'javmix', 'embed_url': embed, 'url': match['url']}
        except Exception as error:
            result = {'success': False, 'reason': f'尋找備用來源失敗：{error}'}
        PLAYBACK_FALLBACK_CACHE[ccode] = (time.time(), result)
        return result

    def get_embed_url(self, url, code=""):
        embed = self._embed_url_for(url, code)
        # Player pages read ?code= to load the AI subtitles of that video.
        if code and embed and embed.startswith(f"http://127.0.0.1:{proxy_port}/") and 'code=' not in embed:
            embed += ('&' if '?' in embed else '?') + 'code=' + urllib.parse.quote(clean_code(code).upper())
        return embed

    def _embed_url_for(self, url, code=""):
        site = identify_media_site(url or '')
        if site in ('jable', 'hanime', 'huangguo') and media_page_id(site, url) and PROXY_SERVER:
            token = uuid.uuid4().hex
            with PROXY_SERVER.media_pages_lock:
                pages = PROXY_SERVER.media_pages
                pages[token] = url
                if len(pages) > 512:
                    pages.pop(next(iter(pages)), None)
            code_query = f"&code={urllib.parse.quote(clean_code(code).upper())}" if code else ''
            return f"http://127.0.0.1:{proxy_port}/resolved_player?token={token}{code_query}"
        if code:
            ccode = clean_code(code).upper()
            if "javmix.tv" not in (url or "").lower() and "uncensored-leaked" not in (url or "").lower() and "FC2" not in ccode:
                leaked = self.detect_uncensored_leaked(ccode)
                if leaked and leaked.get("url"):
                    url = leaked["url"]
                    fav_changed = False
                    for item in self.data:
                        if clean_code(item.get("code") or item.get("raw") or "").upper() == ccode:
                            if item.get("type") != "無碼破解版":
                                item["url"] = leaked["url"]
                                item["source_urls"] = [leaked["url"]]
                                item["type"] = "無碼破解版"
                                if leaked.get("img") and 'unsplash' not in leaked["img"]:
                                    item["img"] = leaked["img"]
                                    self.download_image_to_cache(ccode, leaked["img"])
                                item["relative_time"] = "已升級無碼破解: " + time.strftime("%Y-%m-%d")
                                if not item.get("favorited_at"):
                                    item["favorited_at"] = item.get("upload_date") or time.strftime("%Y-%m-%d")
                                fav_changed = True
                            break
                    if fav_changed:
                        threading.Thread(target=lambda: self.save_videos(self.data), daemon=True).start()

        if code and (not url or "?s=" in url):
            code_clean = clean_code(code).lower()
            url = f"https://123av.com/tw/v/{code_clean}"

        if not url and code:
            res = self.search_all_platforms(code)
            videos = res.get('videos', [])
            if videos:
                url = videos[0].get('url', '')
                
        if not url: return ""
        
        if "123av.com" in url:
            encoded_url = base64.urlsafe_b64encode(url.encode('utf-8')).decode('ascii').rstrip('=')
            encoded_code = urllib.parse.quote(code or '')
            return f"http://127.0.0.1:{proxy_port}/123av_proxy?url={encoded_url}&code={encoded_code}"
            
        if "missav" in url:
            m = re.search(r'missav\.[a-z]+/(?:zh/|ja/|tw/|cn/|en/)?([^/?#]+)', url)
            if m:
                video_code = m.group(1)
                target_url = f"https://missav.ws/play/{video_code}"
                encoded_url = base64.b64encode(target_url.encode('utf-8')).decode('utf-8')
                return f"http://127.0.0.1:{proxy_port}/missav_proxy?url={encoded_url}"
            return url
            
        if "tktube.com" in url:
            m = re.search(r'/([0-9]+)/', url)
            if m:
                video_id = m.group(1)
                embed_target = f"https://tktube.com/zh/embed/{video_id}/"
                encoded_url = base64.b64encode(embed_target.encode('utf-8')).decode('utf-8')
                return f"http://127.0.0.1:{proxy_port}/tktube_proxy?url={encoded_url}"
            return url
            
        if "tcav.85xvideo.com" in url:
            success, html = fetch_html_content(url)
            if success:
                m3u8_matches = re.findall(r'https?://[^"\']+\.m3u8', html)
                if m3u8_matches:
                    m3u8_url = m3u8_matches[0]
                    player_html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>HLS Player</title>
    <script src="http://127.0.0.1:{proxy_port}/vendor/hls.min.js"></script>
    <style>
        body, html {{ margin:0; padding:0; width:100%; height:100%; background:#000; overflow:hidden; }}
        video {{ width:100%; height:100%; object-fit:contain; }}
    </style>
</head>
<body>
    <video id="video" controls playsinline></video>
    <script>
        window.addEventListener('keydown', (e) => {{ window.parent.postMessage({{type: 'keydown', key: e.key}}, '*'); }}, true);
        var video = document.getElementById('video');
        var videoSrc = '{m3u8_url}';
        if (Hls.isSupported()) {{
            var hls = new Hls({{
                maxBufferLength: 60,
                maxMaxBufferLength: 120,
                enableWorker: true,
                lowLatencyMode: true
            }});
            hls.loadSource(videoSrc);
            hls.attachMedia(video);
        }} else if (video.canPlayType('application/vnd.apple.mpegurl')) {{
            video.src = videoSrc;
        }}
    </script>
    <script src="http://127.0.0.1:{proxy_port}/player_volume.js"></script>
</body>
</html>"""
                    encoded_html = urllib.parse.quote(player_html)
                    return f"data:text/html;charset=utf-8,{encoded_html}"
            return url
            

        if "javmix" in url:
            encoded_url = base64.b64encode(url.encode('utf-8')).decode('utf-8')
            return f"http://127.0.0.1:{proxy_port}/javmix_proxy?url={encoded_url}"
            
        if "javhdporn" in url:

            encoded_url = base64.b64encode(url.encode('utf-8')).decode('utf-8')
            return f"http://127.0.0.1:{proxy_port}/javhdporn_proxy?url={encoded_url}"
            
        if "supjav" in url:
            encoded_url = base64.b64encode(url.encode('utf-8')).decode('utf-8')
            return f"http://127.0.0.1:{proxy_port}/supjav_proxy?url={encoded_url}"
            
        success, html = fetch_html_content(url)
        if not success:
            return url
            
        try:
            iframes = re.findall(r'<iframe\s+[^>]*?src=["\']([^"\']+)["\']', html, re.IGNORECASE)
            for src in iframes:
                lower_src = src.lower()
                if 'ad' in lower_src and 'load' not in lower_src:
                    continue
                if 'banner' in lower_src or 'pop' in lower_src:
                    continue
                if src.startswith('//'):
                    src = 'https:' + src
                elif src.startswith('/'):
                    parsed_domain = urlparse(url)
                    src = f"{parsed_domain.scheme}://{parsed_domain.netloc}{src}"
                return src
            return url
        except Exception as e:
            safe_print("Error fetching embed:", e)
            return url

    def fetch_tcav_info(self, ccode):
        url = f"https://tcav.85xvideo.com/?s={ccode}"
        success, html = fetch_html_content(url)
        if not success:
            return None
            
        try:
            img_matches = re.finditer(r'<img\s+post-id="(\d+)"([^>]*?)>', html, re.IGNORECASE)
            for m in img_matches:
                post_id, img_attrs = m.groups()
                alt_m = re.search(r'alt=["\']([^"\']+)["\']', img_attrs)
                alt = alt_m.group(1).strip() if alt_m else ""
                
                img_url = ""
                for attr in ["data-original", "data-src", "src"]:
                    img_m = re.search(attr + r'=["\']([^"\']+)["\']', img_attrs)
                    if img_m and img_m.group(1):
                        val = img_m.group(1).strip()
                        if not any(x in val for x in ["placeholder", "clear.gif", "transparent"]):
                            img_url = val
                            break
                if not img_url:
                    img_m = re.search(r'src=["\']([^"\']+)["\']', img_attrs)
                    img_url = img_m.group(1).strip() if img_m else ""
                    
                img_pos = m.start()
                context = html[max(0, img_pos - 400) : min(len(html), img_pos + 1200)]
                
                hrefs = re.findall(r'href="([^"]+)"', context)
                detail_url = ""
                for h in hrefs:
                    if h.startswith("https://tcav.85xvideo.com/") and not any(x in h for x in ["/category/", "/tag/", "/feed/", "/page/", "wp-json", "xmlrpc"]):
                        if h != "https://tcav.85xvideo.com/":
                            detail_url = h
                            break
                            
                if detail_url:
                    slug = detail_url.split('/')[-2] if detail_url.endswith('/') else detail_url.split('/')[-1]
                    slug_decoded = urllib.parse.unquote(slug).lower()
                    ccode_clean = ccode.lower()
                    
                    if ccode_clean in slug_decoded or ccode_clean.replace("-", "") in slug_decoded or ccode_clean in alt.lower():
                        return {
                            "url": detail_url,
                            "img": img_url,
                            "preview": "",
                            "type": "FC2" if "FC2" in ccode.upper() else "無碼破解版"
                        }
            return None
        except Exception as e:
            safe_print("TCAV parse error:", e)
            return None

    def parse_tcav_home_videos(self, html, url=""):
        if not html:
            return {"videos": [], "total_pages": 1, "current_page": 1}
        current_page = 1
        page_match = re.search(r'[?&]paged?=(\d+)', url)
        if page_match:
            current_page = int(page_match.group(1))
        
        try:
            total_pages = current_page
            page_nums = [int(p) for p in re.findall(r'/page/(\d+)', html)]
            if page_nums:
                total_pages = max(max(page_nums), current_page)
                
            img_matches = re.finditer(r'<img\s+post-id="(\d+)"([^>]*?)>', html, re.IGNORECASE)
            
            results = []
            seen_codes = set()
            import urllib.parse
            
            for m in img_matches:
                post_id, img_attrs = m.groups()
                
                alt_m = re.search(r'alt=["\']([^"\']+)["\']', img_attrs)
                alt = alt_m.group(1).strip() if alt_m else ""
                
                img_url = ""
                for attr in ["data-original", "data-src", "src"]:
                    img_m = re.search(attr + r'=["\']([^"\']+)["\']', img_attrs)
                    if img_m and img_m.group(1):
                        val = img_m.group(1).strip()
                        if not any(x in val for x in ["placeholder", "clear.gif", "transparent"]):
                            img_url = val
                            break
                if not img_url:
                    img_m = re.search(r'src=["\']([^"\']+)["\']', img_attrs)
                    img_url = img_m.group(1).strip() if img_m else ""
                    
                img_pos = m.start()
                context = html[max(0, img_pos - 400) : min(len(html), img_pos + 1200)]
                
                hrefs = re.findall(r'href="([^"]+)"', context)
                detail_url = ""
                for h in hrefs:
                    if h.startswith("https://tcav.85xvideo.com/") and not any(x in h for x in ["/category/", "/tag/", "/feed/", "/page/", "wp-json", "xmlrpc"]):
                        if h != "https://tcav.85xvideo.com/":
                            detail_url = h
                            break
                            
                if not detail_url:
                    continue
                    
                slug = detail_url.split('/')[-2] if detail_url.endswith('/') else detail_url.split('/')[-1]
                slug_decoded = urllib.parse.unquote(slug)
                
                code_match = re.search(r'([a-zA-Z0-9]+-[0-9]+)', slug_decoded)
                if code_match:
                    code = code_match.group(1).upper()
                else:
                    code_match = re.search(r'([a-zA-Z0-9]+-[0-9]+)', alt)
                    if code_match:
                        code = code_match.group(1).upper()
                    else:
                        code = slug_decoded.split('%')[0].split('-')[0].upper()
                        
                title = alt.replace(code, "").replace(code.lower(), "").replace("-", " ").strip()
                if not title:
                    title = slug_decoded.replace(code, "").replace("-", " ").strip()
                if not title:
                    title = alt
                    
                if code in seen_codes:
                    continue
                seen_codes.add(code)
                
                results.append({
                    "code": code,
                    "title": title,
                    "cover": img_url,
                    "url": detail_url,
                    "preview": "",
                    "type": "FC2" if "FC2" in code else "正常版",
                    "actress": "未知女優",
                    "upload_date": "2026-05-18",
                    "relative_time": "最新",
                    "source": "tcav"
                })
                
            return {
                "videos": results,
                "total_pages": total_pages,
                "current_page": current_page
            }
        except Exception as e:
            safe_print("TCAV parse error:", e)
            return {"videos": [], "total_pages": 1, "current_page": current_page}

    def get_tcav_home_videos(self, url=None):
        if not url or url == "tcav":
            url = "https://tcav.85xvideo.com/"
        elif url.startswith("tcav"):
            page_match = re.search(r'[?&]page=(\d+)', url)
            if page_match:
                url = f"https://tcav.85xvideo.com/?paged={page_match.group(1)}"
            else:
                url = "https://tcav.85xvideo.com/"
            
        current_page = 1
        page_match = re.search(r'[?&]paged?=(\d+)', url)
        if page_match:
            current_page = int(page_match.group(1))
            
        success, html = fetch_html_content(url)
        if not success:
            return {"videos": [], "total_pages": 1, "current_page": current_page}
            
        res = self.parse_tcav_home_videos(html, url)
        if res and "videos" in res:
            res["videos"] = self.enrich_videos_with_metadata(res["videos"])
        return res

    def parse_tktube_home_videos(self, html, url=""):
        if not html:
            return {"videos": [], "total_pages": 1, "current_page": 1}
        current_page = 1
        page_match = re.search(r'[?&]page=(\d+)', url)
        if page_match:
            current_page = int(page_match.group(1))
        else:
            slash_match = re.search(r'/zh/(\d+)/?$', url)
            if not slash_match:
                slash_match = re.search(r'/(\d+)/?$', url)
            if slash_match:
                current_page = int(slash_match.group(1))
            
        try:
            total_pages = current_page
            total_match = re.search(r'Total:(\d+)', html)
            if total_match:
                total_pages = int(total_match.group(1))
            else:
                total_change_match = re.search(r'_pagechange\([^,]+,\s*(\d+)\)', html)
                if total_change_match:
                    total_pages = int(total_change_match.group(1))
                else:
                    page_nums = [int(p) for p in re.findall(r'page=(\d+)', html)]
                    if page_nums:
                        total_pages = max(max(page_nums), current_page)
                    else:
                        total_pages = max(current_page + 10, 50)
                
            blocks = html.split('<div class="item')[1:]
            results = []
            seen_codes = set()
            
            for block in blocks:
                href_m = re.search(r'href="([^"]+)"', block)
                if not href_m: continue
                video_url = href_m.group(1)
                
                title_m = re.search(r'alt="([^"]+)"', block)
                if not title_m:
                    title_m = re.search(r'<strong class="title">\s*(.*?)\s*</strong>', block, re.DOTALL)
                title = title_m.group(1).strip() if title_m else ""
                
                img_url = ""
                for attr in ["data-original", "data-src", "src"]:
                    img_m = re.search(attr + r'="([^"]+)"', block)
                    if img_m and img_m.group(1) and not any(x in img_m.group(1) for x in ["placeholder", "clear.gif", "transparent"]):
                        img_url = img_m.group(1)
                        break
                if not img_url:
                    img_m = re.search(r'src="([^"]+)"', block)
                    img_url = img_m.group(1) if img_m else ""
                
                preview_m = re.search(r'data-preview="([^"]+)"', block)
                preview_url = preview_m.group(1) if preview_m else ""
                
                if video_url.startswith('/'):
                    video_url = "https://tktube.com" + video_url
                    
                code_m = re.search(r'([a-zA-Z0-9]+-ppv-\d+|[a-zA-Z0-9]+-\d+(_\d+)?|fc2-ppv-\d+|fc2-\d+)', title.lower())
                if not code_m:
                    code_m = re.search(r'([a-zA-Z0-9]+-ppv-\d+|[a-zA-Z0-9]+-\d+(_\d+)?|fc2-ppv-\d+|fc2-\d+)', video_url.lower())
                
                if code_m:
                    code = code_m.group(1).upper()
                else:
                    continue
                    
                if code in seen_codes:
                    continue
                seen_codes.add(code)
                
                date_m = re.search(r'<div class="added">\s*<em>([^<]+)</em>', block)
                if not date_m:
                    date_m = re.search(r'<em>(\d{4}-\d{2}-\d{2})</em>', block)
                upload_date = date_m.group(1).strip() if date_m else ""
                
                clean_title = title.replace(code, "").replace(code.lower(), "").strip()
                clean_title = re.sub(r'[\[【\(（].*?[\]】\)）]', '', clean_title).strip()
                clean_title = re.sub(r'^(hd|1080p|720p|高清|字幕|中字)\s*', '', clean_title, flags=re.IGNORECASE).strip()
                if not clean_title:
                    clean_title = f"{code} 影片"
                
                results.append({
                    "code": code,
                    "title": clean_title,
                    "cover": img_url,
                    "url": video_url,
                    "preview": preview_url,
                    "type": "無碼破解版",
                    "actress": parse_actress_from_title(title),
                    "upload_date": upload_date,
                    "relative_time": f"加入日期: {upload_date}",
                    "source": "tktube"
                })
                
            return {
                "videos": results,
                "total_pages": total_pages,
                "current_page": current_page
            }
        except Exception as e:
            safe_print("TKTube parse error:", e)
            return {"videos": [], "total_pages": 1, "current_page": current_page}

    def format_tktube_url(self, base_url, page_num):
        if page_num <= 1:
            return base_url
        
        clean_url = re.sub(r'([?&]page=\d+|\/zh\/\d+\/|\/\d+\/)$', '', base_url)
        if not clean_url.endswith('/'):
            clean_url += '/'
            
        if clean_url in ['https://tktube.com/zh/', 'https://tktube.com/zh/latest-updates/']:
            return f"https://tktube.com/zh/latest-updates/{page_num}/"
            
        if 'tktube.com/zh/' in clean_url:
            return f"{clean_url}{page_num}/"
            
        return f"{clean_url}?page={page_num}"

    def get_tktube_home_videos(self, url=None):
        log_file = "dist/debug_pagination.log"
        try:
            os.makedirs("dist", exist_ok=True)
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"\n--- TKTube Request: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                lf.write(f"Incoming URL: {url}\n")
        except Exception:
            pass

        if not url or url == "tktube":
            url = "https://tktube.com/zh/latest-updates/"
        elif url.startswith("tktube"):
            page_match = re.search(r'[?&]page=(\d+)', url)
            if page_match:
                url = f"https://tktube.com/zh/latest-updates/?page={page_match.group(1)}"
            else:
                url = "https://tktube.com/zh/latest-updates/"
            
        current_page = 1
        page_match = re.search(r'[?&]page=(\d+)', url)
        if page_match:
            current_page = int(page_match.group(1))
        else:
            slash_match = re.search(r'/(\d+)/?$', url)
            if slash_match:
                current_page = int(slash_match.group(1))
        
        base_url = re.sub(r'[?&]page=\d+', '', url)
        base_url = re.sub(r'/\d+/?$', '/', base_url)
        if not base_url.endswith('/'):
            base_url += '/'
        
        target_url = self.format_tktube_url(base_url, current_page)
        
        try:
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"Parsed Page: {current_page}\n")
                lf.write(f"Formatted Base URL: {base_url}\n")
                lf.write(f"Target URL: {target_url}\n")
        except Exception:
            pass

        success, html = fetch_html_content(target_url)
        
        try:
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"Fetch HTML Success: {success} (Length: {len(html) if success else 0})\n")
        except Exception:
            pass

        if not success:
            return {"videos": [], "total_pages": 1, "current_page": current_page}
            
        res = self.parse_tktube_home_videos(html, target_url)
        if res and "videos" in res:
            res["videos"] = self.enrich_videos_with_metadata(res["videos"])
        
        try:
            with open(log_file, "a", encoding="utf-8") as lf:
                lf.write(f"Parsed Videos Count: {len(res.get('videos', []))}\n")
                lf.write(f"Returned Current Page: {res.get('current_page')}\n")
                lf.write(f"Returned Total Pages: {res.get('total_pages')}\n")
        except Exception:
            pass

        return res

    def parse_tktube_html_client(self, html, url):
        try:
            res = self.parse_tktube_home_videos(html, url)
            if res and "videos" in res:
                res["videos"] = self.enrich_videos_with_metadata(res["videos"])
            return res
        except Exception as e:
            safe_print("Client HTML parse error:", e)
            return {"videos": [], "total_pages": 1, "current_page": 1}

    def parse_tktube_total_pages_client(self, html):
        try:
            total_pages = 1
            total_match = re.search(r'Total:(\d+)', html)
            if total_match:
                total_pages = int(total_match.group(1))
            else:
                total_change_match = re.search(r'_pagechange\([^,]+,\s*(\d+)\)', html)
                if total_change_match:
                    total_pages = int(total_change_match.group(1))
                else:
                    page_nums = [int(p) for p in re.findall(r'page=(\d+)', html)]
                    if page_nums:
                        total_pages = max(page_nums)
                    else:
                        total_pages = 50
            return total_pages
        except Exception as e:
            safe_print("Client HTML parse total pages error:", e)
            return 50

    def parse_page_dates_client(self, html, target_prefix):
        try:
            blocks = html.split('<div class="item')[1:]
            if not blocks:
                return {"newest_date": "", "oldest_date": "", "has_match": False}
            
            dates = []
            for block in blocks:
                date_m = re.search(r'<div class="added">\s*<em>([^<]+)</em>', block)
                if not date_m:
                    date_m = re.search(r'<em>(\d{4}-\d{2}-\d{2})</em>', block)
                if date_m:
                    dates.append(date_m.group(1).strip())
            
            if not dates:
                return {"newest_date": "", "oldest_date": "", "has_match": False}
                
            newest = dates[0]
            oldest = dates[-1]
            has_match = any(d.startswith(target_prefix) for d in dates)
            
            return {
                "newest_date": newest,
                "oldest_date": oldest,
                "has_match": has_match
            }
        except Exception as e:
            safe_print("Client HTML parse page dates error:", e)
            return {"newest_date": "", "oldest_date": "", "has_match": False}

    def init_playwright_background(self):
        try:
            from playwright.sync_api import sync_playwright
            safe_print("Playwright: Initializing worker thread headless browser...")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    headless=True,
                    args=[
                        '--disable-web-security',
                        '--disable-blink-features=AutomationControlled',
                        '--no-sandbox',
                        '--disable-infobars',
                        '--window-position=0,0',
                        '--ignore-certifcate-errors',
                        '--ignore-certifcate-errors-spki-list',
                    ]
                )
                browser_context = browser.new_context(
                    user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                    viewport={'width': 1280, 'height': 720},
                    bypass_csp=True
                )
                
                # Apply stealth scripts
                browser_context.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                    window.chrome = { runtime: {} };
                    Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
                    Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
                """)

                self.browser_context = browser_context
                global PROXY_SERVER
                if PROXY_SERVER:
                    PROXY_SERVER.playwright_cookies = {}
                    
                safe_print("Playwright: Headless Chromium worker thread active!")
                
                browser_context.add_cookies([
                    {
                        'name': 'existmag',
                        'value': 'all',
                        'domain': '.javbus.com',
                        'path': '/'
                    },
                    {
                        'name': 'existmag',
                        'value': 'all',
                        'domain': 'www.javbus.com',
                        'path': '/'
                    }
                ])
                
                while True:
                    if sys.is_finalizing():
                        break
                    try:
                        priority, cnt, task = self.playwright_queue.get(timeout=1.0)
                    except queue.Empty:
                        continue
                    if task is None:
                        break
                    
                    if isinstance(task, tuple) and len(task) == 4 and task[0] == 'TKTUBE_EXTRACT':
                        _, embed_url, response_queue, timeout_ms = task
                        captured_urls = []
                        page = None
                        try:
                            page = browser_context.new_page()
                            
                            def tktube_route_handler(route):
                                req_url = route.request.url
                                resource_type = route.request.resource_type
                                
                                if any(x in req_url for x in ['.m3u8', '.mp4', 'get_file']):
                                    captured_urls.append(req_url)
                                
                                if any(x in req_url.lower() for x in ['magsrv.com', 'exo_pc', 'adlib', 'vast', 'rv16888', 'tklivechat', 'popunder', 'exoclick']):
                                    try: route.fulfill(status=200, content_type='application/xml', body='<VAST version="3.0"></VAST>')
                                    except: pass
                                    return
                                
                                if resource_type in ('image', 'font', 'stylesheet') and 'tktube.com' not in req_url:
                                    try: route.abort()
                                    except: pass
                                    return
                                
                                try: route.continue_()
                                except: pass
                            
                            page.route('**/*', tktube_route_handler)
                            page.add_init_script('window.open = function(){return null;}; window.onbeforeunload = null;')
                            
                            page.goto(embed_url, wait_until='domcontentloaded', timeout=timeout_ms)
                            page.wait_for_timeout(2000)
                            
                            open_ad_clicked = False
                            for _ in range(30):
                                btn = (page.query_selector('button.kt-api-btn-start') or page.query_selector('.kt-api-btn-start') or page.query_selector('[class*="kt-api-btn"]'))
                                if not btn:
                                    btn = page.evaluate_handle("() => { for(let el of document.querySelectorAll('button,a')){ if((el.innerText||'').toLowerCase().includes('open ad')) return el; } return null; }")
                                    if btn and btn.as_element() is None: btn = None
                                if btn:
                                    try:
                                        page.evaluate("el => el.click()", btn)
                                        open_ad_clicked = True
                                    except: pass
                                    break
                                page.wait_for_timeout(300)
                                    
                            if not open_ad_clicked:
                                play_btn = page.query_selector('.fp-play') or page.query_selector('.fp-ui')
                                if play_btn:
                                    try:
                                        page.evaluate("el => el.click()", play_btn)
                                        open_ad_clicked = True
                                    except: pass
                            
                            page.wait_for_timeout(3000)
                            for _ in range(60):
                                if captured_urls: break
                                skip = page.evaluate_handle("() => { let sel = document.querySelector('.fp-ad-skip,.fp-skip,[class*=\\'fp-skip\\'],[class*=\\'skip-ad\\']'); if(sel) return sel; for(let el of document.querySelectorAll('*')){ if(el.children.length>3) continue; let t=(el.innerText||'').trim(); if(t && t.toLowerCase().includes('skip ad') && (el.offsetParent!==null||window.getComputedStyle(el).position==='fixed')) return el; } return null; }")
                                if skip and skip.as_element():
                                    try: page.evaluate("el => el.click()", skip)
                                    except: pass
                                    page.wait_for_timeout(1500)
                                if not captured_urls:
                                    vsrc = page.evaluate("() => { let v=document.querySelector('video'); return (v&&v.src&&v.src.startsWith('http'))?v.src:null; }")
                                    if vsrc: captured_urls.append(vsrc); break
                                page.wait_for_timeout(300)
                            
                            video_url = captured_urls[-1] if captured_urls else None
                            response_queue.put(video_url)
                        except Exception as e:
                            safe_print(f'[TKTube] Worker extraction error: {e}')
                            response_queue.put(None)
                        finally:
                            if page:
                                try: page.close()
                                except: pass
                        continue
                    
                    url, response_queue, timeout_ms = task
                    page = None
                    try:
                        page = browser_context.new_page()
                        
                        def block_ad_and_media(route):
                            request = route.request
                            resource_type = request.resource_type
                            req_url = request.url.lower()
                            
                            block_types = ["image", "font", "stylesheet"]
                            ad_keywords = ["google-analytics", "doubleclick", "adservice", "popunder", "exoclick", "juicyads", "trafficjunky", "histats", "magsrv", "tsyndicate", "realsrv"]
                            
                            if resource_type in block_types or any(kw in req_url for kw in ad_keywords):
                                route.abort()
                            else:
                                route.continue_()
                                
                        page.route("**/*", block_ad_and_media)
                        wait_state = "networkidle" if ("embed" in url or "play" in url) else "domcontentloaded"
                        page.goto(url, wait_until=wait_state, timeout=timeout_ms)
                        
                        if wait_state == "networkidle":
                            try: page.wait_for_selector('video, source', timeout=2000)
                            except: pass
                                
                        html = page.content()
                        
                        if "Just a moment" in html or "cf-browser-verification" in html or "challenges.cloudflare.com" in html:
                            try:
                                page.wait_for_timeout(5000)
                                html = page.content()
                                if "Just a moment" in html or "challenges.cloudflare.com" in html:
                                    page.wait_for_timeout(5000)
                                    html = page.content()
                            except: pass
                        
                        try:
                            if PROXY_SERVER:
                                cookies = browser_context.cookies()
                                PROXY_SERVER.playwright_cookies = {c['name']: c['value'] for c in cookies}
                        except Exception as e: pass
                            
                        if "existmag" not in html and "javbus.com" in url:
                            page.evaluate('document.cookie="existmag=all;expires=Thu, 01 Jan 2099 00:00:00 GMT;path=/";')
                            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                            html = page.content()
                            
                        response_queue.put(html)
                    except Exception as e:
                        if not sys.is_finalizing():
                            err_msg = str(e).split('\n')[0].strip()
                            if priority <= 1 and 'Timeout' not in err_msg:
                                safe_print(f"Playwright worker: {url} ({err_msg})")
                        response_queue.put(None)
                    finally:
                        if page:
                            try: page.close()
                            except: pass
                        
                browser.close()
        except Exception as e:
            self.playwright_err = str(e)
            if not sys.is_finalizing():
                safe_print("Playwright worker thread crash/error:", e)
    def playwright_fetch_html(self, url, timeout_ms=15000):
        if not self.browser_context:
            safe_print("Playwright: Worker not ready yet, falling back...")
            return None
            
        response_queue = queue.Queue()
                # Determine priority: if healer thread pool, use priority 2, else 1
        current_thread_name = threading.current_thread().name
        is_background = ("HealerWorkerThread" in current_thread_name)
        priority = 2 if is_background else 1
        
        with self.playwright_counter_lock:
            self.playwright_counter += 1
            cnt = self.playwright_counter
        self.playwright_queue.put((priority, cnt, (url, response_queue, timeout_ms)))
        
        try:
            # For priority 1 (UI) tasks, give them 180s to wait in queue.
            # For priority 2 (Background) tasks, give them 3600s because the queue might have 180+ items.
            wait_timeout = (timeout_ms / 1000.0) + (180.0 if not is_background else 3600.0)
            html = response_queue.get(timeout=wait_timeout)
            return html
        except Exception as e:
            safe_print(f"Playwright fetch timeout/error for {url}: {e}")
            return None

    def playwright_extract_tktube_url(self, embed_url, timeout_ms=30000):
        """Queue a TKTUBE_EXTRACT task into the Playwright worker thread
        (all Playwright ops must run in the same thread as browser_context)."""
        if not self.browser_context:
            return None
        response_queue = queue.Queue()
        with self.playwright_counter_lock:
            self.playwright_counter += 1
            cnt = self.playwright_counter
        self.playwright_queue.put((1, cnt, ('TKTUBE_EXTRACT', embed_url, response_queue, timeout_ms)))
        try:
            return response_queue.get(timeout=timeout_ms / 1000.0 + 5)
        except Exception as e:
            safe_print(f'[TKTube] Queue timeout/error: {e}')
            return None

    def __del__(self):
        try:
            with self.playwright_counter_lock:
                self.playwright_counter += 1
                cnt = self.playwright_counter
            self.playwright_queue.put((99, cnt, None))
        except:
            pass

    def heal_favorites_background(self):
        # Wait up to 20 seconds for playwright worker to be fully ready before starting healing
        safe_print("Healer: Waiting for Playwright worker thread to activate...")
        for _ in range(40):
            if getattr(self, 'browser_context', None):
                break
            time.sleep(0.5)
        safe_print("Healer: Playwright is active! Initiating healing scan...")
        time.sleep(1.0)
        
        def is_invalid_actress(actress):
            if not actress:
                return True
            actress_clean = str(actress).replace('*', '').strip()
            return actress_clean in ("", "未知", "未知女優", "新加入", "女優", "None", "undefined")
            
        needs_healing = []
        for idx, item in enumerate(self.data):
            raw = item.get('raw') or item.get('code') or ""
            ccode = clean_code(raw)
            if not self._favorite_has_video_url(item) or not item.get('found'):
                needs_healing.append((idx, raw, ccode))
                
        if not needs_healing:
            safe_print(f'Healer: Scan complete. All {len(self.data)} favorites are healthy and valid.')
            threading.Thread(target=self.detect_and_upgrade_uncensored_favorites, daemon=True).start()
            return
            
        safe_print(f"Healer: Automatically cleaning and healing {len(needs_healing)} favorites with default platform in background...")
        
        changed = False
        def healer_worker(raw_code):
            threading.current_thread().name = "HealerWorkerThread-" + str(threading.get_ident())
            return self.fetch_video_info(raw_code)
            
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            future_to_idx = {
                executor.submit(healer_worker, raw): idx 
                for idx, raw, ccode in needs_healing
            }
            
            for future in concurrent.futures.as_completed(future_to_idx):
                if sys.is_finalizing():
                    break
                idx = future_to_idx[future]
                try:
                    res = future.result()
                    if res and res.get('found'):
                        current = self.data[idx]
                        current_code = clean_code(current.get('code') or current.get('raw') or "")
                        if current_code != ccode or current.get('found') and self._favorite_has_video_url(current):
                            continue
                        if current.get('type') in ("無碼破解版", "無碼", "歐美無碼", "FC2") and res.get('type') != current['type']:
                            continue
                        original_id = self.data[idx].get('id')
                        original_actress = self.data[idx].get('actress')
                        scraped_actress = res.get('actress')
                        
                        if is_invalid_actress(original_actress) and not is_invalid_actress(scraped_actress):
                            final_actress = scraped_actress
                        else:
                            final_actress = original_actress if not is_invalid_actress(original_actress) else scraped_actress
                            
                        meta_info = fetch_metadata_info(res["code"], self, only_cache=False)
                        final_title = self.data[idx].get('title', '')
                        final_jp_title = self.data[idx].get('japanese_title', '')
                        if meta_info:
                            if meta_info.get("actress") and meta_info["actress"] != "未知":
                                final_actress = meta_info["actress"]
                            if meta_info.get("japanese_title"):
                                final_jp_title = meta_info["japanese_title"]
                            if meta_info.get("title") and (not final_title or res["code"] in final_title):
                                prefix = ""
                                m_prefix = re.match(r'(\[[^\]]+\])', final_title)
                                if m_prefix: prefix = m_prefix.group(1) + " "
                                final_title = prefix + meta_info["title"]
                            
                        existing_upload_date = self.data[idx].get('upload_date')
                        meta_date = meta_info.get("date") if meta_info else ""
                        new_upload_date = meta_date or existing_upload_date or res.get("upload_date") or ""
                        
                        existing_item = self.data[idx]
                        final_img = res.get("img") or ""
                        if (not final_img) or ('unsplash' in final_img) or ('/local_image' in final_img):
                            orig_img = existing_item.get("img", "")
                            if orig_img and 'unsplash' not in orig_img and '/local_image' not in orig_img:
                                final_img = orig_img
                                
                        final_preview = res.get("preview") or existing_item.get("preview") or final_img or ""
                                
                        self.data[idx] = {
                            **existing_item,
                            "id": original_id,
                            "raw": existing_item.get('raw') or existing_item.get('code'),
                            "clean": res["clean"],
                            "code": res["code"],
                            "title": final_title,
                            "japanese_title": final_jp_title,
                            "url": res["url"],
                            "source_urls": source_urls(res),
                            "img": final_img,
                            "preview": final_preview,
                            "found": True,
                            "type": res["type"],
                            "actress": final_actress,
                            "upload_date": new_upload_date,
                            "relative_time": "已修復: " + time.strftime("%Y-%m-%d"),
                            "favorited_at": existing_item.get("favorited_at") or existing_item.get("upload_date") or time.strftime("%Y-%m-%d")
                        }
                        if existing_item.get('segmentStart') is not None:
                            self.data[idx]['segmentStart'] = existing_item['segmentStart']
                        if existing_item.get('segmentEnd') is not None:
                            self.data[idx]['segmentEnd'] = existing_item['segmentEnd']
                        if existing_item.get('segments') is not None:
                            self.data[idx]['segments'] = existing_item['segments']
                        if existing_item.get('segmentIndex') is not None:
                            self.data[idx]['segmentIndex'] = existing_item['segmentIndex']
                        if existing_item.get('customCategory'):
                            self.data[idx]['customCategory'] = existing_item['customCategory']
                        changed = True
                        
                        if final_img and 'unsplash' not in final_img:
                            self.download_image_to_cache(res["code"], final_img)
                except Exception as e:
                    if isinstance(e, RuntimeError) and "interpreter shutdown" in str(e):
                        break
                    safe_print(f"Healer: Failed to heal favorite index {idx}: {e}")
                    
        if changed and not sys.is_finalizing():
            safe_print("Healer: Healing complete! Saving updated JSON and updating web interface...")
            self.save_videos(self.data)
            try:
                webview.windows[0].evaluate_js("if(typeof loadData === 'function') { loadData(); }")
            except Exception as e:
                pass

        if not sys.is_finalizing():
            threading.Thread(target=self.detect_and_upgrade_uncensored_favorites, daemon=True).start()

    def enrich_favorites_metadata_background(self):
        time.sleep(2.0)
        if sys.is_finalizing():
            return
        
        safe_print("Metadata Enricher: Scanning favorites for missing or unverified release dates...")
        needs_enrich = []
        for idx, item in enumerate(self.data):
            code = item.get("code") or item.get("raw") or ""
            ccode = clean_code(code)
            if not ccode:
                continue
            upload_date = (item.get("upload_date") or "").strip()
            is_empty_or_invalid = (not upload_date) or (len(upload_date) < 8)
            is_unknown_actress = (not item.get("actress")) or item.get("actress") in ("未知", "未知女優", "")
            if is_empty_or_invalid or is_unknown_actress:
                needs_enrich.append((idx, ccode))
                
        if not needs_enrich:
            safe_print(f"Metadata Enricher: All {len(self.data)} favorites already have verified release dates and metadata.")
            return
            
        safe_print(f"Metadata Enricher: Found {len(needs_enrich)} favorites needing release date / metadata. Enriching in background...")
        changed_total = 0
        
        def enrich_worker(entry):
            idx, ccode = entry
            try:
                meta = fetch_metadata_info(ccode, self, only_cache=False)
                return idx, ccode, meta
            except Exception:
                return idx, ccode, None
                
        import concurrent.futures
        batch_size = 5
        for i in range(0, len(needs_enrich), batch_size):
            if sys.is_finalizing():
                break
            batch = needs_enrich[i:i+batch_size]
            batch_changed = False
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                    results = list(executor.map(enrich_worker, batch))
            except Exception:
                results = [enrich_worker(e) for e in batch]
                
            for idx, ccode, meta in results:
                if not meta:
                    continue
                if idx >= len(self.data):
                    continue
                item = self.data[idx]
                item_changed = False
                
                new_date = meta.get("date")
                if new_date and item.get("upload_date") != new_date:
                    item["upload_date"] = new_date
                    item_changed = True
                    
                new_actress = meta.get("actress")
                if new_actress and new_actress != "未知" and (not item.get("actress") or item.get("actress") in ("未知", "未知女優", "")):
                    item["actress"] = new_actress
                    item_changed = True
                    
                new_jp_title = meta.get("japanese_title")
                if new_jp_title and not item.get("japanese_title"):
                    item["japanese_title"] = new_jp_title
                    item_changed = True
                    
                if item_changed:
                    batch_changed = True
                    changed_total += 1
                    
            if batch_changed and not sys.is_finalizing():
                self.save_videos(self.data)
                try:
                    import webview
                    if webview.windows:
                        webview.windows[0].evaluate_js("if(typeof loadData === 'function') { loadData(); }")
                except Exception:
                    pass
            time.sleep(0.3)
            
        safe_print(f"Metadata Enricher: Finished. Successfully enriched {changed_total} favorites with accurate release dates.")

    def detect_uncensored_leaked(self, code):
        """Cached wrapper: the probe costs up to two 123av requests (5 s timeout each) and runs
        every time a sync pane opens a censored code, so sync presets used to wait on it per pane."""
        ccode = clean_code(code or '').upper()
        if not ccode or "FC2" in ccode:
            return None
        if not av123_reachable():
            return None  # 123av is down: skip the probe (not cached, so it runs again once the site is back)
        with LEAKED_PROBE_LOCK:
            hit = LEAKED_PROBE_CACHE.get(ccode)
            if hit and time.time() - hit[0] < (LEAKED_HIT_TTL if hit[1] else LEAKED_MISS_TTL):
                return dict(hit[1]) if hit[1] else None
        result = self._detect_uncensored_leaked_uncached(ccode)
        with LEAKED_PROBE_LOCK:
            LEAKED_PROBE_CACHE[ccode] = (time.time(), dict(result) if result else None)
            if len(LEAKED_PROBE_CACHE) > 2000:
                LEAKED_PROBE_CACHE.pop(next(iter(LEAKED_PROBE_CACHE)), None)
        return result

    def _detect_uncensored_leaked_uncached(self, code):
        if not code:
            return None
        ccode = clean_code(code).upper()
        if not ccode or "FC2" in ccode:
            return None
            
        c_lower = ccode.lower()
        if '-' in c_lower:
            slug = c_lower
        else:
            clean_str = re.sub(r'[^a-z0-9]', '', c_lower)
            m = re.match(r'^(\d*[a-z]+)(\d+)$', clean_str)
            slug = f"{m.group(1)}-{m.group(2)}" if m else clean_str

        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
            'Referer': 'https://123av.com/'
        }

        probe_slugs = [slug]
        slug_nohyphen = slug.replace('-', '')
        if slug_nohyphen != slug:
            probe_slugs.append(slug_nohyphen)

        # 1. 直接探測 123av 無碼破解路徑
        for s in probe_slugs:
            direct_url = f"https://123av.com/tw/v/{s}-uncensored-leaked"
            try:
                req = urllib.request.Request(direct_url, headers=headers)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    if resp.status == 200:
                        html = resp.read().decode('utf-8', errors='ignore')
                        if "404 Not Found" not in html and "/tw/v/" in html:
                            cover_img = ""
                            m_poster = re.search(r'poster=([^\'"&\\<>]+)', html)
                            if m_poster:
                                cover_img = urllib.parse.unquote(m_poster.group(1)).split('\\')[0].split('"')[0].split(']')[0].strip()
                            m_prev = re.search(r'data-preview=[\'"]([^\'"]+)[\'"]', html)
                            preview_img = m_prev.group(1) if m_prev else ""
                            m_title = re.search(r'<title>(.*?)</title>', html, re.I | re.S)
                            page_title = m_title.group(1).split(' - 123AV')[0].strip() if m_title else ""
                            return {
                                "url": direct_url,
                                "type": "無碼破解版",
                                "img": cover_img,
                                "preview": preview_img or cover_img,
                                "title": page_title,
                                "code": ccode
                            }
            except urllib.error.HTTPError as he:
                if he.code == 429:
                    time.sleep(0.8)
            except Exception:
                pass

        # 2. 123av 站內搜尋探測
        try:
            search_url = f"https://123av.com/tw/search?keyword={urllib.parse.quote(ccode)}"
            req = urllib.request.Request(search_url, headers=headers)
            with urllib.request.urlopen(req, timeout=6) as resp:
                html = resp.read().decode('utf-8', errors='ignore')
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html, 'html.parser')
                for card in soup.select('.card'):
                    a = card.select_one('a[href*="/tw/v/"]')
                    if not a:
                        continue
                    href = a.get('href', '')
                    title_el = card.select_one('.card__title, a.title, .title')
                    card_title_text = title_el.get_text(strip=True) if title_el else ""
                    
                    is_leaked = "uncensored-leaked" in href.lower() or "無碼破解" in card_title_text or "無碼破解" in card.get_text()
                    if is_leaked:
                        m_vcode = re.search(r'/tw/v/([a-zA-Z0-9_\-]+)', href)
                        if m_vcode:
                            v_raw = m_vcode.group(1).upper()
                            v_clean = re.sub(r'-(?:UNCENSORED[-_]LEAKED|UNCENSORED|LEAKED|UB)$', '', v_raw, flags=re.I)
                            if clean_code(v_clean) == ccode or slug in href.lower():
                                if href.startswith('/'):
                                    href = "https://123av.com" + href
                                img_el = card.select_one('img')
                                img_src = img_el.get('data-src') or img_el.get('src') if img_el else ""
                                prev_el = card.select_one('[data-preview]')
                                prev_src = prev_el.get('data-preview') if prev_el else ""
                                return {
                                    "url": href,
                                    "type": "無碼破解版",
                                    "img": img_src,
                                    "preview": prev_src or img_src,
                                    "title": card_title_text,
                                    "code": ccode
                                }
        except urllib.error.HTTPError as he:
            if he.code == 429:
                time.sleep(0.8)
        except Exception as e:
            safe_print(f"UncensoredDetector search fallback error for {ccode}: {e}")

        # 3. JavGuru 無碼/去碼分類探測備援
        try:
            jg_search_url = f"https://jav.guru/?s={urllib.parse.quote(ccode)}"
            req_jg = urllib.request.Request(jg_search_url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
            with urllib.request.urlopen(req_jg, timeout=6) as resp_jg:
                if resp_jg.status == 200:
                    jg_html = resp_jg.read().decode('utf-8', errors='ignore')
                    from bs4 import BeautifulSoup
                    soup_jg = BeautifulSoup(jg_html, 'html.parser')
                    for a_tag in soup_jg.select('a[href*="jav.guru/"]'):
                        title_text = a_tag.get('title') or a_tag.get_text() or ""
                        href_jg = a_tag.get('href', '')
                        if ccode in title_text.upper() or ccode in href_jg.upper():
                            if any(k in title_text.lower() or k in href_jg.lower() for k in ['decensored', 'uncensored', 'leaked', '無碼', '破解']):
                                img_tag = a_tag.find('img')
                                img_src = img_tag.get('src') or img_tag.get('data-src') if img_tag else ""
                                return {
                                    "url": href_jg,
                                    "type": "無碼破解版",
                                    "img": img_src,
                                    "preview": img_src,
                                    "title": title_text.strip(),
                                    "code": ccode
                                }
        except Exception:
            pass

        return None

    def detect_and_upgrade_uncensored_favorites(self):
        if not self.data:
            return {"success": True, "upgraded": 0, "total_candidates": 0}
            
        checked_cache = getattr(self, '_checked_uncensored_cache', set())
        candidates = []
        for idx, item in enumerate(self.data):
            v_type = item.get("type", "")
            code = item.get("code") or item.get("raw") or ""
            ccode = clean_code(code).upper()
            if v_type not in ["無碼破解版", "FC2"] and not str(code).upper().startswith("FC2"):
                if ccode not in checked_cache:
                    candidates.append((idx, code, item))
                
        if not candidates:
            safe_print("UncensoredDetector: All favorites are already 無碼破解版, FC2, or previously checked.")
            return {"success": True, "upgraded": 0, "total_candidates": 0}
            
        safe_print(f"UncensoredDetector: Checking {len(candidates)} normal favorites for uncensored-leaked versions...")
        upgraded_count = 0
        changed = False
        
        def check_worker(cand):
            idx, code, item = cand
            time.sleep(0.25)  # 禮貌延遲防 429
            res = self.detect_uncensored_leaked(code)
            ccode = clean_code(code).upper()
            if hasattr(self, '_checked_uncensored_cache'):
                self._checked_uncensored_cache.add(ccode)
            return idx, code, res
            
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            futures = [executor.submit(check_worker, c) for c in candidates]
            for future in concurrent.futures.as_completed(futures):
                if sys.is_finalizing():
                    break
                try:
                    idx, code, res = future.result()
                    if res and res.get("url"):
                        item = self.data[idx]
                        item["url"] = res["url"]
                        item["source_urls"] = [res["url"]]
                        item["type"] = "無碼破解版"
                        if res.get("img") and 'unsplash' not in res["img"]:
                            item["img"] = res["img"]
                            self.download_image_to_cache(code, res["img"])
                        if res.get("preview") and not item.get("preview"):
                            item["preview"] = res["preview"]
                        if res.get("title") and not item.get("title"):
                            item["title"] = res["title"]
                        item["relative_time"] = "已升級無碼破解: " + time.strftime("%Y-%m-%d")
                        if not item.get("favorited_at"):
                            item["favorited_at"] = item.get("upload_date") or time.strftime("%Y-%m-%d")
                        upgraded_count += 1
                        changed = True
                        safe_print(f"UncensoredDetector: Upgraded {code} -> 無碼破解版 ({res['url']})")
                except Exception as e:
                    safe_print(f"UncensoredDetector error upgrading candidate: {e}")
                    
        if changed and not sys.is_finalizing():
            safe_print(f"UncensoredDetector: Complete! Successfully upgraded {upgraded_count} favorites to 無碼破解版.")
            self.save_videos(self.data)
            try:
                if getattr(self, '_window', None):
                    self._window.evaluate_js("if(typeof loadData === 'function') { loadData(); }")
                elif len(webview.windows) > 0:
                    webview.windows[0].evaluate_js("if(typeof loadData === 'function') { loadData(); }")
            except Exception as e:
                pass
                
        return {"success": True, "upgraded": upgraded_count, "total_candidates": len(candidates)}

    def upgrade_uncensored_favorites(self):
        return self.detect_and_upgrade_uncensored_favorites()

    def auto_upgrade_uncensored_loop(self):
        time.sleep(4.0)
        safe_print("UncensoredDetector: Background 10-minute auto-upgrade monitor started (checking every 1 minute).")
        for i in range(10):
            if sys.is_finalizing():
                break
            try:
                safe_print(f"UncensoredDetector: Periodic background scan {i+1}/10 starting...")
                self.detect_and_upgrade_uncensored_favorites()
            except Exception as e:
                safe_print(f"UncensoredDetector periodic scan error: {e}")
                
            if i < 9:
                for _ in range(60):
                    if sys.is_finalizing():
                        break
                    time.sleep(1.0)
        safe_print("UncensoredDetector: 10-minute startup auto-upgrade monitor finished.")

    def copy_to_clipboard(self, text):
        import ctypes
        try:
            if not ctypes.windll.user32.OpenClipboard(None):
                return False
            ctypes.windll.user32.EmptyClipboard()
            text_bytes = text.encode('utf-16le')
            h_mem = ctypes.windll.kernel32.GlobalAlloc(0x0002, len(text_bytes) + 2)
            if not h_mem:
                ctypes.windll.user32.CloseClipboard()
                return False
            p_mem = ctypes.windll.kernel32.GlobalLock(h_mem)
            if not p_mem:
                ctypes.windll.kernel32.GlobalFree(h_mem)
                ctypes.windll.user32.CloseClipboard()
                return False
            ctypes.memmove(p_mem, text_bytes, len(text_bytes))
            ctypes.memset(p_mem + len(text_bytes), 0, 2)
            ctypes.windll.kernel32.GlobalUnlock(h_mem)
            ctypes.windll.user32.SetClipboardData(13, h_mem)
            ctypes.windll.user32.CloseClipboard()
            return True
        except Exception as e:
            safe_print(f"Clipboard Error: {e}")
            return False

    def load_history(self):
        import json
        if os.path.exists(self.history_path):
            try:
                with open(self.history_path, 'r', encoding='utf-8') as f:
                    self.watched_history = json.load(f)
            except:
                self.watched_history = []
        else:
            self.watched_history = []

    def mark_watched(self, code):
        if not code: return False
        code = str(code).strip()
        if code not in self.watched_history:
            self.watched_history.append(code)
            try:
                import json
                with open(self.history_path, 'w', encoding='utf-8') as f:
                    json.dump(self.watched_history, f, ensure_ascii=False)
            except:
                pass
        return True

    def get_watched_history(self):
        return self.watched_history

    def get_version(self):
        return self.current_version

    def check_for_updates(self):
        try:
            res = self.version_manager.check_for_updates()
            if res and res.get('has_update') and res.get('download_url'):
                return res
            return None
        except Exception as e:
            safe_print(f"check_for_updates error: {e}")
            return None


    def start_update(self, download_url):
        if not getattr(sys, 'frozen', False):
            return {"success": False, "msg": "程式內更新適用於已打包的 JApp.exe。"}
        with self._update_flow_lock:
            if self.update_progress["status"] in ["downloading", "extracting", "applying", "completed"]:
                return {"success": False, "msg": "更新已在進行中"}
            self.update_progress = {
                "status": "downloading",
                "percent": 0,
                "detail": "準備下載更新檔案...",
                "error": None
            }
        self._notify_js_progress()
        threading.Thread(target=self._run_update_flow, args=(download_url,), daemon=True).start()
        return {"success": True, "msg": "更新流程已成功啟動"}

    def get_update_progress(self):
        return self.update_progress

    def _notify_js_progress(self):
        if self._window:
            try:
                progress = self.update_progress
                args = json.dumps([progress["status"], progress["percent"], progress["detail"], progress["error"] or ""])
                js = f"if (typeof onUpdateProgress === 'function') {{ onUpdateProgress(...{args}); }}"
                self._window.evaluate_js(js)
            except Exception as e:
                safe_print(f"Failed to notify JS progress: {e}")

    def _run_update_flow(self, download_url):
        import shutil

        zip_path = None
        try:
            def progress_callback(downloaded, total):
                if total > 0:
                    percent = int((downloaded / total) * 40)
                    downloaded_mb = downloaded / (1024 * 1024)
                    total_mb = total / (1024 * 1024)
                    self.update_progress = {
                        "status": "downloading",
                        "percent": percent,
                        "detail": f"正在下載更新: {downloaded_mb:.2f}MB / {total_mb:.2f}MB ({int((downloaded/total)*100)}%)",
                        "error": None
                    }
                    self._notify_js_progress()
                    
            zip_path = self.version_manager.download_update(download_url, progress_callback)
            if not zip_path:
                raise Exception("下載更新檔案失敗，請檢查網路連線或稍後再試。")
                
            self.update_progress = {
                "status": "extracting",
                "percent": 40,
                "detail": "正在解壓縮更新檔案...",
                "error": None
            }
            self._notify_js_progress()
            
            for p in range(40, 70, 5):
                time.sleep(0.1)
                self.update_progress["percent"] = p
                self._notify_js_progress()
                
            extract_dir = self.version_manager.extract_update(zip_path)
            if not extract_dir:
                raise Exception("解壓縮更新檔案失敗，檔案可能已損壞。")
                
            self.update_progress["percent"] = 70
            self.update_progress["detail"] = "解壓縮完成，準備安裝更新..."
            self._notify_js_progress()
            time.sleep(0.3)
            
            self.update_progress = {
                "status": "applying",
                "percent": 80,
                "detail": "正在創建並執行更新腳本...",
                "error": None
            }
            self._notify_js_progress()
            
            if not self.version_manager.apply_update(extract_dir, restart_after=True):
                raise RuntimeError("無法啟動更新安裝程式，請確認 JApp 資料夾可寫入。")
            self.update_progress = {
                "status": "completed",
                "percent": 100,
                "detail": "更新檔案已備妥，程式即將關閉並安裝更新...",
                "error": None
            }
            self._notify_js_progress()
            time.sleep(2.0)
            shutil.rmtree(os.path.dirname(zip_path), ignore_errors=True)
            zip_path = None
            kill_subtitle_processes()  # os._exit skips atexit
            os._exit(0)

        except Exception as e:
            self.update_progress = {
                "status": "error",
                "percent": 0,
                "detail": f"更新失敗: {str(e)}",
                "error": str(e)
            }
            self._notify_js_progress()
        finally:
            if zip_path:
                shutil.rmtree(os.path.dirname(zip_path), ignore_errors=True)

if __name__ == '__main__':
    from network.webview_guard import install as install_webview_guard
    install_webview_guard(safe_print)
    api = Api()
    html_path = os.path.join(get_resource_path(), 'index.html')
    window_title = f"JApp_{VERSION}"
    window = webview.create_window(window_title, html_path, js_api=api, width=1350, height=920)
    api._window = window

    def handle_native_file_drop(event):
        transfer = (event or {}).get('dataTransfer') or {}
        paths = [
            item.get('pywebviewFullPath')
            for item in transfer.get('files', [])
            if isinstance(item, dict) and item.get('pywebviewFullPath')
        ]
        if not paths:
            return
        try:
            has_target = window.evaluate_js('Boolean(window.nativeDropTargetPaneId)')
            if has_target:
                window.evaluate_js(f'window.handleNativeVideoDrop({json.dumps(paths)})')
        except Exception as error:
            safe_print(f'[FileDrop] Could not forward dropped files: {error}')

    def install_native_file_drop_handler():
        window.dom.body.on('drop', DOMEventHandler(handle_native_file_drop, prevent_default=True))

    window.events.loaded += install_native_file_drop_handler
    webview.start(debug=False)
