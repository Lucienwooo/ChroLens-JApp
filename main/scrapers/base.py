from bs4 import BeautifulSoup
from utils.helpers import clean_code

class BaseScraper:
    def __init__(self, global_api=None):
        self.global_api = global_api

    def fetch(self, url):
        from network.http_client import fetch_html_content
        success, html = fetch_html_content(url, self.global_api)
        return success, html

    def parse_list(self, html, url=""):
        raise NotImplementedError("parse_list must be implemented by subclasses")
    
    def get_soup(self, html):
        return BeautifulSoup(html, 'html.parser')
