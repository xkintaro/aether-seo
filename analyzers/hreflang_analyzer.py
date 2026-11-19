import re
from bs4 import BeautifulSoup, SoupStrainer
from urllib.parse import urljoin, urlparse, urldefrag
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from config import REQUEST_TIMEOUT, MAX_CONCURRENT_REQUESTS, ECO_MODE, ECO_MAX_WORKERS
from .utils import get_status_text, get_status_type, create_session, BlockedAddressError, decode_html

_VALID_LANGUAGES = frozenset({
    'aa', 'ab', 'af', 'ak', 'am', 'an', 'ar', 'as', 'av', 'ay', 'az',
    'ba', 'be', 'bg', 'bh', 'bi', 'bm', 'bn', 'bo', 'br', 'bs',
    'ca', 'ce', 'ch', 'co', 'cr', 'cs', 'cu', 'cv', 'cy',
    'da', 'de', 'dv', 'dz',
    'ee', 'el', 'en', 'eo', 'es', 'et', 'eu',
    'fa', 'ff', 'fi', 'fj', 'fo', 'fr', 'fy',
    'ga', 'gd', 'gl', 'gn', 'gu', 'gv',
    'ha', 'he', 'hi', 'ho', 'hr', 'ht', 'hu', 'hy', 'hz',
    'ia', 'id', 'ie', 'ig', 'ii', 'ik', 'io', 'is', 'it', 'iu',
    'ja', 'jv',
    'ka', 'kg', 'ki', 'kj', 'kk', 'kl', 'km', 'kn', 'ko', 'kr', 'ks', 'ku', 'kv', 'kw', 'ky',
    'la', 'lb', 'lg', 'li', 'ln', 'lo', 'lt', 'lu', 'lv',
    'mg', 'mh', 'mi', 'mk', 'ml', 'mn', 'mr', 'ms', 'mt', 'my',
    'na', 'nb', 'nd', 'ne', 'ng', 'nl', 'nn', 'no', 'nr', 'nv', 'ny',
    'oc', 'oj', 'om', 'or', 'os',
    'pa', 'pi', 'pl', 'ps', 'pt',
    'qu',
    'rm', 'rn', 'ro', 'ru', 'rw',
    'sa', 'sc', 'sd', 'se', 'sg', 'si', 'sk', 'sl', 'sm', 'sn', 'so', 'sq', 'sr', 'ss', 'st', 'su', 'sv', 'sw',
    'ta', 'te', 'tg', 'th', 'ti', 'tk', 'tl', 'tn', 'to', 'tr', 'ts', 'tt', 'tw', 'ty',
    'ug', 'uk', 'ur', 'uz',
    've', 'vi', 'vo',
    'wa', 'wo',
    'xh',
    'yi', 'yo',
    'za', 'zh', 'zu',
    'x-default'
})
# ISO 3166-1 alpha-2 (the region format Google supports in hreflang).
_VALID_REGIONS = frozenset("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS
BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE
EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM
HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC
LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA
NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO
TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
""".split())
_COMMON_REGION_MISTAKES = {'UK': 'GB', 'EN': None, 'EU': None, 'LA': None}
# language[-Script][-REGION], e.g. en, en-GB, zh-Hant, zh-Hant-TW
_HREFLANG_RE = re.compile(r'^([A-Za-z]{2,3})(?:-([A-Za-z]{4}))?(?:-([A-Za-z]{2}|\d{3}))?$')
# Safety bound when downloading an alternate page to verify its return links.
_ALTERNATE_MAX_BYTES = 10 * 1024 * 1024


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


def _norm_url(url: str) -> str:
    """Comparable form of a URL: no fragment, lower-case host without www., no trailing slash."""
    parsed = urlparse(urldefrag(url or '')[0])
    host = (parsed.hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    path = parsed.path.rstrip('/') or '/'
    return f"{host}{path}" + (f"?{parsed.query}" if parsed.query else '')


class HreflangAnalyzer:
    def __init__(self, soup: BeautifulSoup, base_url: str, session=None, page_url: str = None):
        self.soup = soup
        self.base_url = base_url
        self.page_url = page_url or base_url
        self.session = session or create_session()
        self._max_workers = ECO_MAX_WORKERS if ECO_MODE else MAX_CONCURRENT_REQUESTS
        base_tag = soup.find('base', href=True) if soup is not None else None
        self.resolve_base = urljoin(self.page_url, base_tag['href'].strip()) if base_tag else self.page_url
        self._self_ids = {_norm_url(self.page_url), _norm_url(self.base_url)}

    def analyze(self) -> dict:
        hreflangs = self._extract_hreflangs()
        if not hreflangs:
            return {
                'exists': False,
                'data': [],
                'total': 0,
                'has_x_default': False,
                'issues': [],
                'broken_count': 0,
                'status': 'info',
                'message': 'Hreflang tags not found (Normal for single-language sites)'
            }
        hreflangs = self._check_hreflang_statuses(hreflangs)
        has_x_default = any(h['is_x_default'] for h in hreflangs)
        issues = self._check_issues(hreflangs, has_x_default)
        broken = [h for h in hreflangs if h.get('status_code', 0) >= 400 and h.get('status_code') != 429]
        if broken:
            status = 'error'
            message = f'{len(broken)} broken hreflang URLs detected'
        elif any(i['type'] in ('warning', 'error') for i in issues):
            status = 'warning'
            message = f'{len(issues)} hreflang issues detected'
        else:
            status = 'success'
            message = f'{len(hreflangs)} hreflang tags correctly configured'
        return {
            'exists': True,
            'data': hreflangs,
            'total': len(hreflangs),
            'has_x_default': has_x_default,
            'issues': issues,
            'broken_count': len(broken),
            'status': status,
            'message': message
        }

    def _extract_hreflangs(self) -> list:
        hreflangs = []
        seen = set()
        for tag in self.soup.find_all('link', attrs={'hreflang': True}):
            rel = tag.get('rel') or []
            if isinstance(rel, str):
                rel = rel.split()
            if 'alternate' not in {r.lower() for r in rel}:
                continue
            href = (tag.get('href') or '').strip()
            hreflang = (tag.get('hreflang') or '').strip()
            if not (href and hreflang):
                continue
            full_url = urljoin(self.resolve_base, href)
            key = (hreflang.lower(), full_url)
            if key in seen:
                continue  # exact repeat of the same tag
            seen.add(key)
            language, script, region, valid_format = self._parse_code(hreflang)
            hreflangs.append({
                'hreflang': hreflang,
                'href': href,
                'full_url': full_url,
                'language': language,
                'script': script,
                'region': region,
                'valid_format': valid_format,
                'is_x_default': hreflang.lower() == 'x-default',
                'is_absolute': href.lower().startswith(('http://', 'https://')),
                'is_self': _norm_url(full_url) in self._self_ids
            })
        return hreflangs

    @staticmethod
    def _parse_code(hreflang: str):
        """Return (language, script, region, valid_format)."""
        if hreflang.lower() == 'x-default':
            return 'x-default', None, None, True
        match = _HREFLANG_RE.match(hreflang)
        if not match:
            parts = re.split(r'[-_]', hreflang)
            region = parts[1].upper() if len(parts) > 1 else None
            return parts[0].lower(), None, region, False
        language, script, region = match.groups()
        return language.lower(), (script.title() if script else None), (region.upper() if region else None), True

    def _parse_language(self, hreflang: str) -> str:
        return self._parse_code(hreflang)[0]

    def _parse_region(self, hreflang: str) -> str:
        return self._parse_code(hreflang)[2]

    def _fetch_alternate(self, url: str) -> dict:
        """One GET per alternate URL gives its status and the hreflang links it declares
        (needed for the return-link check). The body is read with a per-page safety bound."""
        result = {'status_code': 0, 'status_text': 'Error', 'status_type': 'error', 'return_targets': None}
        if urlparse(url).scheme.lower() not in ('http', 'https'):
            result['status_text'] = 'Invalid URL'
            return result
        try:
            with self.session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True, stream=True) as response:
                code = response.status_code
                result.update({
                    'status_code': code,
                    'status_text': get_status_text(code),
                    'status_type': get_status_type(code),
                    'redirected': bool(response.history),
                    'final_url': response.url
                })
                content_type = (response.headers.get('Content-Type') or '').lower()
                if 200 <= code < 300 and ('html' in content_type or not content_type):
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        body += chunk
                        if len(body) >= _ALTERNATE_MAX_BYTES:
                            break
                        # hreflang links live in <head>; overlap so a tag split across chunks is seen.
                        if b'</head>' in bytes(body[-(len(chunk) + 7):]).lower():
                            break
                    head_end = body.lower().find(b'</head>')
                    if head_end != -1:
                        del body[head_end + 7:]  # don't parse a half-received multibyte char
                    soup = BeautifulSoup(decode_html(bytes(body), content_type), 'lxml',
                                         parse_only=SoupStrainer('link'))
                    targets = set()
                    for link in soup.find_all('link', attrs={'hreflang': True}):
                        if link.get('href'):
                            targets.add(_norm_url(urljoin(response.url, link['href'].strip())))
                    result['return_targets'] = targets
        except requests.exceptions.Timeout:
            result['status_text'] = 'Timeout'
        except BlockedAddressError:
            result['status_text'] = 'Blocked (internal address)'
        except requests.exceptions.SSLError:
            result['status_text'] = 'SSL Error'
        except requests.exceptions.ConnectionError:
            result['status_text'] = 'Connection Error'
        except Exception as e:
            result['status_text'] = str(e)[:50] or 'Error'
        return result

    def _check_hreflang_statuses(self, hreflangs: list) -> list:
        # Each distinct URL is fetched once, even if several language codes point to it.
        unique_urls = list(dict.fromkeys(urldefrag(h['full_url'])[0] for h in hreflangs))

        def on_error(url, exc):
            return url, {'status_code': 0, 'status_text': str(exc)[:50] or 'Error',
                         'status_type': 'error', 'return_targets': None}

        fetched = dict(_parallel_map(lambda u: (u, self._fetch_alternate(u)), unique_urls,
                                     self._max_workers, on_error))
        for h in hreflangs:
            info = fetched.get(urldefrag(h['full_url'])[0], {})
            h['status_code'] = info.get('status_code', 0)
            h['status_text'] = info.get('status_text', 'Error')
            h['status_type'] = info.get('status_type', 'error')
            h['redirected'] = info.get('redirected', False)
            targets = info.get('return_targets')
            if h['is_self'] or targets is None:
                h['has_return_link'] = None  # not applicable / could not be verified
            else:
                h['has_return_link'] = bool(targets & self._self_ids)
        hreflangs.sort(key=lambda x: (x.get('status_code', 0) < 400, x.get('status_code', 0)))
        return hreflangs

    def _check_issues(self, hreflangs: list, has_x_default: bool) -> list:
        issues = []
        if not has_x_default and len(hreflangs) > 1:
            issues.append({
                'type': 'warning',
                'message': 'x-default hreflang not defined. Default language should be specified.'
            })
        if not any(h['is_self'] for h in hreflangs):
            issues.append({
                'type': 'info',
                'message': 'No self-referencing hreflang found for this page (each page should list itself too).'
            })
        by_code = {}
        for h in hreflangs:
            code = h['hreflang'].lower()
            by_code.setdefault(code, set()).add(_norm_url(h['full_url']))
        for code, urls in by_code.items():
            if len(urls) > 1:
                issues.append({
                    'type': 'warning',
                    'message': f'Duplicate hreflang: {code} points to {len(urls)} different URLs'
                })
        for h in hreflangs:
            if h['is_x_default']:
                pass
            elif not h['valid_format']:
                issues.append({
                    'type': 'error',
                    'message': f'Invalid hreflang format: {h["hreflang"]} (expected e.g. "en" or "en-GB")'
                })
            else:
                lang = h['language']
                if lang not in _VALID_LANGUAGES:
                    issues.append({
                        'type': 'info',
                        'message': f'Unknown language code: {lang} (May be valid but verify)'
                    })
                region = h['region']
                if region and region not in _VALID_REGIONS:
                    suggestion = _COMMON_REGION_MISTAKES.get(region)
                    hint = f', use {suggestion}' if suggestion else ''
                    issues.append({
                        'type': 'warning',
                        'message': f'Invalid region code: {region} in {h["hreflang"]} (ISO 3166-1 alpha-2 expected{hint})'
                    })
            if not h['is_absolute']:
                issues.append({
                    'type': 'info',
                    'message': f'Relative hreflang URL: {h["href"]} (fully-qualified URLs are recommended)'
                })
            if h.get('redirected'):
                issues.append({
                    'type': 'warning',
                    'message': f'Hreflang URL redirects: {h["full_url"]}'
                })
            if h.get('has_return_link') is False:
                issues.append({
                    'type': 'warning',
                    'message': f'Missing return link: {h["full_url"]} ({h["hreflang"]}) does not link back to this page'
                })
        return issues
