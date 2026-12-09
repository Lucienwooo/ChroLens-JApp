import re
from bs4 import BeautifulSoup
from scrapers.base import BaseScraper
from utils.helpers import clean_code

class NjavScraper(BaseScraper):
    def parse_list(self, html, url=""):
        results = []
        seen_codes = set()
        
        soup = self.get_soup(html)
        
        # Look for video items
        # Usually njav uses <div class="col-6 col-sm-4 col-lg-3"> or similar for video grid
        video_divs = soup.find_all('div', class_=re.compile(r'col-'))
        
        for div in video_divs:
            a_tag = div.find('a', href=re.compile(r'^https://njav\.tv/zh/v/'))
            if not a_tag:
                continue
                
            href = a_tag.get('href')
            
            title_tag = div.find('div', class_='title')
            title = title_tag.get_text(strip=True) if title_tag else a_tag.get('title', '')
            
            img_tag = div.find('img')
            img = ""
            if img_tag:
                img = img_tag.get('data-src') or img_tag.get('src', '')
                
            m_code = re.search(r'([A-Z0-9]+-[0-9]+)', title.upper() if title else href.upper())
            if m_code:
                code = clean_code(m_code.group(1)).upper()
            else:
                code = "UNKNOWN"
                
            if code in seen_codes or code == "UNKNOWN":
                continue
            seen_codes.add(code)
            
            # Type detection
            item_type = "一般"
            if "fc2" in code.lower() or "fc2" in href.lower():
                item_type = "FC2"
            elif "uncensored" in href.lower() or "無碼" in title:
                item_type = "無碼破解版"
                
            results.append({
                "code": code,
                "title": title.strip() if title else code,
                "cover": img,
                "preview": "",
                "url": href,
                "type": item_type,
                "actress": "未知",
                "relative_time": "最新",
                "upload_date": "",
                "source": "njav"
            })
            
        return results
