"""Actress name parsing, validation and normalization shared by every metadata path."""

import re
import unicodedata

UNKNOWN = '未知'
AMATEUR = '素人'

PLACEHOLDERS = {
    '', '未知', '未知女優', '未知演員', '新加入', '女優', '女优', '演員', 'unknown', 'n/a', 'na',
    'none', 'null', 'undefined', '-', '--', 'cached actress', 'actress', 'actresses',
}

# Substrings that never appear in a performer name but often leak in from titles,
# site labels or scraper fallbacks.
JUNK_TERMS = (
    '系列', 'シリーズ', '不明', '無資料', '无资料', '資料', '在線', '在线', '線上', '线上', '首發', '首发',
    '限量', '限定', '字幕', '中文', '無碼', '无码', '無修正', '破解', '流出', '女優', '女优', '男優',
    '合集', '精選', '精选', '特輯', '特辑', '作品', '出演', '動画', '動畫', '影片', '觀看', '观看',
    '下載', '下载', '高清', '完整版', '人妻', '熟女', '巨乳', '美乳', '中出', '筆下ろし', '本番',
    '獨家', '独家', '配信', '排行', '名單', '名单', '推薦', '推荐', '最新', '熱門', '热门', '專屬', '专属',
    '企劃', '企画', '企画', '監督', '监督', '撮影', 'ベスト', '総集編', '總集編', '時間', '番組', '解禁',
    '在籍', '寫真', '写真', '素人人', '分鐘', '分钟',
    'さん', 'ちゃん', 'たち', 'お姉', '彼女', '女子', '義母', '義姉', '義妹', '奥さん', '先生', '上司',
    '部下', '同僚', '後輩', '先輩', '痴漢', '痴女', '癡漢', '少女', 'ナンパ', 'デビュー', 'セックス',
    'エッチ', '老師', '老师', '姐姐', '妹妹', '媽媽', '妈妈', '老婆', '女友', '同事', '鄰居', '邻居',
    '學生', '学生', '美女', '新人', '出道', '首次', '初次',
)
# Grammar characters that show up in Chinese title fragments but not in kanji-only names.
TITLE_CHARS = set('的是你我他她們们被讓让卻却了嗎吗吧呢這这那很都就把給给想沒没還还對对從从')
KANA_RE = re.compile(r'[\u3040-\u30ff]')
LATIN_JUNK = {
    'tv', 'av', 'hd', 'fhd', 'uhd', '4k', 'vr', 'wiki', 'cached', 'actress', 'actresses', 'unknown',
    'best', 'rookie', 'series', 'none', 'null', 'undefined', 'leaked', 'uncensored', 'censored',
    'jav', 'porn', 'sex', 'video', 'videos', 'online', 'free', 'full', 'new', 'hot', 'top',
}

CJK = r'぀-ヿ㐀-䶿一-鿿豈-﫿々ー'
CJK_RE = re.compile(f'[{CJK}]')
LATIN_RE = re.compile(r'[A-Za-z]')
EDGE_SYMBOLS = re.compile(r'^[\s*＊○●◯◎・·•\-_~～/\\|,，、.。:：;；!！?？\'"「」『』【】\[\]]+|'
                          r'[\s*＊○●◯◎・·•\-_~～/\\|,，、.。:：;；!！?？\'"「」『』【】\[\]]+$')
ALLOWED_RE = re.compile(f"^[{CJK}A-Za-zÀ-ɏ・·\\s.'\\-]+$")
OPEN = '(（'
CLOSE = ')）'
SEPARATORS = set(',，、+＋/／;；\n')


def name_key(name):
    return re.sub(r'[\s・·.\'\-]+', '', unicodedata.normalize('NFKC', str(name or '')).casefold())


def _clean_token(name):
    text = unicodedata.normalize('NFKC', str(name or '')).replace('**', '')
    text = re.sub(r'\s+', ' ', text).strip()
    previous = None
    while previous != text:
        previous = text
        text = EDGE_SYMBOLS.sub('', text).strip()
    return text


def is_plausible_actress(name):
    """Return True when the text looks like a single performer name."""
    text = _clean_token(name)
    if not text or text.casefold() in PLACEHOLDERS or text == AMATEUR:
        return False
    if re.search(r'\d', text) or not ALLOWED_RE.match(text):
        return False
    lowered = text.casefold()
    if any(term.casefold() in lowered for term in JUNK_TERMS):
        return False
    has_cjk = bool(CJK_RE.search(text))
    has_latin = bool(LATIN_RE.search(text))
    if has_cjk and has_latin:
        return False
    if has_latin:
        words = [w for w in re.split(r"[\s.\-']+", lowered) if w]
        if not words or len(words) > 4 or any(w in LATIN_JUNK for w in words):
            return False
        letters = len(re.sub(r'[^a-zÀ-ɏ]', '', lowered))
        return 2 <= letters <= 30
    core = re.sub(r'[\s・·]', '', text)
    if not 2 <= len(core) <= 10:
        return False
    if not KANA_RE.search(core) and (len(core) > 6 or any(char in TITLE_CHARS for char in core)):
        return False
    parts = text.split(' ')
    if len(parts) > 2 or any(len(part) > 5 for part in parts if len(parts) == 2):
        return False
    return True


def _split_top_level(value):
    """Split on separators that are not inside parentheses."""
    parts, depth, current = [], 0, []
    for char in value:
        if char in OPEN:
            depth += 1
        elif char in CLOSE:
            depth = max(0, depth - 1)
        if depth == 0 and char in SEPARATORS:
            parts.append(''.join(current))
            current = []
        else:
            current.append(char)
    parts.append(''.join(current))
    return [part.strip() for part in parts if part.strip()]


def _primary_and_aliases(entry):
    primary, aliases, depth, buffer = [], [], 0, []
    for char in entry:
        if char in OPEN:
            if depth == 0:
                buffer = []
            else:
                buffer.append(' ')
            depth += 1
            continue
        if char in CLOSE:
            depth = max(0, depth - 1)
            if depth == 0:
                aliases.extend(re.split(r'[,，、/／;；\s]+\s*|\s{2,}', ''.join(buffer)))
            else:
                buffer.append(' ')
            continue
        (buffer if depth else primary).append(char)
    if depth and buffer:
        aliases.extend(re.split(r'[,，、/／;；]+', ''.join(buffer)))
    return _clean_token(''.join(primary)), [_clean_token(a) for a in aliases if _clean_token(a)]


def parse_performers(value):
    """Return [{'name', 'aliases'}] with junk dropped and alias groups merged."""
    if isinstance(value, (list, tuple)):
        value = ', '.join(str(v) for v in value if v)
    text = unicodedata.normalize('NFKC', str(value or '')).replace('**', '')
    text = re.sub(r'(?:^|(?<=[\s,，、]))N/A(?=$|[\s,，、])', '、', text, flags=re.I)
    groups = []
    for entry in _split_top_level(text):
        primary, aliases = _primary_and_aliases(entry)
        names, seen = [], set()
        for n in [primary, *aliases]:
            if is_plausible_actress(n) and name_key(n) not in seen:
                seen.add(name_key(n))
                names.append(n)
        if not names:
            continue
        keys = {name_key(n) for n in names}
        merged = None
        for group in groups:
            if group['keys'] & keys:
                merged = group
                break
        if merged:
            for n in names:
                if name_key(n) not in merged['keys']:
                    merged['aliases'].append(n)
                    merged['keys'].add(name_key(n))
        else:
            groups.append({'name': names[0], 'aliases': names[1:], 'keys': keys})
    return [{'name': g['name'], 'aliases': g['aliases']} for g in groups]


def format_performers(groups):
    return ', '.join(
        f"{g['name']} ({'、'.join(g['aliases'])})" if g['aliases'] else g['name'] for g in groups
    )


def clean_actress_value(value, default=UNKNOWN):
    """Normalize an actress field; keep the amateur marker; fall back to default."""
    raw = _clean_token(value if not isinstance(value, (list, tuple)) else ', '.join(map(str, value)))
    groups = parse_performers(value)
    if groups:
        return format_performers(groups)
    if raw == AMATEUR or (AMATEUR in raw and not any(t in raw for t in ('系列', 'TV', '人妻'))):
        return AMATEUR if raw == AMATEUR else default
    return default


def actress_search_terms(value, limit=3):
    terms = []
    for group in parse_performers(value):
        for name in [group['name'], *group['aliases']]:
            if name not in terms:
                terms.append(name)
    return terms[:limit]
