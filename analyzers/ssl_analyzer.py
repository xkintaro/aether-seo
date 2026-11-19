import ssl
import socket
from datetime import datetime, timezone
from urllib.parse import urlparse
from config import SSL_WARNING_DAYS, REQUEST_TIMEOUT
from .utils import is_private_host

try:  # certifi ships with requests; use the same CA bundle as the HTTP checks.
    import certifi
    _CA_FILE = certifi.where()
except ImportError:  # pragma: no cover
    _CA_FILE = None


class SSLAnalyzer:
    def __init__(self, url: str, allowed_private_hosts=()):
        self.url = url
        parsed = urlparse(url)
        self.scheme = (parsed.scheme or '').lower()
        # hostname (not netloc): netloc would include "user@" and ":port".
        self.hostname = (parsed.hostname or '').rstrip('.')
        try:
            self.port = parsed.port or 443
        except ValueError:
            self.port = 443
        self._allowed_private_hosts = frozenset(h.lower().rstrip('.') for h in allowed_private_hosts if h)

    def _error_response(self, message: str, error: str = None, **extra) -> dict:
        result = {
            'exists': False,
            'status': 'error',
            'message': message,
            'error': error or message,
            'summary': {'status': 'error', 'message': message, 'days_remaining': None}
        }
        result.update(extra)
        return result

    def analyze(self) -> dict:
        if self.scheme != 'https':
            return self._error_response(
                'Page is served over plain HTTP (no SSL/TLS). Redirect visitors to HTTPS.',
                'Not HTTPS', skipped=True)
        if not self.hostname:
            return self._error_response('SSL analysis failed: no host name in URL', 'Invalid URL')
        # The raw socket below bypasses the HTTP session's SSRF guard, so check here too.
        if self.hostname.lower() not in self._allowed_private_hosts and is_private_host(self.hostname):
            return self._error_response('SSL check skipped: host resolves to a private/internal address',
                                        'Blocked (internal address)', skipped=True)
        try:
            cert_info, tls_version = self._get_certificate_info()
            result = self._analyze_certificate(cert_info)
            result['tls_version'] = tls_version
            result['summary'] = {
                'status': result['status'],
                'message': result['message'],
                'days_remaining': result.get('days_remaining')
            }
            return result
        except ssl.SSLCertVerificationError as e:
            reason = getattr(e, 'verify_message', None) or str(e)
            return self._error_response(f'SSL certificate is not valid: {reason}', str(e))
        except ssl.SSLError as e:
            return self._error_response(f'SSL connection error: {str(e)}', str(e))
        except socket.timeout:
            return self._error_response('SSL connection timed out', 'Timeout')
        except socket.gaierror as e:
            return self._error_response(f'DNS resolution error: {str(e)}', str(e))
        except OSError as e:
            return self._error_response(f'SSL connection failed: {str(e)}', str(e))
        except Exception as e:
            return self._error_response(f'SSL analysis failed: {str(e)}', str(e))

    def _get_certificate_info(self):
        context = ssl.create_default_context(cafile=_CA_FILE)
        with socket.create_connection((self.hostname, self.port), timeout=REQUEST_TIMEOUT) as sock:
            with context.wrap_socket(sock, server_hostname=self.hostname) as ssock:
                return ssock.getpeercert() or {}, ssock.version()

    @staticmethod
    def _parse_cert_time(value: str):
        if not value:
            return None
        try:
            # Handles both "Jun  1 12:00:00 2030 GMT" and "Jun 11 12:00:00 2030 GMT".
            return datetime.fromtimestamp(ssl.cert_time_to_seconds(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None

    @staticmethod
    def _name_dict(name_seq) -> dict:
        result = {}
        for rdn in name_seq or ():
            for item in rdn:
                if len(item) == 2:
                    result[item[0]] = item[1]
        return result

    def _analyze_certificate(self, cert: dict) -> dict:
        not_after = self._parse_cert_time(cert.get('notAfter', ''))
        not_before = self._parse_cert_time(cert.get('notBefore', ''))
        now = datetime.now(timezone.utc)
        days_remaining = (not_after - now).days if not_after else None
        issuer_dict = self._name_dict(cert.get('issuer'))
        subject_dict = self._name_dict(cert.get('subject'))
        if days_remaining is None:
            status = 'warning'
            message = 'SSL certificate expiration date could not be read'
        elif days_remaining < 0:
            status = 'error'
            message = f'SSL certificate expired {abs(days_remaining)} days ago!'
        elif days_remaining <= SSL_WARNING_DAYS:
            status = 'warning'
            message = f'SSL certificate will expire in {days_remaining} days'
        else:
            status = 'success'
            message = f'SSL certificate is valid ({days_remaining} days remaining)'
        return {
            'exists': True,
            'status': status,
            'message': message,
            'days_remaining': days_remaining,
            'valid_from': not_before.strftime('%Y-%m-%d %H:%M:%S') if not_before else None,
            'valid_until': not_after.strftime('%Y-%m-%d %H:%M:%S') if not_after else None,
            'issuer': {
                'organization': issuer_dict.get('organizationName', 'Unknown'),
                'common_name': issuer_dict.get('commonName', 'Unknown')
            },
            'subject': {
                'common_name': subject_dict.get('commonName', 'Unknown'),
                'organization': subject_dict.get('organizationName', '')
            },
            'san': list(cert.get('subjectAltName', [])),
            'serial_number': cert.get('serialNumber', ''),
            'version': cert.get('version', '')
        }
