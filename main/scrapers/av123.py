import re
from bs4 import BeautifulSoup
from scrapers.base import BaseScraper
from utils.helpers import clean_code, parse_actress_from_title, parse_relative_time_to_date

class Av123Scraper(BaseScraper):
    def parse_list(self, html, url=""):
        if not html:
            return {"videos": [], "total_pages": 1, "current_page": 1}

        current_page = 1
        page_match = re.search(r'[?&]page=(\d+)', url)
        if page_match:
            current_page = int(page_match.group(1))

        soup = self.get_soup(html)
        
        total_pages = current_page
        for a in soup.select('ul.pagination a, a[href*="page="]'):
            m = re.search(r'page=(\d+)', a.get('href', ''))
            if m:
                total_pages = max(total_pages, int(m.group(1)))
        
        # If no explicit max page found, default to generous 500 pages
        if total_pages == current_page:
            total_pages = max(current_page, 500)

        results = []
        seen_codes = {}
        
        cards = soup.select('div.card')
        for card in cards:
            link = card.select_one('h3.card__title a, a.card__link, a.card__cover, a[href*="/tw/v/"]')
            if not link:
                continue
            href = link.get('href', '')
            if not href.startswith('http'):
                href = f"https://123av.com{href}" if href.startswith('/') else f"https://123av.com/{href}"
                
            title_el = card.select_one('h3.card__title, .card__title')
            title = title_el.get_text(strip=True) if title_el else link.get('title', '')
            if not title:
                title = link.get_text(strip=True)
                
            img_el = card.select_one('img.card__img, img')
            img = img_el.get('data-src') or img_el.get('src', '') if img_el else ''
            
            poster_div = card.select_one('.card__poster')
            preview = poster_div.get('data-preview', '') if poster_div else ''
            
            dur_el = card.select_one('.card__dur')
            duration = dur_el.get_text(strip=True) if dur_el else ''
            
            views_el = card.select_one('.card__views')
            views = views_el.get_text(' ', strip=True) if views_el else ''
            meta_el = card.select_one('.card__meta')
            meta_text = meta_el.get_text(" ", strip=True) if meta_el else ''
            upload_date, relative_time = parse_relative_time_to_date(meta_text)
            if not relative_time:
                relative_time = "最新"
            
            m_code = re.search(r'/tw/v/([a-zA-Z0-9_\-]+)', href)
            if m_code:
                raw_code = m_code.group(1).upper()
                raw_code = re.sub(r'-(?:UNCENSORED[-_]LEAKED|UNCENSORED|LEAKED|UB)$', '', raw_code, flags=re.I)
                code = clean_code(raw_code).upper()
            else:
                code = "UNKNOWN"
                
            if not code or code == "UNKNOWN":
                continue
            
            item_type = "一般"
            if "fc2" in code.lower() or "fc2" in href.lower():
                item_type = "FC2"
            elif "uncensored-leaked" in href.lower() or "無碼破解" in title:
                item_type = "無碼破解版"
            elif "uncensored" in href.lower():
                item_type = "無碼"
                
            clean_title = title.strip() if title else code
            if item_type == "FC2":
                actress = "素人"
            else:
                actress = parse_actress_from_title(clean_title, code)
                
            video_entry = {
                "code": code,
                "title": clean_title,
                "japanese_title": clean_title,
                "cover": img,
                "img": img,
                "preview": preview,
                "url": href,
                "type": item_type,
                "actress": actress,
                "duration": duration,
                "views": views,
                "relative_time": relative_time,
                "upload_date": upload_date,
                "source": "123av"
            }
            
            if code in seen_codes:
                existing_idx = seen_codes[code]
                if item_type == "無碼破解版" and results[existing_idx].get("type") != "無碼破解版":
                    results[existing_idx] = video_entry
                continue
                
            seen_codes[code] = len(results)
            results.append(video_entry)
            
        return {
            "videos": results,
            "total_pages": total_pages,
            "current_page": current_page
        }
