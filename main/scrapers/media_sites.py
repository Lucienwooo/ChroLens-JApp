"""Public listing and playback adapters for JApp's existing cards and downloader."""

import base64
import codecs
import html
import ipaddress
import json
import re
import socket
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from constants import DEFAULT_USER_AGENT
from utils.helpers import clean_code

ROOTS = {
    'jable': 'https://jable.tv',
    'missav': 'https://missav.ai',
    'supjav': 'https://supjav.com',
    'hanime': 'https://hanime1.me',
    'huangguo': 'https://huangguoai.com',
}
HOSTS = {
    'jable': {'jable.tv', 'fs1.app'},
    'missav': {'missav.ai', 'missav.ws', 'missav.live', 'missav123.com'},
    'supjav': {'supjav.com', 'www.supjav.com'},
    'hanime': {'hanime1.me', 'www.hanime1.me'},
    'huangguo': {'huangguoai.com', 'www.huangguoai.com'},
}
CARDS = {
    'jable': '.video-img-box',
    'missav': 'div.thumbnail, article.video-item, div.group',
    'supjav': 'div.post',
    'hanime': '.video-item-container, a[href*="watch?v="]',
    'huangguo': '.hg-drama-card',
}
CODE = re.compile(r'(?<![A-Z0-9])(?:FC2[-_ ]?(?:PPV[-_ ]?)?\d{4,9}|[A-Z]{2,12}[-_ ]?\d{2,6})(?![A-Z0-9])', re.I)
MEDIA = re.compile(r"""(?:https:)?//[^\s'"<>\\]+?\.(?:m3u8|mp4)(?:\?[^\s'"<>\\]*)?""", re.I)
HEIGHT = re.compile(r'(?<!\d)(360|480|540|720|900|1080|1440|2160|4320)(?:\s*p\b|(?=[^\d]|$))', re.I)
PACK = re.compile(r"""eval\(function\(p,a,c,k,e,[dr]\).*?\}\(\s*(['"])((?:\\.|(?!\1).)*?)\1\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(['"])(.*?)\5\.split\(\s*['"]\|['"]\s*\)""", re.S)


@dataclass(frozen=True)
class MediaSource:
    url: str
    headers: dict
    kind: str
    height: int = 0
    cdn_headers: dict = field(default_factory=dict)
    cdn_for: frozenset = frozenset()
    strip_ts_prefix: bool = False

    def headers_for(self, url):
        parts = urlsplit(url)
        suffix = parts.path.lower().rsplit('.', 1)[-1]
        media_type = 'manifest' if suffix == 'm3u8' else 'other' if suffix in ('ts', 'm4s', 'key') else None
        if parts.netloc == urlsplit(self.url).netloc and media_type in self.cdn_for:
            return {**self.headers, **self.cdn_headers}
        return self.headers


def public_url(url):
    try:
        parts = urlsplit(url)
        if parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password and parts.port in (None, 443):
            if '.' in parts.hostname and not parts.hostname.endswith(('.localhost', '.local', '.internal')):
                return url
    except ValueError:
        pass
    return ''


def verify_destination(url):
    if not public_url(url):
        raise ValueError('來源網址無效。')
    host = urlsplit(url).hostname
    if any(not ipaddress.ip_address(addr[4][0]).is_global for addr in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)):
        raise ValueError('來源必須是公開的媒體主機。')


def request(url, *, headers=None, method='GET', body=None, stream=False):
    for _ in range(5):
        verify_destination(url)
        current_headers = headers(url) if callable(headers) else headers
        response = requests.request(method, url, headers={'User-Agent': DEFAULT_USER_AGENT, **(current_headers or {})},
                                    json=body, timeout=(4, 10), allow_redirects=False, stream=True)
        if method in ('GET', 'HEAD') and response.is_redirect:
            url = urljoin(url, response.headers['Location'])
            response.close()
            continue
        try:
            response.raise_for_status()
            if not (200 <= response.status_code < 300):
                raise ValueError('來源回傳了非預期的 HTTP 狀態。')
            if stream:
                return response
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > 5 * 1024 * 1024:
                    raise ValueError('影片頁資料超過大小上限。')
            response.encoding = response.encoding or 'utf-8'
            return bytes(data).decode(response.encoding, errors='replace'), response.url
        finally:
            if not stream or not (200 <= response.status_code < 300):
                response.close()
    raise ValueError('來源重新導向次數過多。')


def identify(url):
    if not public_url(url):
        return None
    host = urlsplit(url).hostname
    return next((site for site, hosts in HOSTS.items() if host in hosts), None)


def page_id(site, url):
    parts = urlsplit(url)
    path = parts.path.rstrip('/')
    slug = path.rsplit('/', 1)[-1]
    if site == 'jable' and re.fullmatch(r'/videos/[\w-]+', path):
        return slug
    if site == 'missav' and re.fullmatch(r'/(?:[a-z]{2}/)?(?:dm\d+/)?(?:play/)?[a-z0-9_-]*\d[a-z0-9_-]*', path, re.I):
        return slug
    if site == 'supjav' and re.fullmatch(r'/(?:[a-z]{2}/)?\d+\.html', path, re.I):
        return slug.split('.')[0]
    if site == 'hanime' and path == '/watch':
        value = parse_qs(parts.query).get('v', [''])[0]
        return value if value.isascii() and value.isdigit() else ''
    if site == 'huangguo':
        match = re.fullmatch(r'/video/([1-9]\d{0,18})(?:/ep-([1-9]\d{0,9}))?', path)
        if match and not parts.query and not parts.fragment:
            return f'{match[1]}-{match[2] or "1"}'
    return ''


def search_url(site, query, page):
    root = ROOTS[site]
    term = quote(query, safe='')
    return {
        'jable': f'{root}/search/?q={term}&from={page}',
        'missav': f'{root}/search/{term}?page={page}',
        'supjav': f'{root}{"/page/" + str(page) if page > 1 else ""}/?s={term}',
        'hanime': f'{root}/search?query={term}&page={page}',
        'huangguo': f'{root}/search/video/{term}/{str(page) + "/" if page > 1 else ""}',
    }[site]


def extract_code(text):
    for match in CODE.finditer(unicodedata.normalize('NFKC', text).upper()):
        value = match[0]
        if value.startswith('FC2'):
            return clean_code(value.replace(' ', '-'))
        prefix, number = re.fullmatch(r'([A-Z]+)[-_ ]?(\d+)', value).groups()
        if prefix not in {'HD', 'FHD', 'H', 'EP', 'MP', 'AVC', 'HEVC', 'AAC', 'VP', 'X', 'WEB', 'PART', 'VOL', 'NOV'}:
            return f'{prefix}-{number}'
    return ''


def parse_cards(site, markup, url):
    soup = BeautifulSoup(markup, 'html.parser')
    rows, seen = [], set()
    cards = soup.select(CARDS[site])
    if site == 'huangguo':
        # Listing pages also render featured/sidebar cards; keep the main grid when present.
        cards = soup.select('main .hg-list-page .hg-card-grid .hg-drama-card') or cards
    for card in cards:
        selectors = {
            'jable': '.detail h6 a, a[href*="/videos/"]',
            'missav': '.my-2 a, .truncate a, a[href]',
            'supjav': 'a[href*=".html"]',
            'hanime': 'a[href*="watch?v="]',
            'huangguo': '.hg-drama-card__title a, .hg-drama-card__cover-link',
        }[site]
        link = card if card.name == 'a' else card.select_one(selectors)
        if not link or not link.get('href'):
            continue
        target = urljoin(url, link['href'])
        identity = page_id(site, target) if identify(target) == site else ''
        if not identity or identity in seen:
            continue
        img = card.select_one('img')
        heading = card.select_one('.detail h6, .truncate, .home-rows-videos-title, .hg-drama-card__title, .title')
        title = (link.get('title') or (heading.get_text(' ', strip=True) if heading else '') or
                 (img.get('alt', '') if img else '') or link.get_text(' ', strip=True))
        if not title:
            continue
        cover = (img.get('data-src') or img.get('data-original') or img.get('src') or '') if img else ''
        cover = public_url(urljoin(url, cover)) if cover else ''
        actress = '、'.join(dict.fromkeys(a.get_text(' ', strip=True) for a in card.select('a[href*="/actress"], a[href*="/models/"]') if a.get_text(strip=True)))
        date = re.search(r'\b20\d{2}[-/]\d{1,2}[-/]\d{1,2}\b', card.get_text(' ', strip=True))
        code = extract_code(identity) if site in ('jable', 'missav') else ''
        if not code and site in ('jable', 'missav', 'supjav'):
            code = extract_code(title)
        code = code or (f'HUANGGUO{identity.upper()}' if site == 'huangguo' else f'{site.upper()}-{identity.upper()}')
        duration = card.select_one('.duration, .label, span.absolute.bottom-1.right-1')
        views = card_views(site, card.get_text(' ', strip=True))
        rows.append({'code': code, 'raw': code, 'url': target, 'title': title, 'img': cover,
                     'actress': actress or '未知', 'upload_date': date[0].replace('/', '-') if date else '',
                     'preview': '', 'type': ('FC2' if code.startswith('FC2-') else
                                                '無碼破解版' if re.search(r'uncensored[-_ ]leaked|無碼破解', target + title, re.I) else '一般'),
                     'platform': site, 'found': True, 'duration': duration.get_text(' ', strip=True) if duration else '',
                     'views': views})
        seen.add(identity)
        if len(rows) >= 60:
            break
    pages = []
    for link in soup.select('.pagination a[href], .page-link[href], a[rel="next"]'):
        path = urlsplit(link['href']).path.rstrip('/')
        params = parse_qs(urlsplit(link['href']).query)
        values = params.get('page') or params.get('from') or [path.split('/')[-1]]
        if values[0].isdigit():
            pages.append(int(values[0]))
    return rows, max(pages, default=1)


LISTINGS = {
    'hanime': {
        'latest': ('最新上市', 'https://hanime1.me/search?query=&sort=%E6%9C%80%E6%96%B0%E4%B8%8A%E5%B8%82'),
        'uploads': ('最新上傳', 'https://hanime1.me/search?query=&sort=%E6%9C%80%E6%96%B0%E4%B8%8A%E5%82%B3'),
        'popular': ('本週排行', 'https://hanime1.me/search?query=&sort=%E6%9C%AC%E9%80%B1%E6%8E%92%E8%A1%8C'),
        'hentai': ('裏番', 'https://hanime1.me/search?query=&genre=%E8%A3%8F%E7%95%AA&sort=%E6%9C%80%E6%96%B0%E4%B8%8A%E5%B8%82'),
        'noodle': ('泡麵番', 'https://hanime1.me/search?query=&genre=%E6%B3%A1%E9%BA%B5%E7%95%AA&sort=%E6%9C%80%E6%96%B0%E4%B8%8A%E5%B8%82'),
        'motion': ('Motion Anime', 'https://hanime1.me/search?query=&genre=Motion+Anime&sort=%E6%9C%80%E6%96%B0%E4%B8%8A%E5%B8%82'),
    },
    'huangguo': {
        'duanju': ('AI 短劇', 'https://huangguoai.com/ai-duanju/'),
        'manju': ('AI 漫劇', 'https://huangguoai.com/ai-manju/'),
    },
}


def card_views(site, text):
    """Total view count as the site prints it on the card (hanime1: 358.6萬次, huangguo: 45.1w)."""
    if site == 'hanime':
        match = re.search(r'(\d+(?:\.\d+)?萬?)次', text)
        return match[1] if match else ''
    if site == 'huangguo':
        match = re.search(r'(?<![\w.])(\d+(?:\.\d+)?)([wk])(?![\w])', text, re.I)
        if match:
            return match[1] + ('萬' if match[2].lower() == 'w' else 'K')
    return ''


def listing_page_url(site, base, page):
    page = max(1, int(page or 1))
    parts = urlsplit(base)
    if site == 'hanime':
        params = [(k, v) for k, v in parse_qs(parts.query, keep_blank_values=True).items() if k != 'page']
        query = urlencode([(k, v[0]) for k, v in params] + ([('page', page)] if page > 1 else []))
        return f'{parts.scheme}://{parts.netloc}{parts.path}?{query}'
    if site == 'huangguo':
        path = re.sub(r'/\d+/?$', '', parts.path.rstrip('/')) or ''
        return f'{parts.scheme}://{parts.netloc}{path}/' + (f'{page}/' if page > 1 else '')
    raise ValueError('Unsupported listing site')


# Huangguo serves covers AES-128-CBC encrypted (NoPadding); the site publishes the key and IV in
# /static/web/js/plugins/crypto-image-protocol.js for its own browser-side decoder.
HUANGGUO_IMAGE_KEY = {'key': b'f5d965df75336270', 'iv': b'97b60394abc2fbe1'}
IMAGE_MAGIC = (b'\xff\xd8\xff', b'\x89PNG', b'RIFF', b'GIF8')


def _refresh_huangguo_image_key():
    markup, _ = request(ROOTS['huangguo'] + '/static/web/js/plugins/crypto-image-protocol.js')
    key = re.search(r'"decryptKey"\s*:\s*"([^"]{16})"', markup)
    iv = re.search(r'"decryptIV"\s*:\s*"([^"]{16})"', markup)
    if key and iv:
        HUANGGUO_IMAGE_KEY.update(key=key.group(1).encode(), iv=iv.group(1).encode())


def _decrypt_huangguo(data):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    usable = len(data) // 16 * 16
    decryptor = Cipher(algorithms.AES(HUANGGUO_IMAGE_KEY['key']), modes.CBC(HUANGGUO_IMAGE_KEY['iv'])).decryptor()
    return decryptor.update(data[:usable]) + decryptor.finalize() + data[usable:]


def fetch_cover(url, site=''):
    """Download a listing cover for the local proxy; returns (bytes, content_type)."""
    referer = (ROOTS.get(site) or '') + '/' if site else ''
    response = request(url, headers={'Referer': referer} if referer else None, stream=True)
    try:
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > 8 * 1024 * 1024:
                raise ValueError('圖片超過大小上限。')
        content_type = response.headers.get('Content-Type', '')
    finally:
        response.close()
    data = bytes(data)
    if site == 'huangguo' and not data.startswith(IMAGE_MAGIC):
        plain = _decrypt_huangguo(data)
        if not plain.startswith(IMAGE_MAGIC):
            _refresh_huangguo_image_key()
            plain = _decrypt_huangguo(data)
        data = plain
    if data.startswith(b'\xff\xd8\xff'):
        content_type = 'image/jpeg'
    elif data.startswith(b'\x89PNG'):
        content_type = 'image/png'
    elif data.startswith(b'RIFF'):
        content_type = 'image/webp'
    elif data.startswith(b'GIF8'):
        content_type = 'image/gif'
    elif not content_type.startswith('image/'):
        raise ValueError('來源不是圖片。')
    return data, content_type


def list_site(site, base, page):
    """Fetch one page of a public listing (hanime1 / huangguo) as JApp cards."""
    markup, final = request(listing_page_url(site, base, page))
    rows, total = parse_cards(site, markup, final)
    if site == 'huangguo' and rows:
        # Huangguo listing has no numbered pager in markup; allow paging while rows keep coming.
        total = max(total, page + 1)
    return rows, max(page, total)


def search_site(site, query, page):
    primary = search_url(site, query, page)
    urls = [primary]
    if site == 'jable':
        urls.append(primary.replace('jable.tv', 'fs1.app', 1))
    for url in urls:
        try:
            markup, final = request(url)
            rows, total = parse_cards(site, markup, final)
            if rows or url == urls[-1]:
                return rows, max(page, total)
        except (requests.RequestException, OSError, ValueError):
            continue
    return [], 1


def unpack_player(script):
    match = PACK.search(script)
    if not match:
        return ''
    payload, radix, count, table = match[2], int(match[3]), int(match[4]), match[6].split('|')
    if not 2 <= radix <= 62 or not 0 <= count <= 20000:
        return ''
    alphabet = '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'

    def replace(word):
        index = 0
        for char in word[0]:
            digit = alphabet.find(char)
            if not 0 <= digit < radix:
                return word[0]
            index = index * radix + digit
        return table[index] if index < min(count, len(table)) and table[index] else word[0]

    return re.sub(r'\b[0-9A-Za-z]{1,8}\b', replace, payload)


def media_urls(markup, kind):
    text = html.unescape(markup).replace(r'\/', '/').replace(r"\'", "'").replace(r'\"', '"')
    matches = MEDIA.findall(text)
    return list(dict.fromkeys(url for value in matches if (url := public_url(urljoin('https://', value)))
                              and urlsplit(url).path.lower().endswith('.' + kind)))


def mp4_sources(soup, url):
    candidates = {}
    for node in soup.select('video[src], source[src], a[data-url], a[href*=".mp4"]'):
        value = node.get('src') or node.get('data-url') or node.get('href')
        target = public_url(urljoin(url, value))
        if target and urlsplit(target).path.lower().endswith('.mp4'):
            tag = ' '.join(str(node.get(key) or '') for key in ('label', 'res', 'data-quality', 'title'))
            match = HEIGHT.search(f'{tag} {node.get_text(" ", strip=True)} {urlsplit(target).path}')
            candidates[target] = max(candidates.get(target, 0), int(match[1]) if match else 0)
    for target in media_urls(str(soup), 'mp4'):
        match = HEIGHT.search(urlsplit(target).path)
        candidates.setdefault(target, int(match[1]) if match else 0)
    return candidates


def supjav_sources(soup, url):
    sources = []
    links = {a.get_text(strip=True).upper(): a['data-link'] for a in soup.select('a.btn-server[data-link]')}
    for name in ('EVS', 'FST', 'VAS', 'LUC', 'VOE', 'TV', 'ST'):
        if name not in links:
            continue
        try:
            gateway = 'https://lk1.supremejav.com/supjav.php?c=' + quote(links[name][::-1], safe='')
            markup, embed = request(gateway, headers={'Referer': ROOTS['supjav'] + '/'})
            if name == 'VOE':
                redirect = re.search(r"""window\.location\.href\s*=\s*['"](https://[^'"]+/e/[A-Za-z0-9]+/?)['"]""", markup)
                if redirect:
                    markup, embed = request(redirect[1], headers={'Referer': embed})
            parts = urlsplit(embed)
            origin = f'{parts.scheme}://{parts.netloc}'
            headers = {'Referer': embed, 'Origin': origin}
            players = BeautifulSoup(markup, 'html.parser').find_all('script')
            scripts = [unpack_player(str(script)) or str(script) for script in players]
            candidates = []
            if name == 'VAS' and '/api/stream' in markup:
                filecode = parts.path.rstrip('/').split('/')[-1]
                if filecode.isalnum():
                    endpoint = origin + '/api/stream'
                    if parts.query:
                        endpoint += '?' + parts.query
                    body, _ = request(endpoint, headers=headers, method='POST',
                                      body={'filecode': filecode, 'device': 'web', 'codecs': []})
                    candidates.append((json.loads(body).get('streaming_url'), 'hls'))
            elif name == 'VOE':
                for script in BeautifulSoup(markup, 'html.parser').select('script[type="application/json"]'):
                    try:
                        encoded = codecs.decode(json.loads(script.get_text())[0], 'rot_13')
                        for noise in ('@$', '^^', '~@', '%?', '*~', '!!', '#&', '_'):
                            encoded = encoded.replace(noise, '')
                        shifted = base64.b64decode(encoded, validate=True).decode('ascii')
                        data = json.loads(base64.b64decode(''.join(chr(ord(c) - 3) for c in reversed(shifted)), validate=True))
                        candidates.append((data.get('source'), 'hls'))
                    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                        continue
            elif name == 'ST':
                expression = re.search(r"""robotlink['"]\s*\)\.innerHTML\s*=\s*['"]([^'"]+)['"]\s*\+\s*(?:['"]{2}\s*\+\s*)?\(\s*['"]([^'"]+)['"]\s*\)((?:\.substring\(\s*\d+\s*\))+)""", markup)
                if expression:
                    offset = sum(int(value) for value in re.findall(r'\d+', expression[3]))
                    direct = urljoin(embed, expression[1] + expression[2][offset:])
                    if 'get_video' in urlsplit(direct).path:
                        candidates.append((direct, 'mp4'))
            else:
                if name == 'FST':
                    for script in scripts:
                        assignment = re.search(r'\b(?:var|let|const)\s+links\s*=\s*', script)
                        selection = re.search(r"""(?:['"]?file['"]?)\s*:\s*(links\.hls[234](?:\s*\|\|\s*links\.hls[234])*)""", script)
                        if assignment and selection:
                            try:
                                mapping = json.JSONDecoder().raw_decode(script, assignment.end())[0]
                                candidates.extend((urljoin(embed, mapping[key]), 'hls')
                                                  for key in re.findall(r'links\.(hls[234])', selection[1]) if mapping.get(key))
                            except (ValueError, TypeError, AttributeError):
                                continue
                candidates.extend((value, 'hls') for value in media_urls('\n'.join([markup, *scripts]), 'm3u8'))
            for value, kind in candidates:
                if value and public_url(value) and all(source.url != value for source in sources):
                    sources.append(MediaSource(value, headers, kind, strip_ts_prefix=kind == 'hls'))
        except (requests.RequestException, OSError, ValueError, AttributeError):
            continue
    return sources


def huangguo_sources(soup, url, identity):
    script = soup.select_one('script#videoInitialData')
    if not script:
        return []
    series, episode = identity.split('-')
    data = json.loads(script.get_text())
    if str(data.get('id')) != series or str(data.get('ep')) != episode:
        raise ValueError('黃果分集資料與網址不符。')
    if any(data.get(key) for key in ('videoApi', 'videoKey', 'videoIv')):
        return []
    root = ROOTS['huangguo']
    headers = {'Referer': url, 'Origin': root}
    target = data.get('videoSrc')
    cdn = {key: data.get('cdn' + key[0].upper() + key[1:]) for key in
           ('authKey', 'authValue', 'app', 'm3u8Enabled', 'otherEnabled')}
    if not target:
        body, _ = request(f'{root}/api/videos/{series}/episodes/{episode}/playback',
                          headers=headers, method='POST', body={})
        wrapper = json.loads(body)
        data = wrapper.get('data') or {}
        if (wrapper.get('status') != 1 and wrapper.get('code') != 200 or
                str(data.get('id')) != series or str(data.get('ep')) != episode or
                data.get('manifest_method') != 'GET'):
            return []
        target = data.get('streams', {}).get('main')
        cdn = data.get('cdn') or {}
    if not isinstance(target, str) or not public_url(target) or not urlsplit(target).path.lower().endswith('.m3u8'):
        return []
    scope = frozenset(name for name, flag in (('manifest', 'm3u8Enabled'), ('other', 'otherEnabled')) if cdn.get(flag) is True)
    auth = {}
    if scope:
        token, app = str(cdn.get('authValue') or ''), str(cdn.get('app') or '')
        if (str(cdn.get('authKey')).lower() != 'x-cdn-auth' or
                not re.fullmatch(r'[\x21-\x7e]{1,2048}', token) or not re.fullmatch(r'[\x21-\x7e]{1,64}', app)):
            return []
        auth = {'x-cdn-auth': token, 'x-cdn-app': app}
    return [MediaSource(target, headers, 'hls', cdn_headers=auth, cdn_for=scope)]


def resolve_media(url):
    site = identify(url)
    identity = page_id(site, url) if site else ''
    if not identity:
        return []
    pages = [url]
    if site == 'jable':
        pages.extend(f'https://{host}/videos/{identity}/' for host in ('jable.tv', 'fs1.app')
                     if host != urlsplit(url).hostname)
    last_error = None
    for page in pages:
        try:
            markup, final = request(page)
            if identify(final) != site or page_id(site, final) != identity:
                continue
            soup = BeautifulSoup(markup, 'html.parser')
            headers = {'Referer': final}
            if site == 'supjav':
                return supjav_sources(soup, final)
            if site == 'huangguo':
                return huangguo_sources(soup, final, identity)
            if site == 'hanime':
                candidates = mp4_sources(soup, final)
                if not candidates or not any(candidates.values()) or max(candidates.values()) < 1080:
                    try:
                        more, _ = request(f'{ROOTS[site]}/download?v={identity}', headers=headers)
                        for target, height in mp4_sources(BeautifulSoup(more, 'html.parser'), final).items():
                            candidates[target] = max(candidates.get(target, 0), height)
                    except (requests.RequestException, OSError, ValueError):
                        if not candidates:
                            raise
                return [MediaSource(target, headers, 'mp4', height) for target, height in candidates.items()]
            if site == 'missav':
                scripts = [unpack_player(str(node)) for node in soup.find_all('script') if 'eval(function' in str(node)]
                scripts.sort(key=lambda script: not bool(re.search(r'\bsource\s*=', script)))
                markup = '\n'.join([*scripts, markup])
            sources = [MediaSource(target, headers, 'hls') for target in media_urls(markup, 'm3u8')]
            if sources:
                return sources
        except (requests.RequestException, OSError, ValueError) as error:
            last_error = error
    if last_error is not None:
        raise last_error
    return []
