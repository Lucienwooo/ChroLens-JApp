import re
import sys

from utils.actress_names import is_plausible_actress

def safe_print(*args, **kwargs):
    if not sys.is_finalizing():
        try:
            print(*args, **kwargs)
        except:
            pass

def find_free_port():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]

def normalize_search_query(query):
    from constants import SEARCH_NORMAL_REGEX, SEARCH_FC2_REGEX
    if not query:
        return ""
    q = query.strip()
    match1 = re.match(SEARCH_NORMAL_REGEX, q)
    if match1:
        return f"{match1.group(1).upper()}-{match1.group(2)}"
    match2 = re.match(SEARCH_FC2_REGEX, q, re.I)
    if match2:
        prefix = "FC2"
        if match2.group(2):
            prefix += "-PPV"
        return f"{prefix}-{match2.group(3)}"
    return q

def is_valid_actress_name(name):
    if not name or name in ["未知", "Unknown", "N/A", "", "None", "undefined", "新加入", "女優"]:
        return False
    return True

def clean_code(code):
    if not code:
        return ""
    c = str(code).strip()
    m_fc2 = re.search(r'FC2[-_]?(?:PPV)?[-_]?(\d+)', c, re.IGNORECASE)
    if m_fc2:
        return f"FC2-{m_fc2.group(1)}"
    return c.upper()

def get_123av_url(code):
    if not code:
        return ""
    c = str(code).strip()
    m_fc2 = re.search(r'FC2[-_]?(?:PPV)?[-_]?(\d+)', c, re.IGNORECASE)
    if m_fc2:
        return f"https://123av.com/tw/v/fc2-ppv-{m_fc2.group(1)}"
    clean = clean_code(c).lower()
    return f"https://123av.com/tw/v/{clean}"

def parse_actress_from_title(title, code=""):
    if not title:
        return "未知"
    t = str(title).strip()
    if code:
        t = re.sub(re.escape(str(code)), '', t, flags=re.IGNORECASE).strip()
    t = re.sub(r'^[\[【\(（].*?[\]】\)）]', '', t).strip()
    
    stop_words = {
        "エロ動画", "Javmix", "TV", "HD", "720p", "1080p", "FHD", "4K", "合集", "中文字幕", 
        "中文", "破解", "無碼", "一般", "精選", "前篇", "後篇", "下卷", "上卷", "高清", "字幕",
        "流出", "素人", "中出", "巨乳", "美乳", "爆乳", "潮吹", "自慰", "獨家", "先行", "配信",
        "限定", "無修正", "特別版", "完整版", "系列", "特輯", "推薦", "排行", "最新", "經典"
    }
    
    m_trail = re.search(r'[\s\-——～~]+\s*([一-龥ぁ-んァ-ヶa-zA-Z\s]{2,12})$', t)
    if m_trail:
        cand = m_trail.group(1).strip()
        if cand and cand not in stop_words and not any(sw in cand for sw in stop_words) and is_plausible_actress(cand):
            return cand
            
    m_paren = re.search(r'[（\(]([一-龥ぁ-んァ-ヶ]{2,8})[）\)]$', t)
    if m_paren:
        cand = m_paren.group(1).strip()
        if cand not in stop_words and is_plausible_actress(cand):
            return cand
            
    m_end = re.search(r'([一-龥ぁ-んァ-ヶ]{2,5})$', t)
    if m_end:
        cand = m_end.group(1).strip()
        if cand not in stop_words and not any(sw in cand for sw in stop_words) and is_plausible_actress(cand):
            return cand
            
    return "未知"

def get_resource_path(rel_path):
    import os
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, rel_path)
    return os.path.join(os.path.abspath("."), rel_path)

def get_data_path(filename):
    import os
    if getattr(sys, 'frozen', False):
        return os.path.join(os.path.dirname(sys.executable), filename)
    else:
        return os.path.join(os.path.abspath("."), filename)

def add_cache_buster(url):
    import time
    if '?' in url:
        return f"{url}&_cb={int(time.time()*1000)}"
    return f"{url}?_cb={int(time.time()*1000)}"

def parse_relative_time_to_date(text, base_date=None):
    if not text:
        return "", ""
    import datetime
    if base_date is None:
        base_date = datetime.date.today()
        
    t = str(text).strip()
    
    m_direct = re.search(r'(\d{4})[-\/\.:](\d{1,2})[-\/\.:](\d{1,2})', t)
    if m_direct:
        y, m, d = int(m_direct.group(1)), int(m_direct.group(2)), int(m_direct.group(3))
        d_str = f"{y:04d}-{m:02d}-{d:02d}"
        return d_str, t
        
    delta_days = 0
    m_year = re.search(r'(\d+)\s*(?:年|year)', t)
    m_month = re.search(r'(\d+)\s*(?:個?月|month)', t)
    m_week = re.search(r'(\d+)\s*(?:週|周|week)', t)
    m_day = re.search(r'(\d+)\s*(?:天|日|day)', t)
    
    if m_year:
        delta_days += int(m_year.group(1)) * 365
    if m_month:
        delta_days += int(m_month.group(1)) * 30
    if m_week:
        delta_days += int(m_week.group(1)) * 7
    if m_day:
        delta_days += int(m_day.group(1))
        
    calc_date = base_date - datetime.timedelta(days=delta_days)
    date_str = calc_date.strftime("%Y-%m-%d")
    
    m_rel = re.search(r'(\d+\s*(?:年|個?月|週|周|天|日|小時|分|秒)[^\d\s<]*前?)', t)
    rel_str = m_rel.group(1).strip() if m_rel else t
    return date_str, rel_str
