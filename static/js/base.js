// Activates the non-critical stylesheets that are loaded with media="print"
// (async CSS loading). Replaces the inline onload="this.media='all'" handlers,
// which a Content-Security-Policy without 'unsafe-inline' would block.
(function () {
    'use strict';
    document.querySelectorAll('link[data-async-css]').forEach(function (link) {
        if (link.sheet) {
            link.media = 'all';
        } else {
            link.addEventListener('load', function () { link.media = 'all'; }, { once: true });
        }
    });
})();
