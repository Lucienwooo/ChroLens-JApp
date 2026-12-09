"""Preserve alternate sources while keeping JApp's existing card representation."""

import re
import unicodedata
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

from utils.helpers import clean_code

MISSING = {'', '未知', 'unknown', 'none', 'n/a', '女優'}
PADDING = re.compile(r'[\W_]+', re.UNICODE)


def source_urls(*videos):
    return list(dict.fromkeys(url for video in videos
                              for url in (video.get('url'), *(video.get('source_urls') or []))
                              if isinstance(url, str) and url.startswith(('https://', 'http://'))))[:12]


def normalized(value):
    return PADDING.sub('', unicodedata.normalize('NFKC', str(value or '')).casefold())


def merge_search_results(videos):
    results = {}
    for entry in videos:
        code = clean_code(entry.get('code'))
        if not code or code == 'UNKNOWN' or not entry.get('url'):
            continue
        row = dict(entry, code=code)
        existing = results.get(code)
        if not existing:
            row['source_urls'] = source_urls(row)
            results[code] = row
            continue
        if row.get('type') == '無碼破解版' and existing.get('type') != '無碼破解版':
            primary, alternate = row, existing
        else:
            primary, alternate = existing, row
        normal_types = (None, '', '一般', '正常版')
        primary_type, alternate_type = primary.get('type'), alternate.get('type')
        if primary_type == alternate_type or (primary_type in normal_types and alternate_type in normal_types):
            primary['source_urls'] = source_urls(primary, alternate)
        else:
            primary['source_urls'] = source_urls(primary)
        labels = [primary.get(key) for key in ('title', 'japanese_title', 'actress')]
        labels.extend(alternate.get(key) for key in ('title', 'japanese_title', 'actress'))
        labels.extend(primary.get('search_labels', ()))
        labels.extend(alternate.get('search_labels', ()))
        primary['search_labels'] = list(dict.fromkeys(value for value in labels if value))[:24]
        for key in ('title', 'japanese_title', 'img', 'actress', 'upload_date', 'preview'):
            current = str(primary.get(key) or '')
            fallback = alternate.get(key)
            if (current.casefold() in MISSING or (key == 'img' and 'unsplash' in current)) and fallback:
                primary[key] = fallback
        results[code] = primary
    return list(results.values())


def rank_search_results(videos, query, date_key):
    search = normalized(query)
    terms = [normalized(term) for term in query.split() if normalized(term)]

    def rank(video):
        if search == normalized(video.get('code')):
            return 4
        fields = [normalized(video.get(key)) for key in ('actress', 'title', 'japanese_title')]
        fields.extend(normalized(label) for label in video.get('search_labels', ()))
        if search in fields:
            return 3
        if any(search in field for field in fields):
            return 2
        return int(bool(terms) and all(any(term in field for field in fields) for term in terms))

    return sorted(videos, key=lambda row: (rank(row), date_key(row)), reverse=True)



def catalog_has_next(markup, url, page):
    soup = BeautifulSoup(markup, 'html.parser')
    current = urlsplit(url)
    for link in soup.select('.pagination a[href], .wp-pagenavi a[href], .nav-links a[href], '
                            '.page-numbers[href], a[rel="next"], a.next[href]'):
        if link.get('aria-disabled') == 'true':
            continue
        target = urlsplit(urljoin(url, link['href']))
        if target.hostname != current.hostname:
            continue
        path_page = re.search(r'/page/(\d+)/?$', target.path)
        target_page = (parse_qs(target.query).get('page') or ([path_page[1]] if path_page else []))
        if target_page and target_page[0].isdigit() and int(target_page[0]) > page:
            return True
    return False
