import urllib.request
import urllib.error
import requests
import concurrent.futures
from utils.helpers import safe_print, add_cache_buster
from constants import DEFAULT_USER_AGENT

_executor = concurrent.futures.ThreadPoolExecutor(max_workers=10)

def fetch_html_content(url, global_api=None):
    url = add_cache_buster(url)
    needs_playwright = any(domain in url for domain in ["javhdporn.net", "supjav.com", "jav.guru", "njav.tv", "missav.ws", "javbus.com", "javmix.tv"])
    
    if needs_playwright and global_api:
        try:
            html = global_api.playwright_fetch_html(url)
            if html:
                return True, html
        except Exception as pe:
            safe_print(f"Playwright fetch fallback failed for {url}: {pe}")
            
    headers = {
        'User-Agent': DEFAULT_USER_AGENT,
        'Accept-Language': 'zh-TW,zh;q=0.9,en;q=0.8',
        'Referer': 'https://jav.guru/' if 'jav.guru' in url else ('https://tcav.85xvideo.com/' if 'tcav.85xvideo.com' in url else 'https://google.com/'),
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache'
    }
    
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return True, r.read().decode('utf-8', errors='ignore')
    except Exception as urllib_err:
        if global_api and global_api.browser_context:
            try:
                html = global_api.playwright_fetch_html(url)
                if html:
                    return True, html
            except Exception:
                pass
        return False, ""

def check_url_alive(url, timeout=3):
    """檢查網址是否可以正常連線 (避免將拒絕連線的網址傳給前端 iframe)"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': DEFAULT_USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status < 400
    except Exception as e:
        safe_print(f"[HealthCheck] URL unreachable ({url}): {e}")
        return False

def fetch_image_bytes(url, referer=None):
    headers = {'User-Agent': DEFAULT_USER_AGENT}
    if referer:
        headers['Referer'] = referer
    elif "missav.com" in url:
        headers['Referer'] = "https://missav.com/"
        
    try:
        # 忽略 SSL 警告
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        r = requests.get(url, stream=True, timeout=4, headers=headers, verify=False)
        if r.status_code == 200:
            return r.content
    except Exception as e:
        safe_print(f"[ImageProxy] Fetch failed for {url}: {e}")
    return b""

def run_in_executor(func, *args, **kwargs):
    return _executor.submit(func, *args, **kwargs)
