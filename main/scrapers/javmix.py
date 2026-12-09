import re
from bs4 import BeautifulSoup
from scrapers.base import BaseScraper
from utils.helpers import clean_code, parse_actress_from_title

class JavmixScraper(BaseScraper):
    def parse_list(self, html, url=""):
        if not html:
            return {"videos": [], "total_pages": 1, "current_page": 1}

        current_page = 1
        page_match = re.search(r'/page/(\d+)/', url)
        if page_match:
            current_page = int(page_match.group(1))

        soup = self.get_soup(html)
        
        total_pages = current_page
        pages_span = soup.find('span', class_='pages')
        if pages_span:
            pages_text = pages_span.get_text()
            m = re.search(r'\d+\s*/\s*([\d,]+)', pages_text)
            if m:
                total_pages = int(m.group(1).replace(',', ''))
        else:
            page_nums = []
            for a in soup.find_all('a', href=re.compile(r'/page/(\d+)/')):
                m = re.search(r'/page/(\d+)/', a['href'])
                if m:
                    page_nums.append(int(m.group(1)))
            if page_nums:
                total_pages = max(max(page_nums), current_page)
            else:
                total_pages = max(current_page, 100)

        results = []
        seen_codes = set()
        
        links = soup.find_all('a', href=re.compile(r'^https://javmix\.tv/.*'))
        
        for a_tag in links:
            href = a_tag.get('href', '')
            if not href or href == 'https://javmix.tv/' or 'category' in href or 'tag' in href or 'page' in href or 'mylist' in href or 'history' in href or 'popularity' in href or 'contact' in href or 'actress' in href or 'series' in href or 'maker' in href or 'label' in href or 'director' in href or 'soaring' in href:
                continue
                
            title = a_tag.get('title', '')
            if not title:
                title = a_tag.get_text(strip=True)
                
            img_tag = a_tag.find('img')
            img = img_tag.get('src') if img_tag else ""
            if not img and img_tag and img_tag.get('data-src'):
                img = img_tag.get('data-src')
                
            if not title and not img:
                continue
                
            m_code = re.search(r'/mx-(?:x_)?([a-zA-Z0-9\-]+)', href.lower())
            if m_code:
                raw_code = m_code.group(1).upper()
                if '-' in raw_code:
                    code = raw_code
                else:
                    m = re.match(r'^([A-Z0-9]*?[A-Z]+)(\d+.*)$', raw_code)
                    if m:
                        code = f"{m.group(1)}-{m.group(2)}"
                    else:
                        code = raw_code
                code = clean_code(code).upper()
            else:
                code = "UNKNOWN"
                
            if code in seen_codes or code == "UNKNOWN":
                continue
            seen_codes.add(code)
            
            item_type = "一般"
            if "fc2" in code.lower() or "fc2" in href.lower():
                item_type = "FC2"
            elif "uncensored" in href.lower() or "無碼" in title or "xvideo" in href.lower():
                item_type = "無碼破解版"
                
            upload_date = ""
            parent = a_tag.find_parent('div', class_=re.compile(r'post|item'))
            if parent:
                time_div = parent.find('div', class_='post-list-time')
                if time_div:
                    upload_date = time_div.get_text(strip=True)
            
            clean_title = title.strip() if title else code
            if item_type == "FC2":
                actress = "素人"
            else:
                actress = parse_actress_from_title(clean_title, code)
            
            results.append({
                "code": code,
                "title": clean_title,
                "japanese_title": clean_title,
                "cover": img,
                "preview": "",
                "url": href,
                "type": item_type,
                "actress": actress,
                "relative_time": "最新",
                "upload_date": upload_date,
                "source": "javmix"
            })
            
        return {"videos": results, "total_pages": total_pages, "current_page": current_page}
