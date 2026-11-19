import codecs
import ipaddress
import re
import socket
import threading
from http import HTTPStatus
import requests
from requests.adapters import HTTPAdapter
from urllib.parse import urlparse
from urllib3.util.retry import Retry
from config import REQUEST_TIMEOUT, REQUEST_HEADERS, CONNECTION_POOL_SIZE, HEAD_FALLBACK_CODES


class BlockedAddressError(requests.exceptions.ConnectionError):
    """Raised when a request would reach a private/internal network address."""


def _is_internal_ip(ip) -> bool:
    # IPv4-mapped IPv6 (::ffff:127.0.0.1) must be judged by the embedded IPv4 address.
    mapped = getattr(ip, 'ipv4_mapped', None)
    if mapped is not None:
        ip = mapped
    # "not is_global" also covers carrier-grade NAT (100.64.0.0/10), documentation
    # and benchmarking ranges that is_private alone misses.
    return (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def is_private_host(host: str) -> bool:
    """True if the host is (or resolves to) a loopback/private/link-local/reserved address."""
    host = (host or '').strip('[]').lower().rstrip('.')
    if not host:
        return True
    try:
        return _is_internal_ip(ipaddress.ip_address(host.split('%')[0]))
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False  # unresolvable: let the request itself fail normally
    for info in infos:
        try:
            if _is_internal_ip(ipaddress.ip_address(info[4][0].split('%')[0])):
                return True
        except ValueError:
            continue
    return False


class _GuardedAdapter(HTTPAdapter):
    """HTTP adapter that refuses to connect to internal addresses (SSRF guard).

    Every hop of a redirect chain goes through send(), so redirects are checked too.
    Hosts in ``allowed_private_hosts`` (the analysis target the user chose) are exempt.
    """

    def __init__(self, allowed_private_hosts=(), **kwargs):
        self._allowed = frozenset(h.lower().rstrip('.') for h in allowed_private_hosts if h)
        self._verdicts = {}
        self._verdict_lock = threading.Lock()
        super().__init__(**kwargs)

    def _blocked(self, host: str) -> bool:
        if host in self._allowed:
            return False
        with self._verdict_lock:
            if host in self._verdicts:
                return self._verdicts[host]
        verdict = is_private_host(host)
        with self._verdict_lock:
            self._verdicts[host] = verdict
        return verdict

    def send(self, request, **kwargs):
        host = (urlparse(request.url).hostname or '').lower().rstrip('.')
        if self._blocked(host):
            raise BlockedAddressError(f'Blocked request to private/internal address: {host}')
        return super().send(request, **kwargs)
_STATUS_TEXTS = {
    200: 'OK',
    201: 'Created',
    301: 'Moved Permanently',
    302: 'Found (Redirect)',
    304: 'Not Modified',
    400: 'Bad Request',
    401: 'Unauthorized',
    403: 'Forbidden',
    404: 'Not Found',
    500: 'Internal Server Error',
    502: 'Bad Gateway',
    503: 'Service Unavailable'
}


def get_status_text(code: int) -> str:
    text = _STATUS_TEXTS.get(code)
    if text:
        return text
    try:
        return HTTPStatus(code).phrase
    except (ValueError, TypeError):
        return f'HTTP {code}'

def get_status_type(code: int) -> str:
    if 200 <= code < 300:
        return 'success'
    elif 300 <= code < 400:
        return 'redirect'
    elif 400 <= code < 500:
        return 'client_error'
    elif 500 <= code < 600:
        return 'server_error'
    return 'unknown'

def format_size(size_bytes: int) -> str:
    if not size_bytes:
        return '0 B'
    try:
        size = float(size_bytes)
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size < 1024.0:
                return f"{size:.2f} {unit}"
            size /= 1024.0
        return f"{size:.2f} PB"
    except (ValueError, TypeError):
        return '0 B'

def create_session(allowed_private_hosts=()) -> requests.Session:
    session = requests.Session()
    adapter = _GuardedAdapter(
        allowed_private_hosts=allowed_private_hosts,
        pool_connections=CONNECTION_POOL_SIZE,
        pool_maxsize=CONNECTION_POOL_SIZE,
        max_retries=Retry(
            total=2,
            connect=1,
            read=0,
            backoff_factor=0.3,
            status_forcelist=[502, 503, 504],
            # Return the final 5xx response instead of raising RetryError, so a
            # 503 page is reported as "503" rather than as a request failure.
            raise_on_status=False,
            # A hostile/misconfigured server could send "Retry-After: 86400".
            respect_retry_after_header=False
        )
    )
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    session.headers.update(REQUEST_HEADERS)
    return session

_thread_local = threading.local()

def get_thread_session():
    """Per-thread session (SSRF-guarded, no private hosts allowed). Not used by the
    analysis pipeline itself, which creates one session per analyzer run."""
    if not hasattr(_thread_local, 'session'):
        _thread_local.session = create_session()
    return _thread_local.session

def check_url_status(session, url, timeout=None):
    if timeout is None:
        timeout = REQUEST_TIMEOUT // 2
    try:
        response = session.head(url, timeout=timeout, allow_redirects=True)
        if response.status_code in HEAD_FALLBACK_CODES:
            response = session.get(url, timeout=timeout, allow_redirects=True, stream=True)
            response.close()
        return {
            'status_code': response.status_code,
            'status_text': get_status_text(response.status_code),
            'status_type': get_status_type(response.status_code),
            'headers': response.headers
        }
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

_META_CHARSET_RE = re.compile(
    rb'''<meta[^>]+charset\s*=\s*["']?\s*([a-zA-Z0-9_\-:.]+)''', re.IGNORECASE)


def _charset_from_content_type(content_type: str):
    for part in (content_type or '').split(';')[1:]:
        key, _, value = part.partition('=')
        if key.strip().lower() == 'charset':
            return value.strip().strip('"\'') or None
    return None


def _usable_codec(name):
    if not name:
        return None
    try:
        codec = codecs.lookup(name.decode('ascii', 'ignore') if isinstance(name, bytes) else name)
    except LookupError:
        return None
    # Per the HTML spec a <meta> claiming UTF-16 on a BOM-less document means UTF-8.
    return None if codec.name.startswith('utf-16') or codec.name.startswith('utf-32') else codec.name


def decode_html(content: bytes, content_type: str = '') -> str:
    """Decode an HTML body robustly.

    ``response.text`` trusts the Content-Type charset (and falls back to ISO-8859-1
    for text/* without one), which garbles the very common case of UTF-8 pages
    served with a wrong or missing charset. Order used here: BOM, valid UTF-8,
    the header charset, the <meta> charset, then windows-1252 with replacement.
    """
    if not content:
        return ''
    if content.startswith(codecs.BOM_UTF8):
        return content[len(codecs.BOM_UTF8):].decode('utf-8', errors='replace')
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode('utf-16', errors='replace')
    try:
        return content.decode('utf-8')
    except UnicodeDecodeError:
        pass
    meta = _META_CHARSET_RE.search(content[:8192])
    candidates = (
        _usable_codec(_charset_from_content_type(content_type)),
        _usable_codec(meta.group(1) if meta else None),
    )
    for encoding in candidates:
        if encoding and encoding != 'utf-8':
            try:
                return content.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                continue
    return content.decode('windows-1252', errors='replace')


def turkish_lower(text: str) -> str:
    mapping = {'I': 'ı', 'İ': 'i'}
    text = ''.join(mapping.get(c, c) for c in str(text))
    return text.lower()

def clean_text(text: str) -> str:
    text = turkish_lower(text)
    text = re.sub(r'[^\w\s]', ' ', text)
    return ' '.join(text.split())

def get_tokens(text: str) -> set:
    return set(w for w in text.split() if len(w) > 1)
