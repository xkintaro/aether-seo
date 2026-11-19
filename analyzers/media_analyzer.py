from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse, urldefrag
import struct
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from config import (
    RECOMMENDED_IMAGE_FORMATS, LEGACY_IMAGE_FORMATS,
    RECOMMENDED_VIDEO_FORMATS, LEGACY_VIDEO_FORMATS,
    ECO_MODE, ECO_MAX_WORKERS, MAX_CONCURRENT_REQUESTS,
    MAX_MEDIA_WORKERS, FAVICON_TIMEOUT,
    MEDIA_HEAD_TIMEOUT, HEAD_FALLBACK_CODES
)
from .utils import create_session

_HTTP_SCHEMES = ('http', 'https')
_VIDEO_PROVIDERS = ('youtube.com', 'youtube-nocookie.com', 'youtu.be', 'vimeo.com', 'dailymotion.com', 'twitch.tv')
_FAVICON_RELS = ('icon', 'apple-touch-icon', 'apple-touch-icon-precomposed')
# Per-image read bounds for dimension sniffing: PNG/GIF/ICO/BMP/WebP headers live in the
# first few KB; JPEG SOF markers can sit after EXIF data, so allow reading a bit further.
_DIM_FIRST_READ = 4096
_DIM_MAX_READ = 256 * 1024
_MIME_FORMATS = {
    'jpeg': 'jpg', 'pjpeg': 'jpg', 'svg+xml': 'svg', 'x-icon': 'ico',
    'vnd.microsoft.icon': 'ico', 'x-ms-bmp': 'bmp', 'quicktime': 'mov',
    'x-msvideo': 'avi', 'x-ms-wmv': 'wmv', 'x-flv': 'flv',
}
_JPEG_SOF_MARKERS = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})


def _format_from_mime(mime: str):
    mime = (mime or '').split(';')[0].strip().lower()
    if '/' not in mime:
        return None
    sub = mime.split('/', 1)[1]
    return _MIME_FORMATS.get(sub, sub) or None


def _parse_content_range_total(value):
    # "bytes 0-0/12345" -> 12345 ("*" means unknown)
    total = (value or '').rsplit('/', 1)[-1].strip()
    return int(total) if total.isdigit() else None


def _parse_int_header(value):
    try:
        number = int(str(value).split(',')[0].strip())
        return number if number >= 0 else None
    except (TypeError, ValueError):
        return None


def _image_dimensions(data: bytes):
    """Return (width, height) from the leading bytes of an image, or None if unknown/incomplete."""
    try:
        if data.startswith(b'\x89PNG\r\n\x1a\n') and len(data) >= 24:
            w, h = struct.unpack('>LL', data[16:24])
            return int(w), int(h)
        if data[:6] in (b'GIF87a', b'GIF89a') and len(data) >= 10:
            w, h = struct.unpack('<HH', data[6:10])
            return int(w), int(h)
        if data.startswith(b'\x00\x00\x01\x00') and len(data) >= 6:
            count = struct.unpack('<H', data[4:6])[0]
            max_w = max_h = 0
            offset = 6
            for _ in range(count):
                if offset + 2 > len(data):
                    break
                w = data[offset] or 256
                h = data[offset + 1] or 256
                if w > max_w:
                    max_w, max_h = w, h
                offset += 16
            return (max_w, max_h) if max_w else None
        if data.startswith(b'BM') and len(data) >= 26:
            w, h = struct.unpack('<ii', data[18:26])
            return abs(w), abs(h)
        if data.startswith(b'RIFF') and data[8:12] == b'WEBP' and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b'VP8 ':
                w, h = struct.unpack('<HH', data[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b'VP8L':
                b = data[21:25]
                w = 1 + (((b[1] & 0x3F) << 8) | b[0])
                h = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
                return w, h
            if chunk == b'VP8X':
                return 1 + int.from_bytes(data[24:27], 'little'), 1 + int.from_bytes(data[27:30], 'little')
            return None
        if data.startswith(b'\xff\xd8'):
            i = 2
            while i + 9 <= len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker == 0xFF:
                    i += 1
                    continue
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                if marker in _JPEG_SOF_MARKERS:
                    h, w = struct.unpack('>HH', data[i + 5:i + 9])
                    return int(w), int(h)
                i += 2 + struct.unpack('>H', data[i + 2:i + 4])[0]
            return None
    except (struct.error, IndexError, ValueError):
        return None
    return None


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


class MediaAnalyzer:
    def __init__(self, soup: BeautifulSoup, base_url: str, session=None, cached_elements=None, page_url: str = None):
        self.soup = soup
        self.base_url = base_url
        self.session = session or create_session()
        self._cached_elements = cached_elements
        self._max_workers = ECO_MAX_WORKERS if ECO_MODE else min(MAX_CONCURRENT_REQUESTS, MAX_MEDIA_WORKERS)
        # Relative URLs resolve against <base href> (if any), else against the page URL.
        doc_url = page_url or base_url
        base_tag = soup.find('base', href=True) if soup is not None else None
        self.resolve_base = urljoin(doc_url, base_tag['href'].strip()) if base_tag else doc_url

    def _resolve(self, src: str):
        return urljoin(self.resolve_base, src) if src else None

    def analyze(self) -> dict:
        images = self._analyze_images()
        videos = self._analyze_videos()
        favicon = self._analyze_favicon()
        return {
            'images': images,
            'videos': videos,
            'favicon': favicon,
            'summary': self._generate_summary(images, videos, favicon)
        }

    def _analyze_images(self) -> dict:
        images = []
        img_tags = self._cached_elements.images if self._cached_elements else self.soup.find_all('img')
        issues = {
            'missing_alt': 0,
            'empty_alt': 0,
            'legacy_format': 0,
            'needs_lazy_load': 0,
            'has_lazy_load': 0
        }
        effective_index = 0
        for idx, img in enumerate(img_tags):
            src = (img.get('src') or '').strip()
            lazy_src = (img.get('data-src') or img.get('data-lazy-src') or img.get('data-original') or '').strip()
            # Lazy loaders usually put a tiny data: placeholder in src and the real image in data-src.
            if lazy_src and (not src or src.lower().startswith('data:')):
                src = lazy_src
            src_full = self._resolve(src)
            alt = img.get('alt')
            alt_status = self._get_alt_status(alt)
            if alt_status == 'missing':
                issues['missing_alt'] += 1
            elif alt_status == 'empty':
                issues['empty_alt'] += 1
            format_info = self._get_format_info(src, 'image')
            classes = img.get('class', [])
            if isinstance(classes, str):
                classes = classes.split()
            classes_str = ' '.join(classes).lower()
            is_icon = self._is_small_icon(img, classes_str)
            is_header = self._is_in_header_or_nav(img)
            is_logo = self._is_likely_logo(img, classes_str)
            lazy_load_info = self._analyze_lazy_load(img, effective_index, is_icon, is_header, is_logo, classes_str)
            if lazy_load_info['needs_lazy']:
                issues['needs_lazy_load'] += 1
            if lazy_load_info['has_lazy']:
                issues['has_lazy_load'] += 1
            if not is_icon and not is_header and not is_logo:
                effective_index += 1
            images.append({
                'index': idx,
                'src': src,
                'src_full': src_full,
                'alt': alt,
                'alt_status': alt_status,
                'alt_text': alt if alt else '',
                'format': format_info['format'],
                'is_legacy_format': format_info['is_legacy'],
                'format_recommendation': format_info['recommendation'],
                'lazy_load': lazy_load_info,
                'width': img.get('width'),
                'height': img.get('height'),
                'has_dimensions': bool(img.get('width') and img.get('height')),
                'classes': img.get('class', []),
                'status_code': None,
                'size_bytes': None,
                'size_kb': None,
                'size_formatted': None
            })
        self._batch_fetch_media_info(images)
        for image in images:
            # No usable extension in the URL (e.g. /image.php?id=1): use the served Content-Type.
            if image['format'] in (None, 'unknown') and image.get('content_type'):
                fmt = _format_from_mime(image['content_type'])
                if fmt:
                    info = self._get_format_info('x.' + fmt, 'image')
                    image['format'] = info['format']
                    image['is_legacy_format'] = info['is_legacy']
                    image['format_recommendation'] = info['recommendation']
            if image['is_legacy_format']:
                issues['legacy_format'] += 1
        issues['broken'] = len([i for i in images if (i.get('status_code') or 0) >= 400])
        images.sort(key=lambda x: (
            x['alt_status'] != 'missing',
            x['alt_status'] != 'empty',
            not x['is_legacy_format'],
            not (x['lazy_load']['needs_lazy'] and not x['lazy_load']['has_lazy'])
        ))
        return {
            'total': len(images),
            'data': images,
            'issues': issues,
            'status': 'error' if issues['missing_alt'] > 0 else
                     ('warning' if issues['empty_alt'] > 0 or issues['legacy_format'] > 0 else 'success')
        }

    def _analyze_videos(self) -> dict:
        videos = []
        video_tags = self._cached_elements.videos if self._cached_elements else self.soup.find_all('video')
        iframe_tags = self._cached_elements.iframes if self._cached_elements else self.soup.find_all('iframe')
        embed_tags = self._cached_elements.embed_tags if self._cached_elements else self.soup.find_all('embed')
        object_tags = self._cached_elements.object_tags if self._cached_elements else self.soup.find_all('object')
        issues = {
            'legacy_format': 0,
            'needs_lazy_load': 0,
            'has_lazy_load': 0,
            'missing_poster': 0
        }
        effective_index = 0
        for idx, video in enumerate(video_tags):
            src = (video.get('src') or video.get('data-src') or '').strip()
            poster = (video.get('poster') or '').strip()
            sources = []
            for source in video.find_all('source'):
                source_src = (source.get('src') or source.get('data-src') or '').strip()
                format_info = self._get_format_info(source_src, 'video')
                if format_info['format'] in (None, 'unknown') and source.get('type'):
                    mime_fmt = _format_from_mime(source.get('type'))
                    if mime_fmt:
                        format_info = self._get_format_info('x.' + mime_fmt, 'video')
                sources.append({
                    'src': source_src,
                    'type': source.get('type', ''),
                    'format': format_info['format'],
                    'is_legacy': format_info['is_legacy']
                })
            if not src and sources:
                src = sources[0]['src']
                format_info = {'format': sources[0]['format'], 'is_legacy': sources[0]['is_legacy'], 'recommendation': None}
            else:
                format_info = self._get_format_info(src, 'video') if src else {'format': None, 'is_legacy': False, 'recommendation': None}
            src_full = self._resolve(src)
            has_legacy = format_info.get('is_legacy', False) or any(s.get('is_legacy', False) for s in sources)
            if has_legacy:
                issues['legacy_format'] += 1
            if not poster:
                issues['missing_poster'] += 1
            classes = video.get('class', [])
            if isinstance(classes, str):
                classes = classes.split()
            classes_str = ' '.join(classes).lower()
            is_header = self._is_in_header_or_nav(video)
            lazy_load_info = self._analyze_lazy_load(video, effective_index, is_icon=False, is_header=is_header, is_logo=False, classes_str=classes_str)
            if lazy_load_info['needs_lazy']:
                issues['needs_lazy_load'] += 1
            if lazy_load_info['has_lazy']:
                issues['has_lazy_load'] += 1
            if not is_header:
                effective_index += 1
            videos.append({
                'index': idx,
                'type': 'html5',
                'src': src_full if src else 'Video source not found',
                'src_full': src_full if src else None,
                'sources': sources,
                'poster': poster,
                'has_poster': bool(poster),
                'format': (format_info.get('format') or 'unknown') if src else 'unknown',
                'is_legacy_format': has_legacy,
                'lazy_load': lazy_load_info,
                'autoplay': video.has_attr('autoplay'),
                'muted': video.has_attr('muted'),
                'loop': video.has_attr('loop'),
                'controls': video.has_attr('controls'),
                'status_code': None,
                'size_bytes': None,
                'size_kb': None,
                'size_formatted': None
            })
        start_idx = len(video_tags)
        embedded_tags = list(iframe_tags) + list(embed_tags) + list(object_tags)
        for i, tag in enumerate(embedded_tags):
            src = (tag.get('src') or tag.get('data-src') or tag.get('data') or '').strip()
            if not src:
                continue
            embed_full = self._resolve(src)
            if not self._is_video_provider(embed_full):
                continue
            classes = tag.get('class', [])
            if isinstance(classes, str):
                classes = classes.split()
            classes_str = ' '.join(classes).lower()
            is_header = self._is_in_header_or_nav(tag)
            lazy_load_info = self._analyze_lazy_load(tag, effective_index, is_icon=False, is_header=is_header, is_logo=False, classes_str=classes_str)
            if lazy_load_info['needs_lazy']:
                issues['needs_lazy_load'] += 1
            if lazy_load_info['has_lazy']:
                issues['has_lazy_load'] += 1
            if not is_header:
                effective_index += 1
            videos.append({
                'index': start_idx + i,
                'type': 'embed',
                'src': src,
                'src_full': embed_full,
                'format': 'embed',
                'is_legacy_format': False,
                'lazy_load': lazy_load_info,
                'width': tag.get('width'),
                'height': tag.get('height'),
                'title': tag.get('title'),
                'autoplay': False,
                'muted': False,
                'loop': False,
                'controls': False,
                # Third-party player: not requested, so no (fabricated) status code.
                'status_code': None,
                'size_bytes': 0,
                'size_kb': 0,
                'size_formatted': 'External'
            })
        html5_videos = [v for v in videos if v['type'] == 'html5' and v.get('src_full')]
        if html5_videos:
            self._batch_fetch_media_info(html5_videos)
        videos.sort(key=lambda x: (
            x.get('has_poster', True),
            not x.get('is_legacy_format', False)
        ))
        return {
            'total': len(videos),
            'data': videos,
            'issues': issues,
            'status': 'error' if issues['missing_poster'] > 0 else
                     ('warning' if issues['legacy_format'] > 0 else 'success')
        }

    @staticmethod
    def _is_video_provider(url: str) -> bool:
        host = (urlparse(url or '').hostname or '').lower()
        return any(host == p or host.endswith('.' + p) for p in _VIDEO_PROVIDERS)

    def _collect_favicons(self) -> list:
        link_tags = self._cached_elements.link_tags if self._cached_elements else self.soup.find_all('link')
        favicons = []
        seen = set()
        for link in link_tags:
            rel = link.get('rel') or []
            if isinstance(rel, str):
                rel = rel.split()
            rel_tokens = {r.lower() for r in rel}
            if not any(r in rel_tokens for r in _FAVICON_RELS):
                continue
            href = (link.get('href') or '').strip()
            if not href:
                continue
            href_full = self._resolve(href)
            if href_full in seen:
                continue
            seen.add(href_full)
            favicons.append({
                'href': href,
                'href_full': href_full,
                'rel': rel,
                'type': link.get('type', ''),
                'sizes': link.get('sizes', '')
            })
        return favicons

    def _analyze_favicon(self) -> dict:
        favicons = self._collect_favicons()
        declared = bool(favicons)
        if not favicons:
            # Browsers fall back to /favicon.ico when no icon is declared.
            fallback = urljoin(self.base_url, '/favicon.ico')
            dims = self._fetch_image_dimensions(fallback, require_image=True)
            if dims is not None:
                favicons.append({
                    'href': '/favicon.ico',
                    'href_full': fallback,
                    'rel': ['icon'],
                    'type': '',
                    'sizes': '',
                    '_dims': dims
                })
        if favicons:
            def measure(fav):
                if '_dims' in fav:
                    width, height = fav.pop('_dims') or (0, 0)
                else:
                    width, height = self._get_favicon_size(fav)
                fav['width'] = width
                fav['height'] = height
                fav['is_scalable'] = self._is_svg_favicon(fav)
                fav['is_sufficient'] = bool(fav['is_scalable'] or
                                            (width and height and (width % 48 == 0) and (width == height)))
                return fav

            def on_error(fav, exc):
                fav.pop('_dims', None)
                fav.update({'width': 0, 'height': 0, 'is_scalable': self._is_svg_favicon(fav), 'is_sufficient': False})
                return fav

            measured = _parallel_map(measure, favicons, self._max_workers, on_error)
            order = {id(f): n for n, f in enumerate(favicons)}
            processed_favicons = sorted(measured, key=lambda f: order.get(id(f), 0))
            best_favicon = max(processed_favicons, key=lambda x: (x.get('width') or 0, x.get('is_scalable', False)))
            warnings = []
            if not declared:
                warnings.append('No <link rel="icon"> declared; only the /favicon.ico fallback was found.')
            is_absolute = best_favicon.get('href', '').lower().startswith(('http://', 'https://'))
            if not is_absolute:
                warnings.append('Absolute URL is not used (e.g. https://...).')
            width = best_favicon.get('width')
            height = best_favicon.get('height')
            if width:
                if width != height:
                    warnings.append(f'Not square ({width}x{height}), should be 1:1.')
                if width < 48 or width % 48 != 0:
                    warnings.append(f'Dimensions ({width}x{height}) are not multiples of 48px.')
            elif not best_favicon.get('is_scalable'):
                warnings.append('Dimensions could not be determined.')
            if warnings:
                return {
                    'exists': True,
                    'data': processed_favicons,
                    'primary': best_favicon,
                    'status': 'warning',
                    'message': ' | '.join(warnings)
                }
            message = (f'Favicon dimensions ({width}x{height}px) and structure are excellent.' if width
                       else 'Scalable (SVG) favicon and structure are excellent.')
            return {
                'exists': True,
                'data': processed_favicons,
                'primary': best_favicon,
                'status': 'success',
                'message': message
            }
        return {
            'exists': False,
            'data': [],
            'primary': None,
            'status': 'error',
            'message': 'Favicon definition not found'
        }

    @staticmethod
    def _is_svg_favicon(fav: dict) -> bool:
        path = urlparse(fav.get('href_full') or '').path.lower()
        return 'svg' in (fav.get('type') or '').lower() or path.endswith('.svg')

    def _get_alt_status(self, alt) -> str:
        if alt is None:
            return 'missing'
        elif alt.strip() == '':
            return 'empty'
        return 'valid'

    def _get_format_info(self, src: str, media_type: str) -> dict:
        if not src:
            return {
                'format': None,
                'is_legacy': False,
                'recommendation': None
            }
        if src.lower().startswith('data:'):
            # data:image/png;base64,... -> png
            ext = _format_from_mime(src[5:].split(',', 1)[0].split(';', 1)[0]) or 'unknown'
        else:
            last_segment = urlparse(src).path.rsplit('/', 1)[-1].lower()
            if '.' not in last_segment:
                return {
                    'format': 'unknown',
                    'is_legacy': False,
                    'recommendation': None
                }
            ext = last_segment.rsplit('.', 1)[-1]
        if media_type == 'image':
            if ext in RECOMMENDED_IMAGE_FORMATS:
                return {
                    'format': ext,
                    'is_legacy': False,
                    'recommendation': None
                }
            elif ext in LEGACY_IMAGE_FORMATS:
                return {
                    'format': ext,
                    'is_legacy': True,
                    'recommendation': 'Convert to WebP or AVIF format'
                }
        elif media_type == 'video':
            if ext in RECOMMENDED_VIDEO_FORMATS:
                return {
                    'format': ext,
                    'is_legacy': False,
                    'recommendation': None
                }
            elif ext in LEGACY_VIDEO_FORMATS:
                return {
                    'format': ext,
                    'is_legacy': True,
                    'recommendation': 'Convert to WebM format'
                }
        return {
            'format': ext,
            'is_legacy': False,
            'recommendation': None
        }

    def _analyze_lazy_load(self, element, index: int, is_icon: bool, is_header: bool, is_logo: bool, classes_str: str) -> dict:
        loading_attr = (element.get('loading') or '').strip().lower()
        has_lazy_attr = loading_attr == 'lazy'
        has_data_src = bool(element.get('data-src'))
        lazy_classes = ['lazy', 'lazyload', 'lazy-load', 'lozad', 'b-lazy']
        has_lazy_class = any(lc in classes_str for lc in lazy_classes)
        is_lazy_implemented = has_lazy_attr or has_data_src or has_lazy_class
        is_hero_structure = self._is_hero_element(element, classes_str)
        is_hero = is_hero_structure and index < 3
        is_lcp_candidate = (index < 2)
        is_likely_above_fold = (
            is_lcp_candidate or
            is_hero or
            is_header or
            is_logo
        )
        if is_likely_above_fold:
            needs_lazy = False
            if has_lazy_attr:
                recommendation = "Found above-the-fold. 'loading=lazy' usage may increase LCP time, it is recommended to remove it or use 'eager'."
                status = "warning"
            else:
                recommendation = "At the top of the screen (LCP candidate, Logo, or Hero). Lazy load not required."
                status = "success"
        elif is_icon:
            needs_lazy = False
            recommendation = "Detected as a small icon/decorative image. Lazy load is not mandatory."
            status = "success"
        else:
            needs_lazy = True
            if is_lazy_implemented:
                recommendation = "Lazy load successfully implemented."
                status = "success"
            else:
                recommendation = "You should use lazy-load (loading='lazy') for this image below the fold for performance improvement."
                status = "warning"
        return {
            'has_lazy': is_lazy_implemented,
            'needs_lazy': needs_lazy,
            'loading_attr': loading_attr,
            'is_above_fold': is_likely_above_fold,
            'is_logo': is_logo,
            'is_icon': is_icon,
            'is_hero': is_hero,
            'recommendation': recommendation,
            'status': status
        }

    def _is_likely_logo(self, element, classes_str: str) -> bool:
        alt = (element.get('alt') or '').lower()
        if 'logo' in alt or 'brand' in alt:
            return True
        img_id = (element.get('id') or '').lower()
        if 'logo' in classes_str or 'brand' in classes_str:
            return True
        if 'logo' in img_id or 'brand' in img_id:
            return True
        src = (element.get('src') or element.get('data-src') or '').lower()
        if 'logo' in src:
            return True
        parent = element.parent
        if parent and parent.name == 'a':
            href = parent.get('href', '')
            if href in ['/', 'index.html', '#', 'index.php']:
                return True
        return False

    def _fetch_media_info(self, url: str) -> dict:
        """Status, size and Content-Type of a media file without downloading its body.

        HEAD first; if HEAD is refused or carries no Content-Length, a GET for a single byte
        (Range: bytes=0-0) yields the total size from Content-Range. Responses are always closed.
        """
        info = {'status_code': None, 'size_bytes': None, 'size_kb': None, 'size_formatted': None}
        if urlparse(url).scheme.lower() not in _HTTP_SCHEMES:
            return info  # data: URIs etc. are inline, nothing to request
        try:
            size_bytes = None
            with self.session.head(url, timeout=MEDIA_HEAD_TIMEOUT, allow_redirects=True) as response:
                status_code = response.status_code
                headers = response.headers
                if 200 <= status_code < 300:
                    size_bytes = _parse_int_header(headers.get('Content-Length'))
            if status_code in HEAD_FALLBACK_CODES or (200 <= status_code < 300 and not size_bytes):
                with self.session.get(url, timeout=MEDIA_HEAD_TIMEOUT, allow_redirects=True, stream=True,
                                      headers={'Range': 'bytes=0-0'}) as response:
                    status_code = response.status_code
                    headers = response.headers
                    if status_code == 206:
                        status_code = 200  # partial content of an existing file
                        size_bytes = _parse_content_range_total(headers.get('Content-Range'))
                    elif 200 <= status_code < 300:
                        size_bytes = _parse_int_header(headers.get('Content-Length'))
            info['status_code'] = status_code
            info['content_type'] = headers.get('Content-Type', '')
            if size_bytes and 200 <= status_code < 300:
                info['size_bytes'] = size_bytes
                info['size_kb'] = round(size_bytes / 1024, 2)
                info['size_formatted'] = f"{info['size_kb']} KB"
        except requests.exceptions.RequestException as e:
            info['error'] = str(e)[:100]
        return info

    def _is_small_icon(self, element, classes_str: str = '') -> bool:
        large_indicators = ['w-100', 'w-75', 'w-50', 'w-auto', 'img-fluid', 'cover', 'hero', 'banner']
        if any(ind in classes_str for ind in large_indicators):
            return False
        try:
            width = element.get('width')
            height = element.get('height')
            if width: width = int(''.join(filter(str.isdigit, str(width))) or 0)
            if height: height = int(''.join(filter(str.isdigit, str(height))) or 0)
            if width and height:
                if width > 50 or height > 50:
                    return False
                return True
        except Exception:
            pass
        src = (element.get('src') or '').lower()
        if 'icon' in src or 'logo' in src:
            return True
        if src.endswith('.svg'):
            if 'icon' in classes_str:
                return True
            return False
        return False

    def _is_hero_element(self, element, classes_str: str) -> bool:
        hero_keywords = ['hero', 'banner', 'slider', 'carousel', 'jumbotron', 'masthead', 'intro', 'featured']
        if any(k in classes_str for k in hero_keywords):
            return True
        current = element.parent
        for _ in range(4):
            if not current or not hasattr(current, 'get'):
                break
            p_classes = current.get('class', [])
            if isinstance(p_classes, list):
                p_classes = ' '.join(p_classes).lower()
            elif isinstance(p_classes, str):
                p_classes = p_classes.lower()
            else:
                p_classes = ""
            p_id = (current.get('id') or '').lower()
            if any(k in p_classes for k in hero_keywords) or any(k in p_id for k in hero_keywords):
                return True
            current = current.parent
        return False

    def _is_in_header_or_nav(self, element) -> bool:
        return element.find_parent(['header', 'nav']) is not None

    def _generate_summary(self, images: dict, videos: dict, favicon: dict) -> dict:
        total_issues = (
            images['issues']['missing_alt'] +
            images['issues']['empty_alt'] +
            images['issues']['legacy_format'] +
            videos['issues']['legacy_format'] +
            videos['issues']['missing_poster']
        )
        # A file used several times on the page is downloaded once: count each URL once.
        sizes = {}
        for item in images['data'] + videos['data']:
            if item.get('src_full') and item.get('size_bytes'):
                sizes[urldefrag(item['src_full'])[0]] = item['size_bytes']
        if images['issues']['missing_alt'] > 0:
            status = 'error'
        elif total_issues > 0:
            status = 'warning'
        else:
            status = 'success'
        return {
            'total_images': images['total'],
            'total_videos': videos['total'],
            'has_favicon': favicon['exists'],
            'total_issues': total_issues,
            'total_size_bytes': sum(sizes.values()),
            'status': status
        }

    def _batch_fetch_media_info(self, items: list) -> None:
        # The same file referenced many times is requested once and the result reused.
        by_url = {}
        for item in items:
            if item.get('src_full'):
                by_url.setdefault(urldefrag(item['src_full'])[0], []).append(item)
        if not by_url:
            return

        def fetch_single(url):
            return url, self._fetch_media_info(url)

        def on_error(url, exc):
            return url, {'status_code': None, 'size_bytes': None, 'size_kb': None,
                         'size_formatted': None, 'error': str(exc)[:100]}

        for url, info in _parallel_map(fetch_single, list(by_url), self._max_workers, on_error):
            for item in by_url[url]:
                item.update(info)

    def _fetch_image_dimensions(self, url: str, require_image: bool = False):
        """Read only as many leading bytes as needed to get the image dimensions.

        Returns (width, height), (0, 0) if the file exists but its size can't be parsed,
        or None if the file could not be fetched (or isn't an image when require_image).
        """
        if urlparse(url or '').scheme.lower() not in _HTTP_SCHEMES:
            return None
        timeout = max(FAVICON_TIMEOUT, MEDIA_HEAD_TIMEOUT)
        try:
            with self.session.get(url, stream=True, timeout=timeout, allow_redirects=True) as response:
                if not (200 <= response.status_code < 300):
                    return None
                content_type = (response.headers.get('Content-Type') or '').lower()
                if require_image and content_type and not content_type.startswith(('image/', 'application/octet-stream')):
                    return None
                data = b''
                want = _DIM_FIRST_READ
                for chunk in response.iter_content(chunk_size=_DIM_FIRST_READ):
                    data += chunk
                    if len(data) < want:
                        continue
                    dims = _image_dimensions(data)
                    if dims or not data.startswith(b'\xff\xd8') or len(data) >= _DIM_MAX_READ:
                        return dims or (0, 0)
                    want = min(len(data) * 2, _DIM_MAX_READ)
                if not data:
                    return None if require_image else (0, 0)
                return _image_dimensions(data) or (0, 0)
        except (requests.exceptions.RequestException, OSError, ValueError):
            return None

    def _get_favicon_size(self, favicon_data: dict) -> tuple:
        sizes = (favicon_data.get('sizes') or '').strip().lower()
        if sizes and sizes != 'any':
            max_w = max_h = 0
            for part in sizes.split():
                w, sep, h = part.partition('x')
                if sep and w.isdigit() and h.isdigit() and int(w) > max_w:
                    max_w, max_h = int(w), int(h)
            if max_w > 0:
                return max_w, max_h
        dims = self._fetch_image_dimensions(favicon_data.get('href_full'))
        return dims or (0, 0)
