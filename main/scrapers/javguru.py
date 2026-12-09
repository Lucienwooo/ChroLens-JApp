import re
from scrapers.base import BaseScraper
from utils.helpers import clean_code
from bs4 import BeautifulSoup

class JavguruScraper(BaseScraper):
    def parse_list(self, html, url=""):
        results = []
        seen_codes = set()
        
        soup = self.get_soup(html)
        
        # Javguru video links typically start with https://jav.guru/\d+/
        links = soup.find_all('a', href=re.compile(r'^https://jav\.guru/\d+/[^/]+/?$'))
        
        link_data = {}
        for a_tag in links:
            href = a_tag.get('href')
            if not href:
                continue
            
            if href not in link_data:
                link_data[href] = {"title": "", "img": ""}
            
            title = a_tag.get('title', '')
            if not title:
                title = a_tag.get_text(strip=True)
            if title and not link_data[href]["title"]:
                link_data[href]["title"] = title
                
            img_tag = a_tag.find('img')
            if img_tag and img_tag.get('src'):
                link_data[href]["img"] = img_tag.get('src')
                
        for link, data in link_data.items():
            title = data["title"]
            img = data["img"]
            
            m_code = re.search(r'([A-Z0-9]+-[0-9]+)', title.upper() if title else link.upper())
            if m_code:
                code = clean_code(m_code.group(1)).upper()
            else:
                code = "UNKNOWN"
                
            if code in seen_codes or code == "UNKNOWN":
                continue
            seen_codes.add(code)
            
            results.append({
                "code": code,
                "title": title.strip() if title else code,
                "cover": img,
                "preview": "",
                "url": link,
                "type": "歐美無碼",
                "actress": "未知",
                "relative_time": "最新",
                "upload_date": "",
                "source": "javguru"
            })
            
        return results
