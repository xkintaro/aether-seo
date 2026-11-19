import io
import re
import zlib
import xml.etree.ElementTree as ET
from xml.sax.saxutils import unescape as _xml_unescape
from urllib.parse import urljoin, urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from config import REQUEST_TIMEOUT, MAX_CONCURRENT_REQUESTS, ECO_MODE, ECO_MAX_WORKERS, HEAD_FALLBACK_CODES
from .utils import get_status_text, get_status_type, create_session, BlockedAddressError, decode_html

# Google only reads the first 500 KiB of robots.txt; anything beyond is ignored.
_ROBOTS_MAX_BYTES = 512 * 1024
# Per-file safety bounds (not limits on how many URLs are checked). The sitemap protocol
# caps a sitemap at 50 MB uncompressed; these leave plenty of headroom while stopping
# endless responses and gzip bombs from exhausting memory.
_SITEMAP_MAX_BYTES = 100 * 1024 * 1024
# Sitemap indexes must not nest per the protocol; allow a few levels, cycles are tracked separately.
_SITEMAP_MAX_DEPTH = 5
_XML_DECL_RE = re.compile(rb'<!(?:DOCTYPE|ENTITY)', re.IGNORECASE)
_LOC_RE = re.compile(rb'<(?:\w+:)?loc\b[^>]*>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</(?:\w+:)?loc>', re.IGNORECASE | re.DOTALL)


class _TooLarge(Exception):
    pass


def _parallel_map(fn, items, max_workers, on_error):
    """Run fn over items concurrently; an exception in one item never kills the others."""
    results = []
    if not items:
        return results
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(items)))) as executor:
        futures = {executor.submit(fn, item): item for item in items}
        for future in as_completed(futures):
            item = futures[future]
            try:
                results.append(future.result())
            except Exception as e:
                results.append(on_error(item, e))
    return results


def _strip_ns(tag) -> str:
    if not isinstance(tag, str):
        return ''
    return tag.rsplit('}', 1)[-1].lower()


def _read_body(response, max_bytes: int, truncate: bool = False) -> bytes:
    """Read a streamed (already content-decoded) body, refusing/truncating beyond max_bytes."""
    buf = bytearray()
    for chunk in response.iter_content(chunk_size=64 * 1024):
        buf += chunk
        if len(buf) > max_bytes:
            if truncate:
                return bytes(buf[:max_bytes])
            raise _TooLarge()
    return bytes(buf)


def _gunzip(data: bytes, max_bytes: int) -> bytes:
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = decompressor.decompress(data, max_bytes + 1)
    if len(out) > max_bytes:
        raise _TooLarge()
    return out


class SitemapRobotAnalyzer:
    def __init__(self, base_url: str, session=None):
        self.base_url = base_url.rstrip('/')
        self.session = session or create_session()
        self._max_workers = ECO_MAX_WORKERS if ECO_MODE else MAX_CONCURRENT_REQUESTS

    def analyze(self) -> dict:
        robots = self._analyze_robots()
        sitemap = self._analyze_sitemap(robots.get('sitemaps', []))
        return {
            'robots': robots,
            'sitemap': sitemap,
            'summary': self._generate_summary(robots, sitemap)
        }

    def _analyze_robots(self) -> dict:
        robots_url = f'{self.base_url}/robots.txt'
        try:
            with self.session.get(robots_url, timeout=REQUEST_TIMEOUT, stream=True) as response:
                status_code = response.status_code
                content_type = (response.headers.get('Content-Type') or '').lower()
                raw = _read_body(response, _ROBOTS_MAX_BYTES, truncate=True) if status_code == 200 else b''
            if status_code == 200:
                # response.text would guess ISO-8859-1 for text/plain without charset.
                content = decode_html(raw, content_type).lstrip('﻿')
                head = content.lstrip()[:200].lower()
                if 'html' in content_type and (head.startswith('<!doctype html') or head.startswith('<html')):
                    # Typical SPA/soft-404: an HTML page served for every path.
                    return {
                        'exists': False,
                        'url': robots_url,
                        'status_code': status_code,
                        'content': None,
                        'parsed': None,
                        'sitemaps': [],
                        'status': 'warning',
                        'message': 'robots.txt not found (server returned an HTML page instead)'
                    }
                parsed = self._parse_robots(content)
                # Sitemap: values may be relative; resolve against robots.txt location.
                sitemaps = [urljoin(robots_url, s) for s in parsed.get('sitemaps', [])]
                parsed['sitemaps'] = sitemaps
                return {
                    'exists': True,
                    'url': robots_url,
                    'status_code': status_code,
                    'content': content,
                    'content_preview': content[:1000] if len(content) > 1000 else content,
                    'parsed': parsed,
                    'sitemaps': sitemaps,
                    'blocks_all_crawlers': parsed.get('blocks_all', False),
                    'status': 'success',
                    'message': 'robots.txt file exists'
                }
            return {
                'exists': False,
                'url': robots_url,
                'status_code': status_code,
                'content': None,
                'parsed': None,
                'sitemaps': [],
                'status': 'warning',
                'message': f'robots.txt not found (HTTP {status_code})'
            }
        except Exception as e:
            return {
                'exists': False,
                'url': robots_url,
                'status_code': None,
                'content': None,
                'parsed': None,
                'sitemaps': [],
                'status': 'error',
                'message': f'Failed to access robots.txt: {str(e)}'
            }

    def _parse_robots(self, content: str) -> dict:
        """Parse robots.txt following RFC 9309 grouping.

        Consecutive User-agent lines form one group and the following rules apply to every
        agent of that group. Sitemap/Host lines are global and don't end a group.
        """
        result = {
            'user_agents': {},
            'sitemaps': [],
            'host': None,
            'blocks_all': False
        }
        ua_keys = {}  # lower-case agent -> key used in result['user_agents']
        current_group = []
        last_was_agent = False
        for line in content.splitlines():
            line = line.split('#', 1)[0].strip()
            if not line or ':' not in line:
                continue
            directive, value = line.split(':', 1)
            directive = directive.strip().lower()
            value = value.strip()
            if directive in ('user-agent', 'useragent'):
                if not last_was_agent:
                    current_group = []
                key = ua_keys.setdefault(value.lower(), value)
                if key not in result['user_agents']:
                    result['user_agents'][key] = {'allow': [], 'disallow': [], 'crawl_delay': None}
                current_group.append(key)
                last_was_agent = True
                continue
            if directive in ('disallow', 'allow', 'crawl-delay'):
                last_was_agent = False
                for key in current_group:
                    rules = result['user_agents'][key]
                    if directive == 'crawl-delay':
                        rules['crawl_delay'] = value
                    else:
                        rules[directive].append(value)
            elif directive in ('sitemap', 'site-map'):
                if value and value not in result['sitemaps']:
                    result['sitemaps'].append(value)
            elif directive == 'host':
                result['host'] = value
        star = result['user_agents'].get(ua_keys.get('*', '*'))
        if star and '/' in star['disallow'] and not any(a for a in star['allow']):
            result['blocks_all'] = True
        return result

    def _analyze_sitemap(self, robots_sitemaps: list) -> dict:
        default_sitemap = f'{self.base_url}/sitemap.xml'
        # Ordered de-duplication (a set made the "primary" sitemap random).
        sitemap_urls = list(dict.fromkeys([default_sitemap] + list(robots_sitemaps)))
        all_sitemaps = []
        page_entries = {}
        child_entries = []
        visited = set()
        level = [(u, 0, None) for u in sitemap_urls]
        while level:
            batch = []
            for url, depth, parent in level:
                key = url.split('#', 1)[0]
                if key not in visited:
                    visited.add(key)
                    batch.append((url, depth, parent))
            results = _parallel_map(
                lambda entry: (entry, self._fetch_and_parse_sitemap(entry[0])),
                batch, self._max_workers,
                lambda entry, exc: (entry, self._sitemap_result(entry[0], False, None, 'error',
                                                                f'Failed to access sitemap: {exc}'))
            )
            order = {id(e): n for n, e in enumerate(batch)}
            results.sort(key=lambda r: order.get(id(r[0]), 0))
            next_level = []
            for (url, depth, parent), result in results:
                result['depth'] = depth
                result['parent'] = parent
                all_sitemaps.append(result)
                if not result['exists']:
                    continue
                for entry in result.get('urls', []):
                    if entry['type'] == 'sitemap':
                        if depth + 1 <= _SITEMAP_MAX_DEPTH:
                            next_level.append((entry['url'], depth + 1, url))
                        child_entries.append(entry)
                    else:
                        page_entries.setdefault(entry['url'], entry)
            level = next_level
        # Child sitemaps were already fetched: reuse that status instead of requesting again.
        fetched = {s['url']: s for s in all_sitemaps}
        for entry in child_entries:
            fetched_result = fetched.get(entry['url'])
            code = (fetched_result or {}).get('status_code') or 0
            entry['status_code'] = code
            entry['status_text'] = get_status_text(code) if code else ((fetched_result or {}).get('message') or 'Not fetched')
            entry['status_type'] = get_status_type(code) if code else 'error'
        all_page_urls = self._check_sitemap_url_statuses(list(page_entries.values())) if page_entries else []
        seen_children = set()
        unique_children = []
        for entry in child_entries:
            if entry['url'] not in seen_children:
                seen_children.add(entry['url'])
                unique_children.append(entry)
        all_urls = unique_children + all_page_urls
        all_urls.sort(key=lambda x: (x.get('status_code', 0) < 400, x.get('status_code', 0)))
        broken_urls = [u for u in all_urls if u.get('status_code', 0) >= 400 and u.get('status_code') != 429]
        redirect_urls = [u for u in all_urls if 300 <= u.get('status_code', 0) < 400]
        if not any(s['exists'] for s in all_sitemaps):
            status = 'error'
            message = 'sitemap.xml file not found'
        elif broken_urls or redirect_urls:
            status = 'warning'
            parts = []
            if broken_urls:
                parts.append(f'{len(broken_urls)} broken URLs detected')
            if redirect_urls:
                parts.append(f'{len(redirect_urls)} redirecting URLs (list final URLs instead)')
            message = ', '.join(parts)
        else:
            status = 'success'
            message = f'{len(all_urls)} URLs checked, all valid'
        primary_url = default_sitemap
        for s in all_sitemaps:
            if s['exists']:
                primary_url = s['url']
                break
        return {
            'url': primary_url,
            'sitemaps': all_sitemaps,
            'all_urls': all_urls,
            'total_urls': len(all_urls),
            'total_page_urls': len(all_page_urls),
            'total_child_sitemaps': len(unique_children),
            'broken_urls': len(broken_urls),
            'redirect_urls': len(redirect_urls),
            'status': status,
            'message': message
        }

    @staticmethod
    def _sitemap_result(url, exists, status_code, status, message, sitemap_type=None, urls=None):
        urls = urls or []
        return {
            'exists': exists,
            'url': url,
            'status_code': status_code,
            'type': sitemap_type,
            'urls': urls,
            'url_count': len(urls),
            'status': status,
            'message': message
        }

    def _fetch_and_parse_sitemap(self, sitemap_url: str) -> dict:
        missing_status = 'warning' if sitemap_url.endswith('/sitemap.xml') else 'info'
        try:
            with self.session.get(sitemap_url, timeout=REQUEST_TIMEOUT, stream=True) as response:
                status_code = response.status_code
                content_type = (response.headers.get('Content-Type') or '').lower()
                if not (200 <= status_code < 300):
                    return self._sitemap_result(sitemap_url, False, status_code, missing_status,
                                                f'Sitemap not found (HTTP {status_code})')
                data = _read_body(response, _SITEMAP_MAX_BYTES)
            if data[:2] == b'\x1f\x8b':  # .xml.gz served without Content-Encoding
                data = _gunzip(data, _SITEMAP_MAX_BYTES)
            sitemap_type, urls = self._parse_sitemap_content(data, sitemap_url, content_type)
            if sitemap_type is None:
                return self._sitemap_result(sitemap_url, False, status_code, missing_status,
                                            'Not a valid sitemap (no <urlset> or <sitemapindex> found)')
            return self._sitemap_result(sitemap_url, True, status_code, 'success',
                                        f'{len(urls)} URLs found', sitemap_type, urls)
        except _TooLarge:
            return self._sitemap_result(sitemap_url, False, None, 'error',
                                        f'Sitemap exceeds {_SITEMAP_MAX_BYTES // (1024 * 1024)} MB')
        except (zlib.error, EOFError):
            return self._sitemap_result(sitemap_url, False, None, 'error', 'Failed to decompress gzip sitemap')
        except Exception as e:
            return self._sitemap_result(sitemap_url, False, None, 'error', f'Failed to access sitemap: {str(e)}')

    def _parse_sitemap_content(self, data: bytes, sitemap_url: str, content_type: str = ''):
        """Return (type, urls); type is 'urlset', 'sitemap_index', 'text' or None (not a sitemap)."""
        stripped = data.lstrip(b'\xef\xbb\xbf \t\r\n')
        if not stripped.startswith(b'<'):
            # Plain-text sitemap: one absolute URL per line (allowed by the protocol).
            if 'html' in content_type:
                return None, []
            lines = decode_html(stripped, content_type).splitlines()
            urls = [{'url': l.strip(), 'type': 'page', 'source': sitemap_url}
                    for l in lines if l.strip().lower().startswith(('http://', 'https://'))]
            return ('text', urls) if urls else (None, [])
        # Sitemaps never need a DTD. Refuse to hand DOCTYPE/ENTITY declarations to the XML
        # parser at all (entity-expansion / XXE hardening independent of the expat version).
        if not _XML_DECL_RE.search(stripped):
            try:
                return self._parse_sitemap_xml(stripped, sitemap_url)
            except ET.ParseError:
                pass
        return self._parse_sitemap_regex(stripped, sitemap_url)

    def _parse_sitemap_xml(self, data: bytes, sitemap_url: str):
        urls = []
        root_name = None
        # iterparse + clear() keeps memory flat even for very large sitemaps.
        for event, elem in ET.iterparse(io.BytesIO(data), events=('start', 'end')):
            name = _strip_ns(elem.tag)
            if event == 'start':
                if root_name is None:
                    root_name = name
                    if root_name not in ('urlset', 'sitemapindex'):
                        return None, []
                continue
            if name in ('loc', 'lastmod', 'changefreq', 'priority'):
                continue  # read when their parent closes
            if (root_name == 'urlset' and name == 'url') or (root_name == 'sitemapindex' and name == 'sitemap'):
                fields = {}
                for child in elem:
                    child_name = _strip_ns(child.tag)
                    if child_name in ('loc', 'lastmod', 'changefreq', 'priority') and child.text and child.text.strip():
                        fields.setdefault(child_name, child.text.strip())
                if fields.get('loc'):
                    if root_name == 'sitemapindex':
                        entry = {'url': urljoin(sitemap_url, fields['loc']), 'type': 'sitemap', 'source': sitemap_url,
                                 'lastmod': fields.get('lastmod')}
                    else:
                        entry = {'url': urljoin(sitemap_url, fields['loc']), 'type': 'page', 'source': sitemap_url,
                                 'lastmod': fields.get('lastmod'), 'changefreq': fields.get('changefreq'),
                                 'priority': fields.get('priority')}
                    urls.append(entry)
                elem.clear()
        if root_name is None:
            return None, []
        return ('sitemap_index' if root_name == 'sitemapindex' else 'urlset'), urls

    def _parse_sitemap_regex(self, data: bytes, sitemap_url: str):
        """Fallback for malformed XML: pull <loc> values out without an XML parser."""
        head = data[:4096].lower()
        if b'<sitemapindex' in head:
            sitemap_type, entry_type = 'sitemap_index', 'sitemap'
        elif b'<urlset' in head or b':urlset' in head:
            sitemap_type, entry_type = 'urlset', 'page'
        else:
            sitemap_type, entry_type = None, 'page'
        urls = []
        for match in _LOC_RE.findall(data):
            value = _xml_unescape(match.decode('utf-8', errors='replace').strip(), {'&quot;': '"', '&apos;': "'"})
            if value:
                urls.append({'url': urljoin(sitemap_url, value), 'type': entry_type, 'source': sitemap_url})
        if sitemap_type is None and not urls:
            return None, []
        return (sitemap_type or 'urlset'), urls

    def _check_url_no_redirect(self, url: str) -> dict:
        """Like utils.check_url_status but without following redirects, so that 3xx entries
        (which should not be listed in a sitemap) are reported as such."""
        if urlparse(url).scheme.lower() not in ('http', 'https'):
            return {'status_code': 0, 'status_text': 'Invalid URL', 'status_type': 'error'}
        timeout = REQUEST_TIMEOUT // 2
        try:
            with self.session.head(url, timeout=timeout, allow_redirects=False) as response:
                status_code = response.status_code
                location = response.headers.get('Location')
            if status_code in HEAD_FALLBACK_CODES:
                with self.session.get(url, timeout=timeout, allow_redirects=False, stream=True) as response:
                    status_code = response.status_code
                    location = response.headers.get('Location')
            result = {
                'status_code': status_code,
                'status_text': get_status_text(status_code),
                'status_type': get_status_type(status_code)
            }
            if 300 <= status_code < 400 and location:
                result['redirect_to'] = urljoin(url, location)
            return result
        except requests.exceptions.Timeout:
            return {'status_code': 0, 'status_text': 'Timeout', 'status_type': 'error'}
        except BlockedAddressError:
            return {'status_code': 0, 'status_text': 'Blocked (internal address)', 'status_type': 'error'}
        except requests.exceptions.SSLError:
            return {'status_code': 0, 'status_text': 'SSL Error', 'status_type': 'error'}
        except requests.exceptions.ConnectionError:
            return {'status_code': 0, 'status_text': 'Connection Error', 'status_type': 'error'}
        except Exception as e:
            return {'status_code': 0, 'status_text': str(e)[:50], 'status_type': 'error'}

    def _check_sitemap_url_statuses(self, urls: list) -> list:
        def check_single_url(url_data):
            url_data.update(self._check_url_no_redirect(url_data['url']))
            return url_data

        def on_error(url_data, exc):
            url_data.update({'status_code': 0, 'status_text': str(exc)[:50] or 'Error', 'status_type': 'error'})
            return url_data

        return _parallel_map(check_single_url, urls, self._max_workers, on_error)

    def _generate_summary(self, robots: dict, sitemap: dict) -> dict:
        issues = []
        if not robots['exists']:
            issues.append('robots.txt not found')
        elif robots.get('blocks_all_crawlers'):
            issues.append('robots.txt blocks all crawlers (Disallow: /)')
        if sitemap['status'] == 'error':
            issues.append('sitemap.xml not found')
        else:
            if sitemap['broken_urls'] > 0:
                issues.append(f'{sitemap["broken_urls"]} broken URLs')
            if sitemap.get('redirect_urls', 0) > 0:
                issues.append(f'{sitemap["redirect_urls"]} redirecting URLs')
        return {
            'robots_exists': robots['exists'],
            'sitemap_exists': sitemap['status'] != 'error',
            'total_sitemap_urls': sitemap['total_urls'],
            'issues': issues,
            'status': 'error' if not robots['exists'] or sitemap['status'] == 'error' else
                     ('warning' if issues else 'success')
        }
