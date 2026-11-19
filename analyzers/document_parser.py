import codecs
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse, urljoin
from config import REQUEST_TIMEOUT
from .url_utils import normalize_url, get_base_url, is_internal_link
from .utils import create_session, BlockedAddressError, decode_html

# Content types that can never be an HTML document. Anything else (including a
# missing or wrong header) is parsed, as long as the body looks like markup.
_NON_HTML_PREFIXES = ('image/', 'audio/', 'video/', 'font/')
_NON_HTML_TYPES = frozenset({
    'application/pdf', 'application/zip', 'application/gzip', 'application/x-gzip',
    'application/octet-stream', 'application/json', 'application/javascript',
    'text/css', 'text/javascript',
})
_MARKUP_START_RE = re.compile(rb'^\s*<', re.ASCII)


class DocumentParser:
    def __init__(self, url: str, session=None):
        self.original_url = url
        self.url = normalize_url(url)
        self.final_url = self.url
        self.base_url = get_base_url(self.url)
        self.domain = urlparse(self.url).netloc
        self.html = None
        self.soup = None
        self.status_code = None
        self.response_time = None
        self.error = None
        self.headers = None
        self.session = session or create_session()

    def _looks_like_markup(self, content: bytes) -> bool:
        head = content[:1024]
        for bom in (codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
            if head.startswith(bom):
                return True
        return bool(_MARKUP_START_RE.match(head))

    def fetch(self) -> dict:
        start_time = time.perf_counter()
        try:
            response = self.session.get(
                self.url,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
                verify=True
            )
            try:
                content = response.content
            finally:
                response.close()
            self.response_time = round(time.perf_counter() - start_time, 3)
            self.status_code = response.status_code
            self.headers = dict(response.headers)
            content_type = response.headers.get('Content-Type', '')
            mime = content_type.split(';', 1)[0].strip().lower()
            if (mime.startswith(_NON_HTML_PREFIXES) or mime in _NON_HTML_TYPES) and not self._looks_like_markup(content):
                self.error = f"Not an HTML page: server returned '{mime}' content"
                return self._failure()
            # Follow the redirect chain: links, robots.txt and the SSL check must
            # refer to the page that was actually analyzed.
            if response.url:
                self.final_url = response.url
                self.base_url = get_base_url(self.final_url)
                self.domain = urlparse(self.final_url).netloc
            self.html = decode_html(content, content_type)
            self.soup = BeautifulSoup(self.html, 'lxml')
            return {
                'success': True,
                'status_code': self.status_code,
                'response_time': self.response_time,
                'html': self.html,
                'soup': self.soup,
                'error': None,
                'headers': self.headers,
                'url': self.url,
                'final_url': self.final_url,
                'redirected': self.final_url != self.url,
                'base_url': self.base_url,
                'domain': self.domain
            }
        except requests.exceptions.Timeout:
            self.error = f"Timeout: No response received within {REQUEST_TIMEOUT} seconds"
        except requests.exceptions.SSLError as e:
            self.error = f"SSL Error: {str(e)}"
        except BlockedAddressError as e:
            self.error = (f"{e}. Requests to local/private network addresses are not allowed "
                          f"(set ALLOW_PRIVATE_TARGETS=true to analyze a local site)")
        except requests.exceptions.ConnectionError:
            self.error = "Connection Error: Unreachable server"
        except requests.exceptions.TooManyRedirects:
            self.error = "Request Error: Too many redirects"
        except requests.exceptions.RequestException as e:
            self.error = f"Request Error: {str(e)}"
        except Exception as e:
            self.error = f"Unexpected Error: {str(e)}"
        self.response_time = round(time.perf_counter() - start_time, 3)
        return self._failure()

    def _failure(self) -> dict:
        return {
            'success': False,
            'status_code': self.status_code,
            'response_time': self.response_time,
            'html': None,
            'soup': None,
            'error': self.error,
            'headers': self.headers,
            'url': self.url,
            'final_url': self.final_url,
            'redirected': self.final_url != self.url,
            'base_url': self.base_url,
            'domain': self.domain
        }

    def resolve_url(self, href: str) -> str:
        if not href:
            return None
        return urljoin(self.final_url, href)

    def is_internal_link(self, url: str) -> bool:
        return is_internal_link(url, self.domain)
