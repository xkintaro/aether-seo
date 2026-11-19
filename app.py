import json
import queue
import threading
import time
import uuid

from flask import Flask, render_template, redirect, url_for, request, jsonify, Response
from urllib.parse import quote
from seo_analyzer import SEOAnalyzer
from analyzers.utils import format_size as _format_size
from analyzers.url_utils import strip_protocol, prepare_target_url
from config import (
    ECO_CPU_LABEL, COPYRIGHT_TEXT, SOCIAL_GITHUB, SOCIAL_DISCORD,
    APP_TITLE, DEBUG, HOST, PORT
)
app = Flask(__name__)
# Flask >= 2.3 ignores the old JSON_AS_ASCII config key.
app.json.ensure_ascii = False
app.jinja_env.globals.update(min=min, max=max)
app.jinja_env.filters['format_size'] = _format_size


@app.context_processor
def inject_global_config():
    return dict(
        eco_cpu_label=ECO_CPU_LABEL,
        copyright_text=COPYRIGHT_TEXT,
        social_github=SOCIAL_GITHUB,
        social_discord=SOCIAL_DISCORD,
        app_title=APP_TITLE
    )


CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com https://api.fontshare.com; "
    "font-src 'self' data: https://fonts.gstatic.com https://cdnjs.cloudflare.com https://cdn.fontshare.com; "
    "img-src 'self' data: https: http:; connect-src 'self'; media-src 'none'; object-src 'none'; "
    "frame-src 'none'; worker-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


@app.after_request
def add_security_headers(response: Response) -> Response:
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    # Report pages link to the analyzed site; don't leak the report URL to it.
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    # Same policy as the <meta> CSP in base.html, plus frame-ancestors (header-only).
    response.headers.setdefault('Content-Security-Policy', CONTENT_SECURITY_POLICY)
    return response


@app.route('/')
def index() -> str:
    return render_template('index.html')


# Freshly computed reports waiting to be rendered once. Each entry is removed
# as soon as /report reads it, so no result is ever reused between analyses.
# Entries that are never opened (tab closed right after the analysis finished)
# are dropped after PENDING_MAX_AGE seconds so they don't pile up in memory.
_pending_lock = threading.Lock()
PENDING_REPORTS = {}
PENDING_MAX_AGE = 600


def _drop_stale_pending(now):
    for old_key in [k for k, (ts, _) in PENDING_REPORTS.items() if now - ts > PENDING_MAX_AGE]:
        del PENDING_REPORTS[old_key]


def _store_pending(key, payload):
    now = time.monotonic()
    with _pending_lock:
        _drop_stale_pending(now)
        PENDING_REPORTS[key] = (now, payload)


def _take_pending(key):
    now = time.monotonic()
    with _pending_lock:
        entry = PENDING_REPORTS.pop(key, None)
        _drop_stale_pending(now)
    if entry is None or now - entry[0] > PENDING_MAX_AGE:
        return None
    return entry[1]


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _sse_response(body) -> Response:
    response = Response(body, mimetype='text/event-stream')
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Accel-Buffering'] = 'no'  # don't let reverse proxies buffer the stream
    return response


@app.route('/api/stream_analyze')
def stream_analyze() -> Response:
    try:
        full_url, display_url = prepare_target_url(request.args.get('url', ''))
    except ValueError as e:
        # EventSource can't read the body of a 4xx response (it only fires onerror),
        # so the validation error is delivered as a normal SSE error event.
        return _sse_response(_sse({'error': str(e)}))
    report_key = uuid.uuid4().hex

    def generate():
        q = queue.Queue()

        def runner():
            try:
                analyzer = SEOAnalyzer(full_url)
                result = analyzer.analyze(progress_callback=lambda m: q.put(('msg', m)))
                q.put(('done', result))
            except Exception as e:
                q.put(('error', str(e) or e.__class__.__name__))

        threading.Thread(target=runner, daemon=True).start()
        # If the client disconnects, this generator is closed and the finished
        # result is simply never stored (nothing is kept for abandoned runs).
        while True:
            try:
                type_, payload = q.get(timeout=15)
            except queue.Empty:
                # No time limit: keep the SSE connection alive while the analysis runs.
                yield ": keepalive\n\n"
                continue
            if type_ == 'msg':
                yield _sse({'msg': payload})
            elif type_ == 'done':
                _store_pending(report_key, payload)
                redirect_to = f'/report?key={report_key}&url={quote(display_url, safe="")}'
                yield _sse({'redirect': redirect_to})
                break
            elif type_ == 'error':
                yield _sse({'error': payload})
                break

    return _sse_response(generate())


@app.route('/report')
def report() -> Response:
    report_key = request.args.get('key', '').strip()
    source_url = request.args.get('url', '').strip()
    results = _take_pending(report_key) if report_key else None
    if results is None:
        # Report already shown (e.g. page refresh): run a fresh analysis of the same URL.
        try:
            _, display_url = prepare_target_url(source_url)
        except ValueError:
            return redirect(url_for('index'))
        return redirect(url_for('index', url=display_url, auto=1))
    domain = results.get('url', '')
    if domain:
        domain = strip_protocol(domain)
    response = Response(render_template(
        'report.html',
        domain=domain,
        url=results.get('url', ''),
        data=results
    ))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    return response


@app.route('/api/analyze', methods=['POST'])
def api_analyze() -> Response:
    payload = request.get_json(silent=True) if request.is_json else request.form
    url = payload.get('url', '') if hasattr(payload, 'get') else ''
    if not isinstance(url, str):
        return jsonify({'success': False, 'error': 'URL must be a string'}), 400
    try:
        full_url, _ = prepare_target_url(url)
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    try:
        analyzer = SEOAnalyzer(full_url)
        results = analyzer.analyze()
        return jsonify({'success': True, 'results': results})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


if __name__ == '__main__':
    app.run(debug=DEBUG, host=HOST, port=PORT, threaded=True)
