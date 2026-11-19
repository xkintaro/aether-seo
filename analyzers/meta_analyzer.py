import re
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from config import META_TITLE_MIN, META_TITLE_MAX, META_DESCRIPTION_MIN, META_DESCRIPTION_MAX

_WS_RE = re.compile(r'\s+')
_VIEWPORT_SPLIT_RE = re.compile(r'[,;]')
_SAFE_URL_SCHEMES = {'', 'http', 'https'}


def _attr_str(value) -> str:
    """BeautifulSoup returns lists for multi-valued attributes; normalise to a string."""
    if value is None:
        return ''
    if isinstance(value, (list, tuple)):
        return ' '.join(value)
    return str(value)


def _collapse(text: str) -> str:
    return _WS_RE.sub(' ', text or '').strip()


class MetaAnalyzer:
    def __init__(self, soup: BeautifulSoup):
        self.soup = soup
        # Index every <meta> once instead of scanning the whole document per check.
        self._metas = soup.find_all('meta')
        self._by_name = {}
        self._by_http_equiv = {}
        for tag in self._metas:
            name = _attr_str(tag.get('name')).strip().lower()
            if name:
                self._by_name.setdefault(name, []).append(tag)
            http_equiv = _attr_str(tag.get('http-equiv')).strip().lower()
            if http_equiv:
                self._by_http_equiv.setdefault(http_equiv, []).append(tag)

    def _meta_by_name(self, name: str):
        tags = self._by_name.get(name)
        return tags[0] if tags else None

    def analyze(self) -> dict:
        title = self._analyze_title()
        description = self._analyze_description()
        charset = self._analyze_charset()
        viewport = self._analyze_viewport()
        canonical = self._analyze_canonical()
        robots_meta = self._analyze_robots_meta()
        og_tags = self._analyze_og_tags()
        twitter_tags = self._analyze_twitter_tags(og_tags)
        other_meta = self._analyze_other_meta()
        statuses = [
            title.get('status'), description.get('status'),
            charset.get('status'), viewport.get('status')
        ]
        error_count = statuses.count('error')
        warning_count = statuses.count('warning')

        if error_count > 0:
            status = 'error'
        elif warning_count > 0:
            status = 'warning'
        else:
            status = 'success'

        return {
            'title': title,
            'description': description,
            'charset': charset,
            'viewport': viewport,
            'canonical': canonical,
            'robots_meta': robots_meta,
            'og_tags': og_tags,
            'twitter_tags': twitter_tags,
            'other_meta': other_meta,
            'summary': {
                'status': status,
                'errors': error_count,
                'warnings': warning_count,
                'message': f'{error_count} errors, {warning_count} warnings'
            }
        }

    def _find_document_titles(self) -> list:
        # The document title is the <title> outside SVG/MathML (an inline <svg><title> is an
        # image label, not the page title). Prefer the ones in <head>.
        titles = [t for t in self.soup.find_all('title') if not t.find_parent(['svg', 'math'])]
        head_titles = [t for t in titles if t.find_parent('head')]
        return head_titles or titles

    def _analyze_title(self) -> dict:
        titles = self._find_document_titles()
        title_text = _collapse(titles[0].get_text()) if titles else ''
        if not title_text:
            return {
                'exists': False,
                'content': None,
                'length': 0,
                'status': 'error',
                'message': 'Title tag not found or empty',
                'min_length': META_TITLE_MIN,
                'max_length': META_TITLE_MAX,
                'count': len(titles)
            }
        length = len(title_text)
        if length < META_TITLE_MIN:
            status = 'warning'
            message = f'Title is too short ({length} chars). Minimum {META_TITLE_MIN} chars recommended.'
        elif length > META_TITLE_MAX:
            status = 'warning'
            message = f'Title is too long ({length} chars). Maximum {META_TITLE_MAX} chars recommended.'
        else:
            status = 'success'
            message = f'Title has optimal length ({length} chars)'
        if len(titles) > 1:
            # Reported in the message only: seo_analyzer scores a 'warning' title by its length.
            message += f' Multiple title tags found ({len(titles)}); only one should exist.'
        return {
            'exists': True,
            'content': title_text,
            'length': length,
            'status': status,
            'message': message,
            'min_length': META_TITLE_MIN,
            'max_length': META_TITLE_MAX,
            'count': len(titles)
        }

    def _analyze_description(self) -> dict:
        desc_tags = self._by_name.get('description', [])
        desc_text = ''
        for tag in desc_tags:
            desc_text = _collapse(_attr_str(tag.get('content')))
            if desc_text:
                break
        if not desc_text:
            return {
                'exists': False,
                'content': None,
                'length': 0,
                'status': 'error',
                'message': 'Meta description not found or empty',
                'min_length': META_DESCRIPTION_MIN,
                'max_length': META_DESCRIPTION_MAX,
                'count': len(desc_tags)
            }
        length = len(desc_text)
        if length < META_DESCRIPTION_MIN:
            status = 'warning'
            message = f'Description is too short ({length} chars). Minimum {META_DESCRIPTION_MIN} chars recommended.'
        elif length > META_DESCRIPTION_MAX:
            status = 'warning'
            message = f'Description is too long ({length} chars). Maximum {META_DESCRIPTION_MAX} chars recommended.'
        else:
            status = 'success'
            message = f'Description has optimal length ({length} chars)'
        if len(desc_tags) > 1:
            message += f' Multiple meta description tags found ({len(desc_tags)}); only one should exist.'
        return {
            'exists': True,
            'content': desc_text,
            'length': length,
            'status': status,
            'message': message,
            'min_length': META_DESCRIPTION_MIN,
            'max_length': META_DESCRIPTION_MAX,
            'count': len(desc_tags)
        }

    def _analyze_charset(self) -> dict:
        for tag in self._metas:
            if tag.has_attr('charset'):
                charset = _attr_str(tag.get('charset')).strip().upper()
                # "utf8" is a valid label for UTF-8 per the WHATWG Encoding standard.
                is_utf8 = charset in ('UTF-8', 'UTF8')
                return {
                    'exists': True,
                    'value': charset,
                    'status': 'success' if is_utf8 else 'warning',
                    'message': 'UTF-8 charset is defined' if is_utf8 else f'{charset} is defined, UTF-8 recommended'
                }
        content_type_tags = self._by_http_equiv.get('content-type')
        if content_type_tags:
            content = _attr_str(content_type_tags[0].get('content')).strip()
            match = re.search(r'charset\s*=\s*["\']?([\w-]+)', content, re.I)
            if match and match.group(1).lower() in ('utf-8', 'utf8'):
                return {
                    'exists': True,
                    'value': 'UTF-8',
                    'status': 'success',
                    'message': 'UTF-8 charset is defined (via http-equiv)'
                }
            return {
                'exists': True,
                'value': content,
                'status': 'warning',
                'message': f'Charset: {content}. UTF-8 recommended.'
            }
        return {
            'exists': False,
            'value': None,
            'status': 'error',
            'message': 'Charset definition not found. UTF-8 should be added.'
        }

    @staticmethod
    def _parse_viewport(content: str) -> dict:
        props = {}
        for part in _VIEWPORT_SPLIT_RE.split(content or ''):
            if '=' in part:
                key, _, value = part.partition('=')
                props[key.strip().lower()] = value.strip().strip('"\'').lower()
        return props

    def _analyze_viewport(self) -> dict:
        viewport_tag = self._meta_by_name('viewport')
        if not viewport_tag:
            return {
                'exists': False,
                'content': None,
                'status': 'error',
                'message': 'Viewport tag not found. Required for mobile compatibility.'
            }
        content = _attr_str(viewport_tag.get('content')).strip()
        props = self._parse_viewport(content)
        # A fixed pixel width (e.g. width=1024) is not responsive; device-width is required.
        has_width = props.get('width') == 'device-width'
        has_initial_scale = 'initial-scale' in props
        if has_width and has_initial_scale:
            return {
                'exists': True,
                'content': content,
                'status': 'success',
                'message': 'Viewport is defined correctly'
            }
        return {
            'exists': True,
            'content': content,
            'status': 'warning',
            'message': 'Viewport has missing properties. width=device-width, initial-scale=1.0 recommended.'
        }

    def _analyze_canonical(self) -> dict:
        canonical_tags = [
            tag for tag in self.soup.find_all('link', attrs={'rel': True})
            if 'canonical' in _attr_str(tag.get('rel')).lower().split()
        ]
        if not canonical_tags:
            return {
                'exists': False,
                'url': None,
                'status': 'warning',
                'message': 'Canonical URL not defined. Recommended to prevent duplicate content issues.'
            }
        href = _attr_str(canonical_tags[0].get('href')).strip()
        if not href:
            return {
                'exists': False,
                'url': None,
                'status': 'error',
                'message': 'Canonical tag exists but href value is empty'
            }
        # The URL is rendered as a clickable link in the report: never pass through
        # javascript:/data: etc. (also not a valid canonical for search engines).
        if urlparse(href).scheme.lower() not in _SAFE_URL_SCHEMES:
            return {
                'exists': False,
                'url': None,
                'status': 'error',
                'message': 'Canonical tag has an invalid URL scheme (must be http/https)'
            }
        if len(canonical_tags) > 1:
            distinct = {_attr_str(t.get('href')).strip() for t in canonical_tags}
            if len(distinct) > 1:
                return {
                    'exists': True,
                    'url': href,
                    'status': 'warning',
                    'message': f'Multiple conflicting canonical tags ({len(canonical_tags)}). Search engines may ignore them.',
                    'count': len(canonical_tags)
                }
        if canonical_tags[0].find_parent('body') and not canonical_tags[0].find_parent('head'):
            return {
                'exists': True,
                'url': href,
                'status': 'warning',
                'message': 'Canonical tag is in <body>; search engines only honour it in <head>.',
                'count': len(canonical_tags)
            }
        return {
            'exists': True,
            'url': href,
            'status': 'success',
            'message': 'Canonical URL is defined',
            'count': len(canonical_tags)
        }

    def _analyze_robots_meta(self) -> dict:
        robots_tags = self._by_name.get('robots', []) + self._by_name.get('googlebot', [])
        if not robots_tags:
            return {
                'exists': False,
                'content': None,
                'status': 'info',
                'message': 'Robots meta tag not defined (default: index, follow)'
            }
        contents = [_attr_str(t.get('content')).strip().lower() for t in robots_tags]
        content = ', '.join(c for c in contents if c)
        directives = [d.strip() for d in content.split(',') if d.strip()]
        directive_set = set(directives)
        issues = []
        if 'noindex' in directive_set or 'none' in directive_set:
            issues.append('noindex: Page will not be indexed by search engines')
        if 'nofollow' in directive_set or 'none' in directive_set:
            issues.append('nofollow: Links will not be followed')
        return {
            'exists': True,
            'content': content,
            'status': 'warning' if issues else 'success',
            'message': '; '.join(issues) if issues else 'Robots meta normal (index, follow)',
            'directives': directives
        }

    def _analyze_meta_group(self, prefix: str, attr_keys: tuple, essential_tags: list,
                            fallback_tags: dict = None) -> dict:
        found_tags = {}
        for tag in self._metas:
            for attr_key in attr_keys:
                key = _attr_str(tag.get(attr_key)).strip()
                if key.lower().startswith(prefix):
                    property_name = key[len(prefix):].lower()
                    # Keep the first occurrence (e.g. the primary og:image).
                    if property_name and property_name not in found_tags:
                        found_tags[property_name] = _attr_str(tag.get('content')).strip()
                    break
        fallback_tags = fallback_tags or {}
        missing_tags = [tag for tag in essential_tags
                        if not found_tags.get(tag) and not fallback_tags.get(tag)]
        group_name = 'Open Graph' if 'og' in prefix else 'Twitter Card'
        status = 'success'
        message = f'All essential {group_name} tags are present'
        if missing_tags:
            if found_tags:
                status = 'warning'
                message = f'Missing {group_name} tags: {", ".join(missing_tags)}'
            else:
                status = 'info'
                message = f'No {group_name} tags found'
        return {
            'exists': bool(found_tags),
            'tags': found_tags,
            'missing': missing_tags,
            'status': status,
            'message': message
        }

    def _analyze_og_tags(self) -> dict:
        # The OG protocol uses property=, but name= is widely used and accepted by consumers.
        return self._analyze_meta_group(
            prefix='og:',
            attr_keys=('property', 'name'),
            essential_tags=['title', 'description', 'image', 'url', 'type', 'site_name']
        )

    def _analyze_twitter_tags(self, og_tags: dict = None) -> dict:
        # X/Twitter falls back to og:title/description/image when twitter:* is absent,
        # and there is no twitter:url card tag, so it is not required.
        og = (og_tags or {}).get('tags', {})
        fallback = {k: og.get(k) for k in ('title', 'description', 'image')}
        return self._analyze_meta_group(
            prefix='twitter:',
            attr_keys=('name', 'property'),
            essential_tags=['card', 'site', 'title', 'description', 'image'],
            fallback_tags=fallback
        )

    def _analyze_other_meta(self) -> dict:
        other_meta = {}
        for name, key in (('author', 'author'), ('publisher', 'publisher'), ('keywords', 'keywords'),
                          ('theme-color', 'theme_color'), ('generator', 'generator')):
            tag = self._meta_by_name(name)
            if tag:
                other_meta[key] = _attr_str(tag.get('content')).strip()
        return {
            'tags': other_meta,
            'count': len(other_meta)
        }
