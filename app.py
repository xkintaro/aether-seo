import json
import queue
import threading
import time
import uuid

from flask import Flask, render_template, redirect, url_for, request, jsonify, Response
from urllib.parse import unquote, quote
from seo_analyzer import SEOAnalyzer
from analyzers.utils import format_size as _format_size
from analyzers.url_utils import strip_protocol as normalize_url, build_full_url
from config import (
    ECO_CPU_LABEL, COPYRIGHT_TEXT, SOCIAL_GITHUB, SOCIAL_DISCORD,
    APP_TITLE
)
app = Flask(__name__)
app.config['JSON_AS_ASCII'] = False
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


def _store_pending(key, payload):
    now = time.monotonic()
    with _pending_lock:
        for old_key in [k for k, (ts, _) in PENDING_REPORTS.items() if now - ts > PENDING_MAX_AGE]:
            del PENDING_REPORTS[old_key]
        PENDING_REPORTS[key] = (now, payload)


def _take_pending(key):
    with _pending_lock:
        entry = PENDING_REPORTS.pop(key, None)
    return entry[1] if entry else None
@app.route('/api/stream_analyze')
def stream_analyze() -> Response:
    url = request.args.get('url', '').strip()
    if not url:
        return jsonify({'error': 'URL required'}), 400
    clean_url = normalize_url(url)
    decoded_domain = unquote(clean_url)
    full_url = build_full_url(decoded_domain)
    report_key = uuid.uuid4().hex
    def generate():
        analyzer = SEOAnalyzer(full_url)

        q = queue.Queue()
        def runner():
            try:
                result = analyzer.analyze(progress_callback=lambda m: q.put(('msg', m)))
                q.put(('done', result))
            except Exception as e:
                q.put(('error', str(e)))
        t = threading.Thread(target=runner, daemon=True)
        t.start()
        while True:
            try:
                type_, payload = q.get(timeout=15)
            except queue.Empty:
                # No time limit: keep the SSE connection alive while the analysis runs.
                yield ": keepalive\n\n"
                continue
            if type_ == 'msg':
                yield f"data: {json.dumps({'msg': payload}, ensure_ascii=False)}\n\n"
            elif type_ == 'done':
                _store_pending(report_key, payload)
                redirect_to = f'/report?key={report_key}&url={quote(decoded_domain, safe="")}'
                yield f"data: {json.dumps({'redirect': redirect_to}, ensure_ascii=False)}\n\n"
                break
            elif type_ == 'error':
                yield f"data: {json.dumps({'error': payload}, ensure_ascii=False)}\n\n"
                break
    response = Response(generate(), mimetype='text/event-stream')
    response.headers['Cache-Control'] = 'no-store'
    return response
@app.route('/report')
def report() -> Response:
    report_key = request.args.get('key', '').strip()
    source_url = request.args.get('url', '').strip()
    results = _take_pending(report_key) if report_key else None
    if results is None:
        # Report already shown (e.g. page refresh): run a fresh analysis of the same URL.
        if source_url:
            return redirect(url_for('index', url=source_url, auto=1))
        return redirect(url_for('index'))
    domain = results.get('url', '')
    if domain:
        domain = normalize_url(domain)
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
    url = request.json.get('url', '').strip() if request.is_json else request.form.get('url', '').strip()
    if not url:
        return jsonify({'error': 'URL required'}), 400
    clean_url = normalize_url(url)
    decoded_domain = unquote(clean_url)
    full_url = build_full_url(decoded_domain)
    try:
        analyzer = SEOAnalyzer(full_url)
        results = analyzer.analyze()
        return jsonify({'success': True, 'results': results})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=7663, threaded=True)
