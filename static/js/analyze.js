(function () {
    'use strict';

    const form = document.getElementById('analyzeForm');
    const input = document.getElementById('urlInput');
    const submitBtn = document.getElementById('submitBtn');
    const submitIcon = document.getElementById('submitIcon');
    const submitSpinner = document.getElementById('submitSpinner');
    const modal = document.getElementById('loadingModal');
    const logContainer = document.getElementById('loadingLog');
    const statusText = document.getElementById('loadingStatus');
    // The element that actually scrolls is the log's wrapper (h-48 overflow-y-auto).
    const logScroller = logContainer.parentElement;

    const STATUS_CLASS = statusText.className;

    let eventSource = null;
    let running = false;

    function setBusy(busy) {
        running = busy;
        submitBtn.disabled = busy;
        submitBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
        if (submitIcon) submitIcon.style.display = busy ? 'none' : '';
        if (submitSpinner) submitSpinner.style.display = busy ? '' : 'none';
    }

    // Log lines are built with textContent only: progress and error messages can
    // contain text taken from the analyzed site (URLs, server error strings).
    function addLog(prefix, text, itemClass, prefixClass) {
        const logItem = document.createElement('div');
        logItem.className = 'typewriter-item ' + itemClass;
        const marker = document.createElement('span');
        marker.className = prefixClass;
        marker.textContent = prefix;
        logItem.appendChild(marker);
        logItem.appendChild(document.createTextNode(' ' + text));
        logContainer.appendChild(logItem);
        logScroller.scrollTop = logScroller.scrollHeight;
        return logItem;
    }

    function closeStream() {
        if (eventSource) {
            eventSource.onmessage = null;
            eventSource.onerror = null;
            eventSource.close();
            eventSource = null;
        }
    }

    function resetUi() {
        closeStream();
        modal.classList.add('hidden');
        statusText.className = STATUS_CLASS;
        statusText.textContent = 'Connecting...';
        logContainer.textContent = '';
        setBusy(false);
    }

    function fail(statusMessage, logMessage) {
        closeStream();
        statusText.textContent = statusMessage;
        statusText.className = 'text-red-500 font-bold text-lg';
        addLog('!!', logMessage, 'text-red-500 font-bold', 'text-red-500');

        // Let the user dismiss the modal and try again.
        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'typewriter-item text-left text-neon-cyan hover:underline';
        closeBtn.textContent = '[ Close and try again ]';
        closeBtn.addEventListener('click', () => {
            resetUi();
            input.focus();
        });
        logContainer.appendChild(closeBtn);
        logScroller.scrollTop = logScroller.scrollHeight;
        setBusy(false);
        closeBtn.focus();
    }

    function isSafeRedirect(target) {
        // Only same-origin, path-relative redirects coming from our own server.
        return typeof target === 'string' && target.startsWith('/') && !target.startsWith('//') && !target.startsWith('/\\');
    }

    form.addEventListener('submit', function (e) {
        e.preventDefault();
        if (running) return; // prevent double submit / parallel analyses

        const url = input.value.trim();
        if (!url) return;

        setBusy(true);
        modal.classList.remove('hidden');
        logContainer.textContent = '';
        statusText.className = STATUS_CLASS;
        statusText.textContent = 'Connecting...';

        let finished = false;
        eventSource = new EventSource('/api/stream_analyze?url=' + encodeURIComponent(url));

        eventSource.onmessage = function (event) {
            let data;
            try {
                data = JSON.parse(event.data);
            } catch (err) {
                return; // ignore malformed frames
            }
            if (!data || typeof data !== 'object') return;

            if (data.msg) {
                const msg = String(data.msg);
                addLog('>>', msg, 'text-gray-300', 'text-neon-pink');
                statusText.textContent = msg;
            }

            if (data.redirect) {
                finished = true;
                closeStream();
                if (!isSafeRedirect(data.redirect)) {
                    fail('ERROR: Invalid redirect', 'CRITICAL ERROR: Invalid redirect received from server.');
                    return;
                }
                statusText.textContent = 'REPORT GENERATED. REDIRECTING...';
                statusText.className = 'text-neon-green font-mono text-lg animate-pulse';
                setTimeout(() => {
                    window.location.assign(data.redirect);
                }, 800);
                return;
            }

            if (data.error) {
                finished = true;
                const err = String(data.error);
                fail('ERROR: ' + err, 'CRITICAL ERROR: ' + err);
            }
        };

        eventSource.onerror = function () {
            // EventSource would otherwise auto-reconnect and start a new analysis.
            if (finished) {
                closeStream();
                return;
            }
            finished = true;
            fail('Connection lost, please try again.', 'Server connection lost.');
        };
    });

    input.addEventListener('input', function (e) {
        const value = e.target.value;
        const stripped = value.replace(/^\s*https?:\/\//i, '');
        if (stripped !== value) e.target.value = stripped;
    });

    // Back/forward cache: returning to this page after the redirect must not
    // show a stale "redirecting" modal with a disabled button.
    window.addEventListener('pageshow', function (e) {
        if (e.persisted) resetUi();
    });

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && !running && !modal.classList.contains('hidden')) {
            resetUi();
        }
    });

    // Coming from a refreshed report page (/?url=...&auto=1): re-run a fresh analysis.
    (function () {
        const params = new URLSearchParams(window.location.search);
        const url = (params.get('url') || '').trim().replace(/^https?:\/\//i, '');
        if (!url) return;
        input.value = url;
        history.replaceState(null, '', window.location.pathname);
        if (params.get('auto') === '1') {
            if (typeof form.requestSubmit === 'function') {
                form.requestSubmit();
            } else {
                form.dispatchEvent(new Event('submit', { cancelable: true }));
            }
        }
    })();
})();
