import ipaddress
import re
from urllib.parse import urlparse, urlsplit, urlunsplit, quote

MAX_URL_LENGTH = 2048

_SCHEME_RE = re.compile(r'^([a-zA-Z][a-zA-Z0-9+.\-]*)://')
_HTTP_SCHEME_RE = re.compile(r'^https?://', re.IGNORECASE)
# "javascript:alert(1)", "data:text/html,..." etc. (a scheme without "//").
# "localhost:8000" is not matched because a port is all digits.
_OPAQUE_SCHEME_RE = re.compile(r'^([a-zA-Z][a-zA-Z0-9+.\-]*):(?!\d+(?:[/?#]|$))')
_HOST_LABEL_RE = re.compile(r'^(?!-)[a-z0-9_\-]{1,63}(?<!-)$')
# Characters left as-is when re-quoting path/query; quotes, <, >, backslash,
# spaces etc. get percent-encoded so the URL is safe to echo into HTML/JS.
_PATH_SAFE = "/%:@!$&()*+,;=-._~"
_QUERY_SAFE = "/%:@!$&()*+,;=-._~?"


def _is_local_hostname(host: str) -> bool:
    host = (host or '').lower().rstrip('.')
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        ip = ipaddress.ip_address(host.strip('[]'))
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _default_scheme(host: str) -> str:
    # Local development servers rarely speak TLS.
    return 'http' if _is_local_hostname(host) else 'https'


def normalize_url(url: str) -> str:
    url = (url or '').strip()
    if _HTTP_SCHEME_RE.match(url):
        return url
    host = urlsplit('//' + url).hostname or ''
    return f"{_default_scheme(host)}://{url}"


def strip_protocol(url: str) -> str:
    """Remove a leading http(s):// (only at the start) and trailing slashes."""
    clean = _HTTP_SCHEME_RE.sub('', (url or '').strip(), count=1)
    return clean.rstrip('/')


def build_full_url(domain: str) -> str:
    host = urlsplit('//' + domain).hostname or ''
    return f'{_default_scheme(host)}://{domain}'


def _valid_hostname(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        ascii_host = host.rstrip('.').encode('idna').decode('ascii').lower()
    except UnicodeError:
        return False
    if not ascii_host or len(ascii_host) > 253:
        return False
    labels = ascii_host.split('.')
    if not all(_HOST_LABEL_RE.match(label) for label in labels):
        return False
    # A purely numeric dotted name that is not a valid IP ("1.2.3.999") is garbage.
    if all(label.isdigit() for label in labels):
        return False
    return True


def prepare_target_url(raw: str):
    """Validate a user-supplied URL.

    Returns ``(full_url, display_url)`` where ``full_url`` has an http(s) scheme
    and ``display_url`` is the same URL without the scheme. Raises ``ValueError``
    with a user-facing message when the input is not an analyzable web URL.
    """
    url = (raw or '').strip()
    if not url:
        raise ValueError('URL required')
    if len(url) > MAX_URL_LENGTH:
        raise ValueError(f'URL is too long (maximum {MAX_URL_LENGTH} characters)')
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError('URL must not contain control characters')
    if '\\' in url:
        raise ValueError('Invalid URL')

    scheme_match = _SCHEME_RE.match(url)
    if scheme_match:
        scheme = scheme_match.group(1).lower()
        if scheme not in ('http', 'https'):
            raise ValueError('Only http:// and https:// URLs can be analyzed')
        rest = url[scheme_match.end():]
    else:
        if url.startswith('//'):
            url = url[2:]
        opaque = _OPAQUE_SCHEME_RE.match(url)
        if opaque and '.' not in opaque.group(1) and opaque.group(1).lower() != 'localhost':
            raise ValueError('Only http:// and https:// URLs can be analyzed')
        scheme = None
        rest = url

    parts = urlsplit('//' + rest)
    if '@' in parts.netloc:
        raise ValueError('URLs with credentials (user@host) are not supported')
    host = parts.hostname
    if not host:
        raise ValueError('Invalid URL: host name is missing')
    try:
        port = parts.port
    except ValueError:
        raise ValueError('Invalid URL: bad port number')
    if port == 0:
        raise ValueError('Invalid URL: bad port number')
    if not _valid_hostname(host):
        raise ValueError('Invalid URL: bad host name')

    scheme = scheme or _default_scheme(host)
    netloc = parts.netloc.lower()
    path = quote(parts.path, safe=_PATH_SAFE)
    query = quote(parts.query, safe=_QUERY_SAFE)
    # The fragment is never sent to the server, so it is dropped.
    full_url = urlunsplit((scheme, netloc, path, query, ''))
    return full_url, strip_protocol(full_url)


def get_base_url(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _bare_host(host: str) -> str:
    host = (host or '').lower().rstrip('.')
    return host[4:] if host.startswith('www.') else host


def is_internal_link(url: str, domain: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
        if parsed.scheme and parsed.scheme.lower() not in ('http', 'https'):
            return False  # mailto:, tel:, javascript:, data: ...
        if not parsed.netloc:
            return True
        site = domain if '//' in (domain or '') else '//' + (domain or '')
        site_host = _bare_host(urlparse(site).hostname)
        link_host = _bare_host(parsed.hostname)
        return bool(site_host) and site_host == link_host
    except Exception:
        return False
