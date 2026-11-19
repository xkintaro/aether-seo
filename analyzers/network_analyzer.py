import time
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, urldefrag
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from config import (
    REQUEST_TIMEOUT,
    CSS_SIZE_WARNING_KB, JS_SIZE_WARNING_KB,
    MAX_CONCURRENT_REQUESTS,
    ECO_MODE, ECO_MAX_WORKERS,
)
from .utils import format_size, create_session, check_url_status
from .url_utils import is_internal_link as _is_internal_link

_HTTP_SCHEMES = ('http', 'https')
# Safety bound for the streamed size probe of a single CSS/JS file whose server sends no
# Content-Length (per-file, not a limit on how many assets are checked).
_ASSET_PROBE_MAX_BYTES = 50 * 1024 * 1024
# <link rel=...> values that make the browser actually load the resource (canonical,
# alternate, preconnect, dns-prefetch etc. are not loaded resources -> not mixed content).
_LOADING_LINK_RELS = frozenset({
    'stylesheet', 'icon', 'shortcut', 'apple-touch-icon', 'apple-touch-icon-precomposed',
    'mask-icon', 'preload', 'modulepreload', 'prefetch', 'manifest',
})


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


def _is_broken(code) -> bool:
    # 429 means "rate limited by the server", not a broken link.
    return (code or 0) >= 400 and code != 429


def _retry_after_seconds(headers, default: float) -> float:
    try:
        return max(0.0, float((headers or {}).get('Retry-After', default)))
    except (TypeError, ValueError):
        return default


def _rel_tokens(tag) -> set:
    rel = tag.get('rel') or []
    if isinstance(rel, str):
        rel = rel.split()
    return {r.lower() for r in rel}


class NetworkAnalyzer:
    def __init__(self, soup: BeautifulSoup, base_url: str, domain: str, session=None, cached_elements=None, page_url: str = None):
        self.soup = soup
        self.base_url = base_url
        self.domain = domain
        self.session = session or create_session()
        self._cached_elements = cached_elements
        self._max_workers = ECO_MAX_WORKERS if ECO_MODE else MAX_CONCURRENT_REQUESTS
        # Relative URLs resolve against <base href> (if any), else against the page URL.
        doc_url = page_url or base_url
        base_tag = soup.find('base', href=True) if soup is not None else None
        self.resolve_base = urljoin(doc_url, base_tag['href'].strip()) if base_tag else doc_url

    def _resolve(self, href: str) -> str:
        return urljoin(self.resolve_base, href)

    def analyze(self) -> dict:
        links = self._extract_and_check_links()
        assets = self._analyze_assets()
        mixed_content = self._check_mixed_content()
        return {
            'links': links,
            'assets': assets,
            'mixed_content': mixed_content,
            'summary': self._generate_summary(links, assets, mixed_content)
        }

    def _extract_and_check_links(self) -> dict:
        a_tags = self._cached_elements.links if self._cached_elements else self.soup.find_all('a', href=True)
        seen_urls = set()
        unique_links = []
        for tag in a_tags:
            href = (tag.get('href') or '').strip()
            if not href or href.startswith('#'):
                continue
            full_url = self._resolve(href)
            # Only http(s) targets can be checked (skips javascript:, mailto:, tel:, data:, ...).
            if urlparse(full_url).scheme.lower() not in _HTTP_SCHEMES:
                continue
            # /page and /page#section are the same document: list and request it once.
            full_url = urldefrag(full_url)[0]
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)
            rel = tag.get('rel') or []
            if isinstance(rel, str):
                rel = rel.split()
            unique_links.append({
                'href': href,
                'full_url': full_url,
                'text': tag.get_text(strip=True)[:100],
                'is_internal': self._is_internal(full_url),
                'type': 'absolute' if href.lower().startswith(('http://', 'https://')) else 'relative',
                'target': tag.get('target', ''),
                'rel': rel,
                'nofollow': 'nofollow' in {r.lower() for r in rel}
            })
        links = self._check_link_statuses(unique_links)
        internal_links = [l for l in links if l['is_internal']]
        external_links = [l for l in links if not l['is_internal']]
        broken_internal = [l for l in internal_links if _is_broken(l.get('status_code', 0))]
        broken_external = [l for l in external_links if _is_broken(l.get('status_code', 0))]
        sort_key = lambda x: (not _is_broken(x.get('status_code', 0)), x.get('status_code', 0))
        internal_links.sort(key=sort_key)
        external_links.sort(key=sort_key)
        return {
            'internal': {
                'total': len(internal_links),
                'broken': len(broken_internal),
                'data': internal_links
            },
            'external': {
                'total': len(external_links),
                'broken': len(broken_external),
                'data': external_links
            },
            'total': len(links),
            'total_broken': len(broken_internal) + len(broken_external),
            'unreachable': len([l for l in links if not l.get('status_code')]),
            'rate_limited': len([l for l in links if l.get('status_code') == 429]),
            'link_types': {
                'absolute': len([l for l in links if l['type'] == 'absolute']),
                'relative': len([l for l in links if l['type'] == 'relative'])
            },
            'status': 'error' if (broken_internal or broken_external) else 'success'
        }

    def _check_link_statuses(self, links: list) -> list:
        retry_after = {}

        def check_single_link(link):
            result = check_url_status(self.session, link['full_url'])
            link['status_code'] = result['status_code']
            link['status_text'] = result['status_text']
            link['status_type'] = result['status_type']
            if result['status_code'] == 429:
                retry_after[link['full_url']] = _retry_after_seconds(result.get('headers'), 1.0)
            return link

        def on_error(link, exc):
            link.update({'status_code': 0, 'status_text': str(exc)[:50] or 'Error', 'status_type': 'error'})
            return link

        results = _parallel_map(check_single_link, links, self._max_workers, on_error)
        # Servers throttle bursts of requests (e.g. Wikipedia answers 429): re-check those
        # links with low concurrency after a short pause instead of reporting them broken.
        for attempt in (1, 2):
            throttled = [l for l in results if l.get('status_code') == 429]
            if not throttled:
                break
            time.sleep(min(5.0, max([retry_after.get(l['full_url'], 1.0) for l in throttled] + [attempt])))
            retry_after.clear()
            _parallel_map(check_single_link, throttled, min(2, self._max_workers), on_error)
        return results

    def _check_mixed_content(self) -> dict:
        if urlparse(self.base_url).scheme.lower() != 'https':
            return {'has_mixed': False, 'items': [], 'observed_resources': [], 'status': 'success',
                    'message': 'Page is not HTTPS, mixed content check skipped.'}
        if self._cached_elements:
            ce = self._cached_elements
            candidates = (list(ce.images) + list(ce.iframes) + list(ce.embed_tags) + list(ce.object_tags)
                          + list(ce.scripts) + list(ce.link_tags) + list(ce.videos) + list(ce.audios)
                          + self.soup.find_all(['source', 'track', 'input']))
        else:
            candidates = self.soup.find_all(['img', 'iframe', 'embed', 'object', 'script', 'link',
                                             'video', 'audio', 'source', 'track', 'input'])
        mixed_items = []
        seen = set()

        def add(el, raw):
            raw = (raw or '').strip()
            if not raw:
                return
            # Resolve so that relative URLs under an http:// <base href> are caught as well.
            if not self._resolve(raw).lower().startswith('http://'):
                return
            key = (el.name, raw)
            if key in seen:
                return
            seen.add(key)
            mixed_items.append({
                'tag': el.name,
                'url': raw,
                'line': getattr(el, 'sourceline', None) or 'Unknown'
            })

        for el in candidates:
            name = el.name
            if name == 'link':
                if _rel_tokens(el) & _LOADING_LINK_RELS:
                    add(el, el.get('href'))
                continue
            if name == 'object':
                add(el, el.get('data'))
                continue
            if name == 'input':
                if (el.get('type') or '').lower() == 'image':
                    add(el, el.get('src'))
                continue
            add(el, el.get('src'))
            if name in ('img', 'source'):
                for part in (el.get('srcset') or '').split(','):
                    add(el, part.strip().split(' ')[0])
            if name == 'video':
                add(el, el.get('poster'))
        if mixed_items:
            return {
                'has_mixed': True,
                'observed_resources': mixed_items,
                'status': 'error',
                'message': f'{len(mixed_items)} insecure (HTTP) resources detected!'
            }
        return {
            'has_mixed': False,
            'observed_resources': [],
            'status': 'success',
            'message': 'All resources are secure (HTTPS)'
        }

    def _analyze_assets(self) -> dict:
        css_assets = self._check_asset_sizes(self._get_css_assets())
        js_assets = self._check_asset_sizes(self._get_js_assets())
        oversized_css = [a for a in css_assets if a.get('is_oversized', False)]
        oversized_js = [a for a in js_assets if a.get('is_oversized', False)]
        css_total_bytes = sum(a.get('size_bytes', 0) or 0 for a in css_assets)
        js_total_bytes = sum(a.get('size_bytes', 0) or 0 for a in js_assets)
        return {
            'css': {
                'total': len(css_assets),
                'oversized': len(oversized_css),
                'broken': len([a for a in css_assets if _is_broken(a.get('status_code', 0))]),
                'data': css_assets,
                'size_limit_kb': CSS_SIZE_WARNING_KB,
                'total_size_bytes': css_total_bytes
            },
            'js': {
                'total': len(js_assets),
                'oversized': len(oversized_js),
                'broken': len([a for a in js_assets if _is_broken(a.get('status_code', 0))]),
                'data': js_assets,
                'size_limit_kb': JS_SIZE_WARNING_KB,
                'total_size_bytes': js_total_bytes
            },
            'status': 'warning' if (oversized_css or oversized_js) else 'success'
        }

    def _collect_assets(self, tags, attr: str, asset_type: str, extra=None) -> list:
        assets = []
        seen = set()
        for tag in tags:
            href = (tag.get(attr) or '').strip()
            if not href:
                continue
            full_url = urldefrag(self._resolve(href))[0]
            if urlparse(full_url).scheme.lower() not in _HTTP_SCHEMES or full_url in seen:
                continue  # inline data: assets / duplicates are not separate downloads
            seen.add(full_url)
            asset = {
                'type': asset_type,
                'href': href,
                'full_url': full_url,
                'is_external': not self._is_internal(full_url)
            }
            if extra:
                asset.update(extra(tag))
            assets.append(asset)
        return assets

    def _get_css_assets(self) -> list:
        if self._cached_elements:
            link_tags = self._cached_elements.link_tags
        else:
            link_tags = self.soup.find_all('link', href=True)
        link_tags = [t for t in link_tags if 'stylesheet' in _rel_tokens(t)]
        return self._collect_assets(link_tags, 'href', 'css')

    def _get_js_assets(self) -> list:
        if self._cached_elements:
            script_tags = [t for t in self._cached_elements.scripts if t.get('src')]
        else:
            script_tags = self.soup.find_all('script', src=True)
        return self._collect_assets(script_tags, 'src', 'js', extra=lambda tag: {
            'async': tag.has_attr('async'),
            'defer': tag.has_attr('defer')
        })

    def _probe_size_by_download(self, url: str):
        """Stream the body and count transferred bytes (used only when no Content-Length)."""
        try:
            with self.session.get(url, timeout=REQUEST_TIMEOUT, stream=True, allow_redirects=True) as response:
                if not (200 <= response.status_code < 300):
                    return None
                total = 0
                for chunk in response.raw.stream(64 * 1024, decode_content=False):
                    total += len(chunk)
                    if total >= _ASSET_PROBE_MAX_BYTES:
                        break
                return total
        except (requests.exceptions.RequestException, OSError, ValueError):
            return None

    def _check_asset_sizes(self, assets: list) -> list:
        def set_unknown(asset, label):
            asset['size_bytes'] = None
            asset['size_kb'] = None
            asset['size_formatted'] = label
            asset['is_oversized'] = False
            asset['recommendation'] = None

        def check_single_asset(asset):
            result = check_url_status(self.session, asset['full_url'])
            status_code = result['status_code']
            asset['status_code'] = status_code
            asset['status_text'] = result['status_text']
            if status_code <= 0 or status_code >= 400:
                # Unreachable, or an error page whose size must not be reported as the asset size.
                set_unknown(asset, 'Inaccessible')
                asset['error'] = result['status_text']
                return asset
            size_bytes = None
            try:
                content_length = (result.get('headers') or {}).get('Content-Length')
                if content_length is not None:
                    size_bytes = int(str(content_length).split(',')[0].strip())
                    if size_bytes < 0:
                        size_bytes = None
            except (ValueError, TypeError):
                size_bytes = None
            if size_bytes is None:
                size_bytes = self._probe_size_by_download(asset['full_url'])
            if size_bytes is None:
                set_unknown(asset, 'Unknown')
                return asset
            size_kb = round(size_bytes / 1024, 2)
            limit = CSS_SIZE_WARNING_KB if asset['type'] == 'css' else JS_SIZE_WARNING_KB
            asset['size_bytes'] = size_bytes
            asset['size_kb'] = size_kb
            asset['size_formatted'] = format_size(size_bytes)
            asset['is_oversized'] = size_kb > limit
            asset['recommendation'] = f'File size exceeds {limit}KB limit. Compression/minify recommended.' if asset['is_oversized'] else None
            return asset

        def on_error(asset, exc):
            set_unknown(asset, 'Inaccessible')
            asset['status_code'] = 0
            asset['error'] = str(exc)[:50] or 'Error'
            return asset

        return _parallel_map(check_single_asset, assets, self._max_workers, on_error)

    def _is_internal(self, url: str) -> bool:
        return _is_internal_link(url, self.domain)

    def _generate_summary(self, links: dict, assets: dict, mixed_content: dict) -> dict:
        total_issues = links['total_broken'] + assets['css']['oversized'] + assets['js']['oversized']
        if mixed_content['has_mixed']:
            total_issues += 1
        return {
            'total_links': links['total'],
            'broken_links': links['total_broken'],
            'total_assets': assets['css']['total'] + assets['js']['total'],
            'oversized_assets': assets['css']['oversized'] + assets['js']['oversized'],
            'mixed_content_issues': len(mixed_content.get('observed_resources', [])),
            'total_issues': total_issues,
            'status': 'error' if (links['total_broken'] > 0 or mixed_content['has_mixed']) else ('warning' if total_issues > 0 else 'success')
        }
